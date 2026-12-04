"""Standalone, stateless HTTP runtime server wrapping DeepSeek Harness (dsh).

This entrypoint runs with ZERO PostgreSQL or Clawith ORM dependencies so it can
be deployed as an optional, lightweight sidecar/service for platforms such as
BiSheng (Option A headless runtime topology).
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.services.dsh_runtime.adapter import (
    DshEngineAdapter,
    DshEngineError,
    DshHarnessConfigSpec,
    DshTurnRequest,
)
from app.services.dsh_runtime.pool import DshProcessKey, DshProcessPool
from app.services.dsh_runtime.provider_map import (
    normalize_dsh_base_url,
    resolve_dsh_provider,
)

_DEFAULT_HOME_ROOT = Path(
    os.environ.get("DSH_RUNTIME_HOME_ROOT", "").strip()
    or (Path(tempfile.gettempdir()) / "clawith-dsh-runtime")
)
_MAX_PROCESSES = int(os.environ.get("DSH_RUNTIME_MAX_PROCESSES", "16"))
_IDLE_TTL_SECONDS = float(os.environ.get("DSH_RUNTIME_IDLE_TTL_SECONDS", "300"))
_INIT_TIMEOUT_SECONDS = float(os.environ.get("DSH_RUNTIME_INIT_TIMEOUT_SECONDS", "30"))
_REQUEST_TIMEOUT_SECONDS = float(
    os.environ.get("DSH_RUNTIME_REQUEST_TIMEOUT_SECONDS", "120")
)
_PROFILE = os.environ.get("DSH_RUNTIME_PROFILE", "sdk").strip() or "sdk"
_SERVICE_TOKEN = os.environ.get("DSH_RUNTIME_TOKEN", "").strip()


class ModelSettingsIn(BaseModel):
    """Caller-resolved LLM credentials passed per turn (never stored in runtime)."""

    provider: str = Field(default="openai", min_length=1, max_length=64)
    model: str = Field(..., min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=1024)
    max_tokens: int | None = Field(default=None, gt=0)


class ExecuteTurnIn(BaseModel):
    """Stateless turn execution request from a host platform (e.g. BiSheng)."""

    tenant_id: str = Field(..., min_length=1, max_length=128)
    employee_id: str = Field(..., min_length=1, max_length=128)
    session_id: str = Field(..., min_length=1, max_length=200)
    prompt: str = Field(..., min_length=1, max_length=200_000)
    soul_markdown: str = Field(default="", max_length=32_000)
    memory_markdown: str = Field(default="", max_length=16_000)
    resume_existing: bool = False
    model_settings: ModelSettingsIn


class ExecuteTurnOut(BaseModel):
    """Normalized turn outcome and telemetry for host UI rendering."""

    session_id: str
    final_response: str
    finish_reason: str | None = None
    duration_ms: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    total_tokens: int
    tool_calls: int
    steps: int
    runtime_engine: str = "dsh"
    trace: list[dict[str, Any]] = Field(default_factory=list)


def _assemble_prompt(req: ExecuteTurnIn) -> str:
    if req.resume_existing:
        return req.prompt.strip()
    sections: list[str] = []
    if req.soul_markdown.strip():
        sections.append(f"<agent_soul>\n{req.soul_markdown.strip()}\n</agent_soul>")
    if req.memory_markdown.strip():
        sections.append(f"<agent_memory>\n{req.memory_markdown.strip()}\n</agent_memory>")
    if not sections:
        return req.prompt.strip()
    return "\n\n".join(sections) + "\n\n" + req.prompt.strip()


def _verify_token(authorization: str | None) -> None:
    if not _SERVICE_TOKEN:
        return
    expected = f"Bearer {_SERVICE_TOKEN}"
    if authorization != expected:
        raise HTTPException(status_code=401, detail="invalid_runtime_token")


def create_dsh_runtime_app(
    *,
    pool: DshProcessPool | None = None,
    adapter: DshEngineAdapter | None = None,
    home_root: Path | None = None,
) -> FastAPI:
    """Create the standalone FastAPI app owning one bounded DshProcessPool."""
    runtime_pool = pool or DshProcessPool(
        max_processes=_MAX_PROCESSES,
        idle_ttl_seconds=_IDLE_TTL_SECONDS,
    )
    runtime_adapter = adapter or DshEngineAdapter()
    resolved_home_root = (home_root or _DEFAULT_HOME_ROOT).resolve()

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await runtime_pool.close_all()

    app = FastAPI(
        title="Clawith DSH Runtime Service",
        version="0.1.0",
        lifespan=_lifespan,
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "runtime_engine": "dsh",
            "profile": _PROFILE,
            "active_processes": runtime_pool.active_count,
            "max_processes": _MAX_PROCESSES,
        }

    @app.post("/v1/turns", response_model=ExecuteTurnOut)
    async def execute_turn(
        body: ExecuteTurnIn,
        authorization: str | None = Header(default=None),
    ) -> ExecuteTurnOut:
        _verify_token(authorization)
        try:
            dsh_provider = resolve_dsh_provider(body.model_settings.provider)
        except DshEngineError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        base_url = normalize_dsh_base_url(body.model_settings.base_url)
        dsh_home = (resolved_home_root / "homes" / body.tenant_id / body.employee_id).resolve()
        cwd = (resolved_home_root / "workspaces" / body.tenant_id / body.employee_id).resolve()
        dsh_home.mkdir(parents=True, exist_ok=True)
        cwd.mkdir(parents=True, exist_ok=True)

        spec = DshHarnessConfigSpec(
            dsh_home=str(dsh_home),
            cwd=str(cwd),
            provider=dsh_provider,
            model=body.model_settings.model,
            base_url=base_url,
            api_key=body.model_settings.api_key or None,
            max_tokens=body.model_settings.max_tokens,
            profile=_PROFILE,
            initialize_timeout_seconds=_INIT_TIMEOUT_SECONDS,
            request_timeout_seconds=_REQUEST_TIMEOUT_SECONDS,
        )
        key = DshProcessKey(
            tenant_id=body.tenant_id,
            agent_id=body.employee_id,
            model_id=body.model_settings.model,
            cwd=str(cwd),
            dsh_home=str(dsh_home),
            provider=dsh_provider,
            base_url=base_url or "",
        )
        dsh_session_id = (
            body.session_id
            if body.session_id.startswith("bisheng-") or body.session_id.startswith("clawith-")
            else f"bisheng-{body.session_id}"
        )
        turn_req = DshTurnRequest(
            session_id=dsh_session_id,
            prompt=_assemble_prompt(body),
            resume_existing=body.resume_existing,
        )
        try:
            async with runtime_pool.acquire(key, spec) as harness:
                result = await runtime_adapter.run_turn(harness, turn_req)
        except DshEngineError as exc:
            status_code = 503 if exc.retryable else 502
            raise HTTPException(status_code=status_code, detail=f"{exc.code}: {exc}") from exc

        return ExecuteTurnOut(
            session_id=result.session_id,
            final_response=result.final_response,
            finish_reason=result.finish_reason,
            duration_ms=result.duration_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cache_read_tokens=result.cache_read_tokens,
            total_tokens=result.total_tokens,
            tool_calls=result.tool_calls_observed,
            steps=result.steps_count,
            runtime_engine="dsh",
            trace=list(result.trace),
        )

    return app


app = create_dsh_runtime_app()
