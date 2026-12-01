"""HR authors instructions; an authorized service verifies and binds the references."""

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import httpx
from fastapi import HTTPException
from loguru import logger
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.dao.query_dao import query_dao
from app.models.audit import AuditLog
from app.models.llm import LLMModel
from app.models.skill import Skill, SkillFile
from app.models.tool import Tool
from app.models.user import User
from app.schemas.recruitment import Capability, RecruitmentOut, Resume
from app.schemas.recruitment_authoring import (
    ApplyCapability,
    ApprovedSource,
    CapabilityDraft,
    DataToolPlan,
    DraftCapability,
    SkillPlan,
    SourceOption,
    ToolCheck,
)
from app.services import hr_data_tools
from app.services import recruitment as hr
from app.services.agent_runtime.tool_validation import validate_tool_arguments
from app.services.llm.client import LLMError, LLMMessage
from app.services.llm.single_step import complete_llm_once
from app.services.mcp_client import MCPClient

DRAFT_ACTION = "recruitment.capability_draft"
BOUND_ACTION = "recruitment.capability_bound"
MCP_TIMEOUT_SECONDS = 15

AUTHORING_SKILL = (
    Path(__file__).parent / "recruitment_assets" / "author-capability" / "SKILL.md"
).read_text(encoding="utf-8")
TOOL_RULES = (
    Path(__file__).parent / "recruitment_assets" / "author-capability" / "tool-rules.md"
).read_text(encoding="utf-8")
GeneratedPlan = TypeVar("GeneratedPlan", SkillPlan, DataToolPlan)


@dataclass(frozen=True)
class ToolContract:
    name: str
    label: str
    description: str
    parameters: dict
    reference_hash: str
    source: ApprovedSource | None = None

    def model_context(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "example_outputs": [s.expected for s in self.source.samples] if self.source else [],
        }


def require_manager(user: User) -> None:
    if user.role not in ("platform_admin", "org_admin"):
        raise HTTPException(403, "请由企业管理员制作和绑定能力")


def approved_sources(user: User) -> dict[str, ApprovedSource]:
    require_manager(user)
    tenant_id = hr.require_tenant(user)
    sources: dict[str, ApprovedSource] = {}
    for key, config in get_settings().HR_AUTHORING_MCP_SOURCES.items():
        try:
            source = ApprovedSource.model_validate(config)
            SourceOption(id=key, label=source.label)
        except ValidationError as exc:
            configured_tenant = None
            try:
                configured_tenant = uuid.UUID(str(config.get("tenant_id")))
            except (AttributeError, TypeError, ValueError):
                pass
            logger.error("Invalid HR authoring source configuration: source={}", str(key)[:80])
            if configured_tenant == tenant_id:
                raise HTTPException(503, "当前企业配置的 HR 工具来源无效，请联系平台管理员") from exc
            continue
        if source.tenant_id == tenant_id:
            sources[key] = source
    return sources


def source_options(user: User) -> list[SourceOption]:
    return [SourceOption(id=key, label=source.label) for key, source in approved_sources(user).items()]


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _capability(resume_data: dict | None, request: DraftCapability) -> tuple[Resume, Capability]:
    if resume_data is None:
        raise HTTPException(409, "请先生成简历")
    resume = Resume.model_validate(resume_data)
    cap = next((c for c in resume.capabilities if c.key == request.capability_key and c.selected), None)
    if cap is None:
        raise HTTPException(409, "请选择简历中待制作的能力")
    if request.requirement is not None and request.requirement not in cap.needs_setup:
        raise HTTPException(409, "待准备项已更新，请重新生成草稿")
    if request.requirement and not (request.source_id or request.tool_id or request.authored_tool):
        raise HTTPException(422, "请选择实际工具来解决该待准备项")
    return resume, cap


