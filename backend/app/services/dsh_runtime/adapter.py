"""Async adapter around the synchronous DeepSeek Harness Python SDK."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

from deepseek_harness import (
    DeepSeekHarness,
    DeepSeekHarnessConfig,
    Notification,
    RunResult,
    SdkProtocolError,
    Session,
)

logger = logging.getLogger(__name__)


class DshEngineError(RuntimeError):
    """Normalized error raised by the dsh execution adapter."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class DshHarnessConfigSpec:
    """Immutable startup configuration for one isolated dsh runtime process."""

    dsh_home: str
    cwd: str
    provider: str
    model: str
    base_url: str | None = None
    api_key: str | None = None
    max_tokens: int | None = None
    profile: str = "sdk"
    initialize_timeout_seconds: float = 30.0
    request_timeout_seconds: float | None = None
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DshStreamDelta:
    """One live streaming observation emitted during a dsh turn."""

    kind: Literal["text", "tool_call", "tool_result", "status"]
    content: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DshTurnRequest:
    """Input for executing or resuming one turn inside a dsh Session."""

    session_id: str
    prompt: str
    resume_existing: bool = False
    permission_mode: str | None = None


@dataclass(frozen=True, slots=True)
class DshTurnResult:
    """Normalized outcome of one completed dsh turn."""

    session_id: str
    final_response: str
    finish_reason: str | None
    events: tuple[dict[str, Any], ...] = ()
    tool_calls_observed: int = 0
    duration_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0
    steps_count: int = 0
    trace: tuple[dict[str, Any], ...] = ()


class DshSessionProtocol(Protocol):
    """Minimal Session surface consumed by DshEngineAdapter (test-injectable)."""

    id: str

    def run(
        self,
        input: str | list[dict[str, Any]],
        *,
        on_notification: Callable[[Notification], None] | None = None,
    ) -> RunResult: ...


class DshHarnessProtocol(Protocol):
    """Minimal DeepSeekHarness surface consumed by pool and adapter."""

    def start(self) -> None: ...

    def close(self) -> None: ...

    def start_session(self, session_id: str | None = None) -> DshSessionProtocol: ...

    def resume_session(
        self,
        session_id: str,
        options: dict[str, Any] | None = None,
    ) -> DshSessionProtocol: ...


def build_default_harness(spec: DshHarnessConfigSpec) -> DshHarnessProtocol:
    """Construct a real DeepSeekHarness instance from a resolved config spec."""
    config = DeepSeekHarnessConfig(
        provider=spec.provider,
        model=spec.model,
        max_tokens=spec.max_tokens,
        cwd=spec.cwd,
        profile=spec.profile,
        dsh_home=spec.dsh_home,
        env=dict(spec.env),
        initialize_timeout_seconds=spec.initialize_timeout_seconds,
        request_timeout_seconds=spec.request_timeout_seconds,
        base_url=spec.base_url,
        api_key=spec.api_key,
    )
    return cast(DshHarnessProtocol, DeepSeekHarness(config=config))


def extract_stream_delta(notification: Notification) -> DshStreamDelta | None:
    """Extract a normalized live delta from one dsh JSON-RPC Notification."""
    method = notification.method
    payload = notification.payload
    if not isinstance(payload, dict):
        return None

    # Live streaming assistant chunks.
    if method == "session.event":
        event = payload.get("event")
        if not isinstance(event, dict):
            return None
        event_type = event.get("type")
        raw_data = event.get("data")
        data: dict[str, Any] = dict(raw_data) if isinstance(raw_data, dict) else {}

        if event_type in {"agent/assistant-stream", "assistant/delta", "assistant/chunk"}:
            delta_text = (
                data.get("delta")
                or data.get("text")
                or data.get("content")
                or event.get("delta")
                or event.get("text")
            )
            if isinstance(delta_text, str) and delta_text:
                return DshStreamDelta(kind="text", content=delta_text, payload=data)
            return None

        if event_type == "tool/call":
            return DshStreamDelta(kind="tool_call", payload=data)

        if event_type == "tool/result":
            return DshStreamDelta(kind="tool_result", payload=data)

    if method == "session.status":
        status = payload.get("status")
        if isinstance(status, str) and status:
            return DshStreamDelta(kind="status", content=status, payload=dict(payload))

    return None


