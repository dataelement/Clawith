"""Resolve Clawith agent workspace, model config, and prompt inputs for dsh."""

from __future__ import annotations

import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models.agent import Agent
from app.models.llm import LLMModel
from app.services.agent_runtime.state import RunInputSnapshots
from app.services.dsh_runtime.adapter import DshEngineError, DshHarnessConfigSpec
from app.services.dsh_runtime.pool import DshProcessKey
from app.services.llm.utils import get_model_api_key

_DSH_PROVIDER_MAP: dict[str, str] = {
    "deepseek": "deepseek-official",
    "deepseek-official": "deepseek-official",
    "anthropic": "deepseek-official",
    "minimax": "deepseek-official",
    "custom": "deepseek-official",
    "openai": "deepseek-official",
    "openai_compatible": "deepseek-official",
    "openai-compatible": "deepseek-official",
    "openrouter": "deepseek-official",
    "dashscope": "deepseek-official",
    "qwen": "deepseek-official",
    "moonshot": "deepseek-official",
    "zhipu": "deepseek-official",
    "siliconflow": "deepseek-official",
    "volcengine": "deepseek-official",
}


def normalize_dsh_base_url(base_url: str | None) -> str | None:
    """Normalize provider base_url for dsh's Messages wire protocol."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return None
    # MiniMax exposes its Anthropic/Messages endpoint at /anthropic rather than /v1.
    if cleaned.endswith(("api.minimaxi.com/v1", "api.minimax.io/v1")):
        return cleaned[:-3] + "/anthropic"
    return cleaned


@dataclass(frozen=True, slots=True)
class ResolvedDshExecutionContext:
    """Resolved runtime directories, provider credentials, and pool key."""

    process_key: DshProcessKey
    harness_spec: DshHarnessConfigSpec
    dsh_session_id: str
    prompt: str


def resolve_dsh_provider(clawith_provider: str) -> str:
    """Map a Clawith LLMModel provider name to a dsh provider identifier."""
    normalized = (clawith_provider or "").strip().lower()
    mapped = _DSH_PROVIDER_MAP.get(normalized)
    if mapped is None:
        raise DshEngineError(
            "dsh_unsupported_provider",
            f"Provider {clawith_provider!r} is not supported by the dsh runtime engine",
            retryable=False,
        )
    return mapped


def resolve_dsh_home(settings: Settings, *, tenant_id: str, agent_id: str) -> str:
    """Return an isolated per-agent dsh_home directory (never ~/.dsh)."""
    if settings.AGENT_RUNTIME_DSH_HOME_ROOT.strip():
        root = Path(settings.AGENT_RUNTIME_DSH_HOME_ROOT.strip())
    else:
        root = Path(settings.AGENT_DATA_DIR or tempfile.gettempdir()) / ".dsh_homes"
    target = (root / tenant_id / agent_id).resolve()
    target.mkdir(parents=True, exist_ok=True)
    return str(target)


def resolve_agent_workspace(settings: Settings, *, agent_id: str) -> str:
    """Return the local workspace directory for an Agent."""
    base = Path(settings.AGENT_DATA_DIR or tempfile.gettempdir()) / agent_id / "workspace"
    target = base.resolve()
    target.mkdir(parents=True, exist_ok=True)
    return str(target)


def _extract_user_prompt(goal: str, snapshots: RunInputSnapshots) -> str:
    """Build the turn prompt from the captured RunInputSnapshots and goal."""
    initial = snapshots.initial_input
    for key in ("user_message", "message", "content", "prompt", "text"):
        raw = initial.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return goal.strip()


def _read_agent_file_if_exists(base: Path, rel_path: str, max_chars: int) -> str:
    path = base / rel_path
    if not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return text[:max_chars]


def build_dsh_turn_prompt(
    *,
    settings: Settings,
    agent_id: str,
    goal: str,
    snapshots: RunInputSnapshots,
    include_agent_identity: bool,
) -> str:
    """Assemble the prompt sent to dsh, prepending soul/memory on first turn."""
    user_prompt = _extract_user_prompt(goal, snapshots)
    if not include_agent_identity:
        return user_prompt

    agent_root = Path(settings.AGENT_DATA_DIR or tempfile.gettempdir()) / agent_id
    sections: list[str] = []
    soul = _read_agent_file_if_exists(agent_root, "soul.md", 12000)
    if soul:
        sections.append(f"<agent_soul>\n{soul}\n</agent_soul>")
    memory = _read_agent_file_if_exists(agent_root, "memory/memory.md", 4000)
    if memory:
        sections.append(f"<agent_memory>\n{memory}\n</agent_memory>")

    if not sections:
        return user_prompt
    preamble = "\n\n".join(sections)
    return f"{preamble}\n\n{user_prompt}"


async def resolve_dsh_execution_context(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    model_id: uuid.UUID,
    thread_id: str,
    goal: str,
    snapshots: RunInputSnapshots,
    include_agent_identity: bool,
) -> ResolvedDshExecutionContext:
    """Load pinned model credentials and build dsh execution configuration."""
    runtime_settings = settings or get_settings()

    model_result = await db.execute(
        select(LLMModel).where(LLMModel.id == model_id, LLMModel.deleted_at.is_(None))
    )
    model = model_result.scalar_one_or_none()
    if model is None or not model.enabled:
        raise DshEngineError(
            "dsh_model_unavailable",
            f"Pinned LLMModel {model_id} is missing or disabled",
            retryable=False,
        )

    agent_result = await db.execute(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.tenant_id == tenant_id,
            Agent.deleted_at.is_(None),
        )
    )
    agent = agent_result.scalar_one_or_none()
    if agent is None:
        raise DshEngineError(
            "dsh_agent_unavailable",
            f"Agent {agent_id} does not exist in tenant {tenant_id}",
            retryable=False,
        )

    dsh_provider = resolve_dsh_provider(model.provider)
    api_key = get_model_api_key(model)
    base_url = normalize_dsh_base_url(model.base_url)
    dsh_home = resolve_dsh_home(
        runtime_settings,
        tenant_id=str(tenant_id),
        agent_id=str(agent_id),
    )
    cwd = resolve_agent_workspace(runtime_settings, agent_id=str(agent_id))
    prompt = build_dsh_turn_prompt(
        settings=runtime_settings,
        agent_id=str(agent_id),
        goal=goal,
        snapshots=snapshots,
        include_agent_identity=include_agent_identity,
    )

    spec = DshHarnessConfigSpec(
        dsh_home=dsh_home,
        cwd=cwd,
        provider=dsh_provider,
        model=model.model,
        base_url=base_url,
        api_key=api_key or None,
        max_tokens=model.max_output_tokens,
        profile=runtime_settings.AGENT_RUNTIME_DSH_PROFILE,
        initialize_timeout_seconds=runtime_settings.AGENT_RUNTIME_DSH_INITIALIZE_TIMEOUT_SECONDS,
        request_timeout_seconds=runtime_settings.AGENT_RUNTIME_DSH_REQUEST_TIMEOUT_SECONDS,
    )
    process_key = DshProcessKey(
        tenant_id=str(tenant_id),
        agent_id=str(agent_id),
        model_id=str(model_id),
        cwd=cwd,
        dsh_home=dsh_home,
        provider=dsh_provider,
        base_url=base_url or "",
    )
    return ResolvedDshExecutionContext(
        process_key=process_key,
        harness_spec=spec,
        dsh_session_id=f"clawith-{thread_id}",
        prompt=prompt,
    )