async def _resolve_tool(
    db: AsyncSession, user: User, request: DraftCapability, draft_id: uuid.UUID,
) -> ToolContract | None:
    if request.tool_id is not None:
        tool = (await db.execute(select(Tool).where(
            Tool.id == request.tool_id, *hr.tool_scope(hr.require_tenant(user)),
        ))).scalar_one_or_none()
        if tool is None:
            raise HTTPException(404, "该工具在当前企业不可用")
        contract = [str(tool.id), tool.name, tool.display_name, tool.description, tool.parameters_schema]
        return ToolContract(tool.name, tool.display_name, tool.description, tool.parameters_schema, _digest(contract))
    if request.source_id is None:
        return None

    source = approved_sources(user).get(request.source_id)
    if source is None:
        raise HTTPException(404, "当前企业没有此已授权工具来源")
    try:
        async with asyncio.timeout(MCP_TIMEOUT_SECONDS):
            tools = await MCPClient(str(source.url)).list_tools()
    except Exception as exc:
        raise HTTPException(502, "无法读取已授权 MCP 来源，请检查服务连接") from exc
    matching = [tool for tool in tools if tool.get("name") == source.tool_name]
    if len(matching) != 1:
        raise HTTPException(422, "已授权 MCP 来源没有唯一匹配的工具")
    contract = matching[0]
    schema = contract.get("inputSchema")
    if not isinstance(schema, dict) or schema.get("type") != "object" or len(_canonical(schema)) > 16000:
        raise HTTPException(422, "工具需要提供有效的对象参数合同")
    description = str(contract.get("description") or source.label)[:1000]
    return ToolContract(
        f"hr_tool_{draft_id.hex}", source.label, description, schema,
        _digest([source.model_dump(mode="json"), contract]), source,
    )


def _render_markdown(title: str, plan: SkillPlan, tool: ToolContract | None, slug: str) -> str:
    def bullets(items: list[str]) -> str:
        return "\n".join(f"- {item}" for item in items)

    tool_note = "按以下业务规则处理。需要查询外部系统时，请说明缺少已配置工具。"
    if tool:
        tool_note = f"本能力使用已配置工具 `{tool.name}`（{tool.label}）。按工具参数合同调用。"
    exclusions = f"\n\n## 何时不使用\n{bullets(plan.exclude_when)}" if plan.exclude_when else ""
    return (
        f"---\nname: {slug}\ndescription: {json.dumps(_skill_description(plan), ensure_ascii=False)}\n---\n"
        f"\n# {title}\n\n## 何时使用\n{plan.trigger}{exclusions}\n\n## 工具\n{tool_note}\n"
        f"\n## 操作步骤\n{bullets(plan.steps)}\n\n## 结果与异常\n{bullets(plan.result_rules)}\n"
        f"\n## 交付核对\n{bullets(plan.checks)}\n\n"
        "以实际工具结果和当前授权为准。只执行已授权的操作，缺少必要信息时先追问。\n"
    )


def _skill_description(plan: SkillPlan) -> str:
    description = f"{plan.summary} 适用情形：{plan.trigger}"
    if plan.exclude_when:
        description += " 不适用：" + "；".join(plan.exclude_when)
    return description


async def _complete_plan(
    model: LLMModel, messages: list[LLMMessage], schema: type[GeneratedPlan],
) -> GeneratedPlan:
    async with asyncio.timeout(hr.HR_COMPLETION_TIMEOUT_SECONDS):
        for attempt in range(2):
            result = await complete_llm_once(model, messages, stream_response=True,
                                             max_output_tokens=9000 if schema is DataToolPlan else None)
            content = (result.content or "").strip()
            if content.startswith("```") and content.endswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
            if len(content.encode()) > 24000 or result.tool_calls or result.retry_instruction:
                logger.warning("HR authoring invalid response: schema={} chars={} tool_calls={} retry={}",
                               schema.__name__, len(content), len(result.tool_calls), bool(result.retry_instruction))
                if attempt:
                    raise ValueError("Incomplete authoring response")
                messages.append(LLMMessage(
                    role="user", content="只输出完整的简短 JSON 对象，不调用工具或附加说明。",
                ))
                continue
            if result.finish_reason == "length":
                if attempt:
                    raise ValueError("Truncated authoring response")
                messages.append(LLMMessage(
                    role="user", content="平台格式反馈：上次输出被截断。请将步骤和规则压缩成短句，只输出完整 JSON 对象。",
                ))
                continue
            try:
                parsed = schema.model_validate_json(content)
                if isinstance(parsed, DataToolPlan):
                    hr_data_tools.validate_plan(parsed)
                return parsed
            except ValidationError as exc:
                errors = [
                    {"loc": [str(part)[:80] for part in error["loc"]], "type": error["type"]}
                    for error in exc.errors(include_input=False)[:12]
                ]
                logger.warning("HR capability schema validation failed: model={} attempt={} errors={}",
                               model.id, attempt + 1, errors)
                if attempt:
                    raise
                messages.append(LLMMessage(
                    role="user",
                    content="平台格式反馈：请重新给出完整的 JSON 对象，修正这些字段或格式错误：" + _canonical(errors),
                ))
            except ValueError as exc:
                logger.warning("HR tool rule validation failed: model={} attempt={} reason={}", model.id, attempt + 1, exc)
                if attempt:
                    raise
                messages.append(LLMMessage(
                    role="user",
                    content="平台规则校验未通过：" + str(exc) + "。改用说明中列出的表达式，检查变量按顺序定义，再输出完整 JSON。",
                ))

    raise AssertionError("The authoring loop returns or raises")


