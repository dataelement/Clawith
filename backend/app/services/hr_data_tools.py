"""Tenant-bound HR Tools generated as bounded, read-only JSON expressions."""

import hashlib
import json
import operator
import re
import uuid

from pydantic import JsonValue, ValidationError
from sqlalchemy import select

from app.config import get_settings
from app.core.security import decrypt_data, encrypt_data
from app.database import async_session
from app.models.agent import Agent
from app.models.tool import AgentTool, Tool
from app.schemas.recruitment_authoring import AuthoredToolInput, DataToolPlan, ToolCheck
from app.services.agent_runtime.tool_contracts import ToolContractError, ToolExecutionBinding
from app.services.agent_runtime.tool_execution import ToolExecutionOutcome

TOOL_TYPE = "hr_data"
PAYLOAD_KEY = "private_snapshot"
ARITIES = {
    "ref": (1, 1), "get": (2, 8), "if": (3, 3), "coalesce": (2, 2),
    "and": (2, 8), "or": (2, 8), "not": (1, 1), "eq": (2, 2),
    "ne": (2, 2), "gt": (2, 2), "sub": (2, 2), "mul": (2, 2),
    "add": (2, 2), "max": (2, 2), "len": (1, 1), "list": (0, 40),
    "collect": (3, 3),
}
ARITHMETIC = {"gt": operator.gt, "sub": operator.sub, "mul": operator.mul,
              "add": operator.add, "max": max}


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def seal(value: dict) -> str:
    return encrypt_data(canonical(value), get_settings().SECRET_KEY)


def unseal(value: str) -> dict:
    return json.loads(decrypt_data(value, get_settings().SECRET_KEY))


def parameters(field: str) -> dict:
    return {"type": "object", "properties": {field: {"type": "string", "minLength": 1, "maxLength": 120}},
            "required": [field], "additionalProperties": False}


def _expression(
    expr: JsonValue,
    dependencies: dict[str, frozenset[str]],
    depth: int = 0,
) -> tuple[int, frozenset[str]]:
    """Check every branch before a version can be published."""
    if depth > 20:
        raise ValueError("规则嵌套太深")
    if isinstance(expr, list):
        if not expr or not isinstance(expr[0], str) or expr[0] not in ARITIES:
            invalid = expr[0] if expr and isinstance(expr[0], str) else ""
            hint = f"（{invalid}）" if re.fullmatch(r"[A-Za-z_]{1,24}", invalid) else ""
            raise ValueError("规则包含不支持的表达式" + hint)
        action, *args = expr
        low, high = ARITIES[action]
        if not low <= len(args) <= high:
            raise ValueError(f"表达式 {action} 需要 {low}–{high} 个参数")
        if action == "ref":
            if not isinstance(args[0], str) or args[0] not in dependencies:
                raise ValueError(
                    "规则引用了尚未定义的变量，可用变量为 "
                    + ", ".join(sorted(dependencies))
                )
            return 1, dependencies[args[0]]
        if action == "collect":
            collection_count, collection_dependencies = _expression(
                args[0], dependencies, depth + 1
            )
            item_dependencies = {**dependencies, "item": collection_dependencies}
            children = [
                _expression(arg, item_dependencies, depth + 1) for arg in args[1:]
            ]
            return (
                1 + collection_count + sum(count for count, _ in children),
                collection_dependencies.union(
                    *(child_dependencies for _, child_dependencies in children)
                ),
            )
        children = [_expression(arg, dependencies, depth + 1) for arg in args]
        return (
            1 + sum(count for count, _ in children),
            frozenset().union(*(child_dependencies for _, child_dependencies in children)),
        )
    if isinstance(expr, dict):
        children = [
            _expression(value, dependencies, depth + 1) for value in expr.values()
        ]
        return (
            1 + sum(count for count, _ in children),
            frozenset().union(*(child_dependencies for _, child_dependencies in children)),
        )
    return 1, frozenset()