def _extract_turn_metrics(
    events: tuple[dict[str, Any], ...],
) -> tuple[int, int, int, int, int, tuple[dict[str, Any], ...]]:
    """Extract bounded token usage, step count, and concise trace from dsh events."""
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    steps_count = 0
    trace: list[dict[str, Any]] = []

    for event in events:
        event_type = event.get("type")
        raw_data = event.get("data")
        data: dict[str, Any] = dict(raw_data) if isinstance(raw_data, dict) else {}

        if event_type == "step/end":
            steps_count += 1
        elif event_type == "tool/call":
            tool_name = str(data.get("name") or data.get("tool") or "tool")
            if len(trace) < 20:
                trace.append({"type": "tool_call", "name": tool_name})
        elif event_type == "assistant/message":
            usage = data.get("usage")
            if not isinstance(usage, dict):
                message = data.get("message")
                usage = message.get("usage") if isinstance(message, dict) else None
            if isinstance(usage, dict):
                in_tok = int(usage.get("input_tokens") or usage.get("inputTokens") or usage.get("prompt_tokens") or 0)
                out_tok = int(usage.get("output_tokens") or usage.get("outputTokens") or usage.get("completion_tokens") or 0)
                cache_tok = int(
                    usage.get("cache_read_input_tokens")
                    or usage.get("cacheReadInputTokens")
                    or usage.get("cache_read_tokens")
                    or 0
                )
                input_tokens += in_tok
                output_tokens += out_tok
                cache_read_tokens += cache_tok

    total_tokens = input_tokens + output_tokens + cache_read_tokens
    return (
        input_tokens,
        output_tokens,
        cache_read_tokens,
        total_tokens,
        max(steps_count, 1 if events else 0),
        tuple(trace),
    )


class DshEngineAdapter:
    """Execute dsh turns asynchronously while streaming live notifications."""

    async def run_turn(
        self,
        harness: DshHarnessProtocol,
        request: DshTurnRequest,
        *,
        on_delta: Callable[[DshStreamDelta], Coroutine[Any, Any, None]] | None = None,
    ) -> DshTurnResult:
        """Execute one turn on the provided harness without blocking the event loop."""
        loop = asyncio.get_running_loop()
        started_at = time.monotonic()
        pending_tasks: list[concurrent.futures.Future[None]] = []
        tool_call_count = 0

        def _handle_notification(notification: Notification) -> None:
            nonlocal tool_call_count
            delta = extract_stream_delta(notification)
            if delta is None:
                return
            if delta.kind == "tool_call":
                tool_call_count += 1
            if on_delta is not None:
                future = asyncio.run_coroutine_threadsafe(on_delta(delta), loop)
                pending_tasks.append(future)

        def _run_sync() -> RunResult:
            harness.start()
            session: DshSessionProtocol | Session
            if request.resume_existing:
                try:
                    if request.permission_mode is not None:
                        session = harness.resume_session(
                            request.session_id,
                            options={"permission_mode": request.permission_mode},
                        )
                    else:
                        session = harness.resume_session(request.session_id)
                except Exception as exc:
                    if "already open" not in str(exc).lower():
                        raise
                    # Session is already warm in this pooled dsh process.
                    session = harness.start_session(request.session_id)
                return session.run(request.prompt, on_notification=_handle_notification)
            try:
                session = harness.start_session(request.session_id)
                return session.run(request.prompt, on_notification=_handle_notification)
            except Exception as exc:
                if "already exists" not in str(exc).lower():
                    raise
                # After a worker restart, a prior turn's persisted dsh session
                # already exists on disk; resume it to preserve continuity.
                session = harness.resume_session(request.session_id)
                return session.run(request.prompt, on_notification=_handle_notification)

        try:
            result = await asyncio.to_thread(_run_sync)
        except TimeoutError as exc:
            raise DshEngineError(
                "dsh_timeout",
                f"DeepSeek Harness timed out while executing session {request.session_id}",
                retryable=True,
            ) from exc
        except SdkProtocolError as exc:
            raise DshEngineError(
                "dsh_protocol_error",
                f"DeepSeek Harness protocol error: {exc}",
                retryable=True,
            ) from exc
        except DshEngineError:
            raise
        except Exception as exc:
            raise DshEngineError(
                "dsh_execution_failed",
                f"DeepSeek Harness execution failed: {exc}",
                retryable=False,
            ) from exc
        finally:
            for future in pending_tasks:
                try:
                    await asyncio.wrap_future(future)
                except Exception:
                    # Streaming observer errors are logged without masking the
                    # authoritative turn outcome.
                    logger.warning(
                        "dsh stream observer callback failed for session=%s",
                        request.session_id,
                        exc_info=True,
                    )

        raw_events = tuple(
            dict(event) for event in (result.events or []) if isinstance(event, dict)
        )
        duration_ms = max(0, int((time.monotonic() - started_at) * 1000))
        (
            input_tokens,
            output_tokens,
            cache_read_tokens,
            total_tokens,
            steps_count,
            trace,
        ) = _extract_turn_metrics(raw_events)
        return DshTurnResult(
            session_id=result.session_id,
            final_response=result.final_response or "",
            finish_reason=result.finish_reason,
            events=raw_events,
            tool_calls_observed=tool_call_count,
            duration_ms=duration_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            total_tokens=total_tokens,
            steps_count=steps_count,
            trace=trace,
        )