def _authored_contract(data: DraftCapability, plan: DataToolPlan, draft_id: uuid.UUID) -> ToolContract:
    inputs = data.authored_tool
    assert inputs is not None
    return ToolContract(
        f"hr_tool_{draft_id.hex}", plan.label, plan.description, hr_data_tools.parameters(inputs.input_key),
        _digest([plan.model_dump(mode="json"), inputs.model_dump(mode="json")]),
    )


async def draft(db: AsyncSession, user: User, dossier_id: uuid.UUID, data: DraftCapability) -> CapabilityDraft:
    require_manager(user)
    row = await hr.get_dossier(db, user, dossier_id)
    hr.require_revision(row, data.revision)
    resume, cap = _capability(row.resume, data)
    draft_id = uuid.uuid4()
    tool = await _resolve_tool(db, user, data, draft_id)
    model = await hr.resolve_hr_model(db, user, data.model_id)
    context: dict[str, object] = {
        "role": resume.role,
        "goal": resume.goal,
        "boundaries": resume.boundaries,
        "capability": cap.model_dump(mode="json"),
        "requirement_to_resolve": data.requirement,
    }
    sop = hr.confirmed_sop(row)
    authored_plan = None
    checks: list[ToolCheck] = []
    authored = data.authored_tool
    if sop is not None:
        context["confirmed_sop"] = sop.model_dump(mode="json")
    elif authored:
        raise HTTPException(409, "请先确认业务 SOP 再编写新 Tool")
    else:
        context["conversation"] = row.messages[-12:]

    if authored:
        tool_context = {
            "requirement": data.requirement or cap.name, "confirmed_sop": context["confirmed_sop"],
            "input_key": authored.input_key, "data_contract": authored.data_contract,
        }
        tool_messages = [
            LLMMessage(role="system", content=TOOL_RULES),
            LLMMessage(role="user", content=_canonical(tool_context)),
        ]
        try:
            authored_plan = await _complete_plan(model, tool_messages, DataToolPlan)
        except TimeoutError as exc:
            raise HTTPException(504, "HR 编写工具超时，请重试") from exc
        except (ValueError, LLMError, httpx.HTTPError) as exc:
            logger.warning("HR tool generation failed: dossier={} error_type={}", dossier_id, type(exc).__name__)
            raise HTTPException(502, "HR 未生成有效的只读工具规则，请重试") from exc
        tool = _authored_contract(data, authored_plan, draft_id)
        checks = hr_data_tools.preview_checks(authored_plan, authored)

    context["tool"] = tool.model_context() if tool else None
    messages = [
        LLMMessage(role="system", content=AUTHORING_SKILL
                   + "\n若提供 confirmed_sop，该 SOP 是已确认的规则、交付及操作边界。"
                   + "\nsteps 和 result_rules 各最多 8 项，把共用操作合并为一步。"
                   + "\n" + _canonical(SkillPlan.model_json_schema())),
        LLMMessage(role="user", content=_canonical(context)),
    ]
    if len(messages[1].content.encode()) > 100000:
        raise HTTPException(422, "制作材料过长，请缩减岗位资料")
    try:
        plan = await _complete_plan(model, messages, SkillPlan)
    except TimeoutError as exc:
        raise HTTPException(504, "HR 制作草稿超时，请重试") from exc
    except (ValueError, LLMError, httpx.HTTPError) as exc:
        logger.warning("HR capability generation failed: dossier={} model={} error_type={}",
                       dossier_id, model.id, type(exc).__name__)
        raise HTTPException(502, "HR 没能生成有效的 Skill 草稿，请重试") from exc

    row = await hr.get_dossier(db, user, dossier_id, lock=True)
    hr.require_revision(row, data.revision)
    markdown = _render_markdown(cap.name, plan, tool, f"hr-skill-{draft_id.hex}")
    db.add(AuditLog(
        id=draft_id, tenant_id=row.tenant_id, user_id=user.id, action=DRAFT_ACTION,
        details={
            "dossier_id": str(dossier_id), "request": data.model_dump(mode="json", exclude={"authored_tool"}),
            "model_id": str(model.id),
            "private_authoring": hr_data_tools.seal({
                "inputs": authored.model_dump(mode="json"),
                "plan": authored_plan.model_dump(mode="json"),
            }) if authored and authored_plan else None,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "tool_hash": tool.reference_hash if tool else None, "summary": _skill_description(plan), "markdown": markdown,
        },
    ))
    await query_dao.commit(db)
    return CapabilityDraft(
        id=draft_id, markdown=markdown, tool_name=tool.label if tool else None,
        sample_labels=[sample.label for sample in tool.source.samples] if tool and tool.source else [],
        authored_plan=authored_plan, tool_checks=checks,
    )