def validate_plan(plan: DataToolPlan) -> None:
    if len(canonical(plan.model_dump()).encode()) > 16_000:
        raise ValueError("工具规则过长")
    dependencies = {"id": frozenset({"id"}), "data": frozenset({"data"})}
    count = 0
    for step in plan.steps:
        if step.name in dependencies or step.name == "item":
            raise ValueError("规则变量名称重复或保留")
        step_count, step_dependencies = _expression(step.value, dependencies)
        count += step_count
        dependencies[step.name] = step_dependencies
    result_count, result_dependencies = _expression(plan.result, dependencies)
    if count + result_count > 400:
        raise ValueError("工具规则太复杂")
    if not {"id", "data"}.issubset(result_dependencies):
        raise ValueError("工具结果必须按输入单号读取快照数据")


class Evaluation:
    def __init__(self):
        self.remaining = 2500

    def run(self, expr: JsonValue, env: dict) -> JsonValue:
        self.remaining -= 1
        if self.remaining < 0:
            raise ValueError("工具处理的数据超出计算上限")
        if isinstance(expr, dict):
            return {key: self.run(value, env) for key, value in expr.items()}
        if not isinstance(expr, list):
            return expr
        action, *args = expr
        if action == "ref":
            return env[args[0]]
        if action == "if":
            return self.run(args[1] if self.run(args[0], env) else args[2], env)
        if action == "and":
            return all(self.run(arg, env) for arg in args)
        if action == "or":
            return any(self.run(arg, env) for arg in args)
        if action == "coalesce":
            value = self.run(args[0], env)
            return self.run(args[1], env) if value is None else value
        if action == "collect":
            collection = self.run(args[0], env)
            if not isinstance(collection, list) or len(collection) > 100:
                raise ValueError("筛选输入必须是最多 100 项的数组")
            result = []
            for item in collection:
                scope = {**env, "item": item}
                if self.run(args[1], scope):
                    result.append(self.run(args[2], scope))
            return result
        values = [self.run(arg, env) for arg in args]
        if action == "get":
            value, *path = values
            for key in path:
                value = value.get(key) if isinstance(value, dict) and isinstance(key, str) else None
            return value
        if action == "list":
            return values
        if action == "not":
            return not values[0]
        if action == "len":
            if not isinstance(values[0], (list, dict, str)):
                raise ValueError("长度操作需要数组、对象或文本")
            return len(values[0])
        if action == "eq":
            return type(values[0]) is type(values[1]) and values[0] == values[1]
        if action == "ne":
            return type(values[0]) is not type(values[1]) or values[0] != values[1]
        if any(type(value) not in (int, float) or abs(value) > 10**12 for value in values):
            raise ValueError("数值运算需要合法数值")
        return ARITHMETIC[action](*values)


def _result_size(value: JsonValue, remaining: int, raw_container_ids: set[int], depth: int = 0) -> int:
    if depth > 26 or remaining <= 0:
        raise ValueError("工具返回超出大小或嵌套上限")
    if isinstance(value, (list, dict)):
        if id(value) in raw_container_ids:
            raise ValueError("工具返回不能包含未经整理的原始数据集合")
        remaining -= len(value) + 2
        if isinstance(value, dict):
            for key, child in value.items():
                remaining -= len(canonical(key).encode()) + 1
                remaining = _result_size(child, remaining, raw_container_ids, depth + 1)
        else:
            for child in value:
                remaining = _result_size(child, remaining, raw_container_ids, depth + 1)
        return remaining
    return remaining - len(canonical(value).encode())


def _raw_container_ids(value: JsonValue) -> set[int]:
    """Identify every mutable container owned by the private input snapshot."""
    containers: set[int] = set()
    pending = [value]
    while pending:
        current = pending.pop()
        if not isinstance(current, (dict, list)) or id(current) in containers:
            continue
        containers.add(id(current))
        pending.extend(current.values() if isinstance(current, dict) else current)
    return containers