def _result_fields(response: dict) -> dict:
    result = response.get("result")
    if not isinstance(result, dict) or "error" in response or result.get("isError"):
        raise ValueError("MCP execution failed")
    fields = result.get("structuredContent")
    if isinstance(fields, dict):
        return fields
    content = result.get("content")
    if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
        item = content[0]
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            fields = json.loads(item["text"])
            if isinstance(fields, dict):
                return fields
    raise ValueError("MCP result is not a structured object")


async def _verify_tool(tool: ToolContract, source: ApprovedSource) -> list[str]:
    client = MCPClient(str(source.url))
    checks = []
    for sample in source.samples:
        try:
            if validate_tool_arguments(sample.arguments, tool.parameters):
                raise ValueError("Sample arguments do not match the schema")
            async with asyncio.timeout(MCP_TIMEOUT_SECONDS):
                fields = _result_fields(await client.call_tool_result(source.tool_name, sample.arguments))
            if any(key not in fields or _canonical(fields[key]) != _canonical(value) for key, value in sample.expected.items()):
                raise ValueError("Sample output did not match")
        except ValueError as exc:
            raise HTTPException(422, f"工具试跑未通过：{sample.label}。请检查参数和预期结果") from exc
        except Exception as exc:
            raise HTTPException(502, f"工具试跑失败：{sample.label}。请检查服务连接") from exc
        checks.append(sample.label)
    return checks


async def apply(db: AsyncSession, user: User, dossier_id: uuid.UUID, data: ApplyCapability) -> RecruitmentOut:
    require_manager(user)
    row = await hr.get_dossier(db, user, dossier_id)
    hr.require_revision(row, data.revision)
    saved = (await db.execute(select(AuditLog).where(
        AuditLog.id == data.draft_id, AuditLog.tenant_id == row.tenant_id,
        AuditLog.user_id == user.id, AuditLog.action == DRAFT_ACTION,
    ))).scalar_one_or_none()
    if not saved or saved.details["dossier_id"] != str(dossier_id):
        raise HTTPException(404, "此招聘记录没有该能力草稿")
    material = hr_data_tools.unseal(saved.details["private_authoring"]) if saved.details.get("private_authoring") else None
    draft_data = DraftCapability.model_validate({
        **saved.details["request"], "authored_tool": material["inputs"] if material else None,
    })
    hr.require_revision(row, draft_data.revision)
    _capability(row.resume, draft_data)
    authored = draft_data.authored_tool
    authored_plan = DataToolPlan.model_validate(material["plan"]) if material else None
    contract = (_authored_contract(draft_data, authored_plan, data.draft_id) if authored_plan
                else await _resolve_tool(db, user, draft_data, data.draft_id))
    if (contract.reference_hash if contract else None) != saved.details["tool_hash"]:
        raise HTTPException(409, "工具合同已变更，请重新制作草稿")

    source = contract.source if contract else None
    checks = await _verify_tool(contract, source) if contract and source else []
    if authored and authored_plan:
        try:
            hr_data_tools.validate_plan(authored_plan)
        except ValueError as exc:
            raise HTTPException(422, f"此工具草稿需重新生成：{exc}") from exc
        for check in hr_data_tools.preview_checks(authored_plan, authored):
            if not check.passed:
                raise HTTPException(422, f"工具试跑未通过：{check.label}。请修改业务规则或样例后再绑定。")
            checks.append(check.label)
    row = await hr.get_dossier(db, user, dossier_id, lock=True)
    hr.require_revision(row, data.revision)
    resume, cap = _capability(row.resume, draft_data)
    skill_reader_id = (await db.execute(select(Tool.id).where(
        Tool.name == "read_file", Tool.source == "builtin", *hr.tool_scope(row.tenant_id),
    ))).scalar_one_or_none()
    if skill_reader_id is None:
        raise HTTPException(409, "员工需要已启用的文件读取工具来加载 Skill")
    tool_id = draft_data.tool_id
    if contract and source:
        tool_id = data.draft_id
        db.add(Tool(
            id=tool_id, name=contract.name, display_name=contract.label,
            description=contract.description, parameters_schema=contract.parameters,
            mcp_server_url=str(source.url), mcp_server_name=source.label, mcp_tool_name=source.tool_name,
            type="mcp", category="custom", source="admin", tenant_id=row.tenant_id, is_default=False,
        ))

    if contract and authored and authored_plan:
        tool_id = data.draft_id
        db.add(Tool(
            id=tool_id, name=contract.name, display_name=contract.label,
            description=contract.description, parameters_schema=contract.parameters,
            type=hr_data_tools.TOOL_TYPE, category="custom", source="admin", tenant_id=row.tenant_id, is_default=False,
            config={hr_data_tools.PAYLOAD_KEY: hr_data_tools.seal({
                "dataset": authored.dataset, "input_key": authored.input_key,
                "plan": authored_plan.model_dump(mode="json"),
            })},
        ))

    folder = f"hr-skill-{data.draft_id.hex}"
    skill = Skill(
        id=data.draft_id, name=f"{cap.name[:85]} · {data.draft_id.hex[:8]}", folder_name=folder,
        description=saved.details["summary"],
        category="custom", tenant_id=row.tenant_id,
        files=[SkillFile(path="SKILL.md", content=saved.details["markdown"])],
    )
    db.add(skill)
    prior_hr_skills = set((await db.execute(select(Skill.id).where(
        Skill.id.in_(cap.skill_ids), Skill.tenant_id == row.tenant_id,
        Skill.folder_name.in_([f"hr-skill-{ident.hex}" for ident in cap.skill_ids]),
    ))).scalars()) if cap.skill_ids else set()
    prior_tool_ids = {str(ident) for ident in prior_hr_skills}
    if prior_hr_skills:
        added_tools = (await db.execute(select(AuditLog.details["added_tool_id"].as_string()).where(
            AuditLog.tenant_id == row.tenant_id, AuditLog.user_id == user.id, AuditLog.action == BOUND_ACTION,
            AuditLog.details["dossier_id"].as_string() == str(dossier_id),
            AuditLog.details["skill_id"].as_string().in_(prior_tool_ids),
        ))).scalars()
        prior_tool_ids.update(ident for ident in added_tools if ident)
    cap.skill_ids = [ident for ident in cap.skill_ids if ident not in prior_hr_skills] + [skill.id]
    cap.tool_ids = [ident for ident in cap.tool_ids if str(ident) not in prior_tool_ids]
    added_tool_id = str(tool_id) if tool_id and tool_id not in cap.tool_ids else None
    for capability_tool_id in (tool_id, skill_reader_id):
        if capability_tool_id and capability_tool_id not in cap.tool_ids:
            cap.tool_ids.append(capability_tool_id)
    if draft_data.requirement:
        cap.needs_setup.remove(draft_data.requirement)
    try:
        resume = Resume.model_validate(resume.model_dump())
    except ValidationError as exc:
        raise HTTPException(422, "此项能力关联的资源已达上限") from exc
    await db.flush()
    await hr.validate_resume(db, user, resume)
    row.resume = resume.model_dump(mode="json")
    row.revision += 1
    db.add(AuditLog(
        tenant_id=row.tenant_id, user_id=user.id, action=BOUND_ACTION,
        details={"dossier_id": str(row.id), "revision": row.revision, "draft_id": str(data.draft_id),
                 "skill_id": str(skill.id), "tool_id": str(tool_id) if tool_id else None,
                 "added_tool_id": added_tool_id, "tool_checks": checks},
    ))
    await db.flush()
    await db.refresh(row)
    response = RecruitmentOut.model_validate(row)
    await query_dao.commit(db)
    return response