def run_tool(plan: DataToolPlan, dataset: dict, field: str, arguments: dict) -> dict:
    identifier = arguments.get(field)
    if set(arguments) != {field} or not isinstance(identifier, str) or not 1 <= len(identifier) <= 120:
        raise ValueError("请输入正确的单据编号")
    env = {"id": identifier, "data": dataset}
    evaluation = Evaluation()
    for step in plan.steps:
        env[step.name] = evaluation.run(step.value, env)
    result = evaluation.run(plan.result, env)
    if not isinstance(result, dict) or not result or _result_size(result, 8000, _raw_container_ids(dataset)) < 0:
        raise ValueError("工具返回必须为大小合规的 JSON 对象")
    return result


def preview_checks(plan: DataToolPlan, inputs: AuthoredToolInput) -> list[ToolCheck]:
    checks = []
    for sample in inputs.samples:
        try:
            result = run_tool(plan, inputs.dataset, inputs.input_key, sample.arguments)
            ok = all(key in result and canonical(result[key]) == canonical(expected)
                     for key, expected in sample.expected.items())
        except ValueError:
            result, ok = None, False
        checks.append(ToolCheck(label=sample.label, passed=ok, expected=sample.expected, actual=result))
    return checks


def _digest(tool: Tool) -> str:
    return hashlib.sha256(canonical([tool.name, tool.parameters_schema, tool.config]).encode()).hexdigest()


def _assigned_tools(agent_id: uuid.UUID):
    return (select(Tool, AgentTool).join(AgentTool, AgentTool.tool_id == Tool.id)
            .join(Agent, Agent.id == AgentTool.agent_id)
            .where(Agent.id == agent_id, Tool.tenant_id == Agent.tenant_id, Tool.type == TOOL_TYPE,
                   Tool.source == "admin", Tool.enabled.is_(True), AgentTool.enabled.is_(True)))


async def runtime_bindings(agent_id: uuid.UUID) -> dict[str, dict]:
    async with async_session() as db:
        rows = (await db.execute(_assigned_tools(agent_id))).all()
    return {
        tool.name: ToolExecutionBinding(kind=TOOL_TYPE, handler_key=tool.name, credential_ref=str(assignment.id),
                                        target={"tool_id": str(tool.id), "digest": _digest(tool)}).to_json()
        for tool, assignment in rows if (tool.config or {}).get(PAYLOAD_KEY)
    }


def _failed(message: str, code: str) -> ToolExecutionOutcome:
    return ToolExecutionOutcome(status="failed", result_summary=message, result_ref=None, error_code=code)


async def execute_bound_tool(raw_binding: dict, name: str, agent_id: uuid.UUID,
                             tenant_id: str | None, arguments: dict) -> ToolExecutionOutcome:
    try:
        binding = ToolExecutionBinding.from_json(raw_binding)
        if binding.kind != TOOL_TYPE or binding.handler_key != name or not tenant_id:
            raise ValueError
        tool_id = uuid.UUID(str(binding.target["tool_id"]))
        assignment_id = uuid.UUID(binding.credential_ref or "")
        tenant = uuid.UUID(tenant_id)
    except (ToolContractError, KeyError, TypeError, ValueError):
        return _failed("工具绑定无效，请刷新可用工具。", "hr_tool_binding_invalid")
    async with async_session() as db:
        row = (await db.execute(_assigned_tools(agent_id).where(
            Tool.id == tool_id, AgentTool.id == assignment_id, Tool.tenant_id == tenant,
        ))).one_or_none()
    if row is None or row[0].name != name or _digest(row[0]) != binding.target.get("digest"):
        return _failed("工具已停用、未分配或版本已变更。", "hr_tool_unavailable")
    tool = row[0]
    try:
        payload = unseal(tool.config[PAYLOAD_KEY])
        plan = DataToolPlan.model_validate(payload["plan"])
        validate_plan(plan)
        result = run_tool(plan, payload["dataset"], payload["input_key"], arguments)
    except (KeyError, TypeError, ValueError, ValidationError):
        return _failed("工具无法按当前规则处理该输入，请核对单号和数据。", "hr_tool_data_invalid")
    return ToolExecutionOutcome(status="succeeded", result_summary=canonical(result), result_ref=None)
