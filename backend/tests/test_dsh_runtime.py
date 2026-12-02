"""Unit tests for the switchable DeepSeek Harness (dsh) runtime engine."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from deepseek_harness import Notification, RunResult, SdkProtocolError

from app.config import Settings
from app.models.dsh_runtime_checkpoint import DshRuntimeCheckpoint
from app.services.agent_runtime.command_worker import (
    CommandExecutionRejected,
    RuntimeCommandRecord,
    RuntimeRunRecord,
    classify_checkpoint,
)
from app.services.agent_runtime.config import (
    RuntimeConfigurationError,
    RuntimeRolloutPolicy,
)
from app.services.agent_runtime.driver_router import RoutingRuntimeDriver
from app.services.dsh_runtime.adapter import (
    DshEngineAdapter,
    DshEngineError,
    DshHarnessConfigSpec,
    DshStreamDelta,
    DshTurnRequest,
)
from app.services.dsh_runtime.checkpoint_store import row_to_observation
from app.services.dsh_runtime.context_bridge import resolve_dsh_provider
from app.services.dsh_runtime.pool import DshProcessKey, DshProcessPool


class _FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _FakeSession:
    def __init__(
        self,
        session_id: str,
        *,
        final_response: str = "hello from dsh",
        finish_reason: str | None = "stop",
        notifications: list[Notification] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.id = session_id
        self._final_response = final_response
        self._finish_reason = finish_reason
        self._notifications = notifications or []
        self._error = error
        self.received_prompts: list[str | list[dict[str, Any]]] = []

    def run(self, input: str | list[dict[str, Any]], *, on_notification=None) -> RunResult:
        self.received_prompts.append(input)
        for note in self._notifications:
            if on_notification is not None:
                on_notification(note)
        if self._error is not None:
            raise self._error
        return RunResult(
            session_id=self.id,
            final_response=self._final_response,
            finish_reason=self._finish_reason,
            events=[{"type": "turn/end"}],
            notifications=self._notifications,
        )


class _FakeHarness:
    def __init__(self, session_factory=None) -> None:
        self.started = False
        self.closed = False
        self.started_sessions: list[str | None] = []
        self.resumed_sessions: list[tuple[str, dict[str, Any] | None]] = []
        self._session_factory = session_factory or (lambda sid: _FakeSession(sid or "s-1"))

    def start(self) -> None:
        self.started = True

    def close(self) -> None:
        self.closed = True

    def start_session(self, session_id: str | None = None) -> _FakeSession:
        self.started_sessions.append(session_id)
        return self._session_factory(session_id or "s-1")

    def resume_session(
        self,
        session_id: str,
        options: dict[str, Any] | None = None,
    ) -> _FakeSession:
        self.resumed_sessions.append((session_id, options))
        return self._session_factory(session_id)


def _sample_key(suffix: str = "1") -> DshProcessKey:
    return DshProcessKey(
        tenant_id="t-1",
        agent_id=f"a-{suffix}",
        model_id="m-1",
        cwd=f"/tmp/ws-{suffix}",
        dsh_home=f"/tmp/home-{suffix}",
        provider="deepseek-official",
        base_url="https://api.deepseek.com",
    )


def _sample_spec(suffix: str = "1") -> DshHarnessConfigSpec:
    return DshHarnessConfigSpec(
        dsh_home=f"/tmp/home-{suffix}",
        cwd=f"/tmp/ws-{suffix}",
        provider="deepseek-official",
        model="deepseek-chat",
        base_url="https://api.deepseek.com",
        api_key="sk-test",
    )


# ---------------------------------------------------------------------------
# 1. Rollout policy tests (positive + negative)
# ---------------------------------------------------------------------------


def test_rollout_policy_switches_engine_by_global_agent_and_source() -> None:
    agent_a = uuid.uuid4()
    agent_b = uuid.uuid4()

    # Global engine = dsh
    policy_global = RuntimeRolloutPolicy.from_settings(
        Settings(AGENT_RUNTIME_V2_ENABLED=True, AGENT_RUNTIME_ENGINE="dsh")
    )
    decision = policy_global.decide(agent_id=agent_a, source_type="chat")
    assert decision.use_v2 is True
    assert decision.runtime_type == "dsh"

    # Orchestration stays on langgraph even when default engine is dsh
    orch = policy_global.decide(
        agent_id=None, source_type="chat", run_kind="orchestration"
    )
    assert orch.use_v2 is True
    assert orch.runtime_type == "langgraph"

    # Agent allowlist and source allowlist override default langgraph engine
    policy_canary = RuntimeRolloutPolicy.from_settings(
        Settings(
            AGENT_RUNTIME_V2_ENABLED=True,
            AGENT_RUNTIME_ENGINE="langgraph",
            AGENT_RUNTIME_DSH_AGENT_IDS=str(agent_a),
            AGENT_RUNTIME_DSH_SOURCE_TYPES="heartbeat",
        )
    )
    assert policy_canary.decide(agent_id=agent_a, source_type="chat").runtime_type == "dsh"
    assert policy_canary.decide(agent_id=agent_b, source_type="chat").runtime_type == "langgraph"
    assert policy_canary.decide(agent_id=agent_b, source_type="heartbeat").runtime_type == "dsh"

    # Existing runs preserve their recorded runtime_type even when flags change
    preserved = policy_canary.decide(
        agent_id=agent_b, source_type="chat", existing_runtime_type="dsh"
    )
    assert preserved.use_v2 is True
    assert preserved.reason == "existing_dsh_run"
    assert preserved.runtime_type == "dsh"


def test_rollout_policy_rejects_invalid_engine() -> None:
    with pytest.raises(RuntimeConfigurationError, match="AGENT_RUNTIME_ENGINE"):
        RuntimeRolloutPolicy.from_settings(
            Settings(AGENT_RUNTIME_ENGINE="unknown-engine")
        )


def test_resolve_dsh_provider_maps_known_and_rejects_unknown() -> None:
    assert resolve_dsh_provider("deepseek") == "deepseek-official"
    assert resolve_dsh_provider("openai") == "deepseek-official"
    assert resolve_dsh_provider("minimax") == "deepseek-official"
    assert resolve_dsh_provider("custom") == "deepseek-official"
    assert resolve_dsh_provider("anthropic") == "deepseek-official"
    with pytest.raises(DshEngineError) as exc_info:
        resolve_dsh_provider("mystery-provider")
    assert exc_info.value.code == "dsh_unsupported_provider"
    assert exc_info.value.retryable is False


# ---------------------------------------------------------------------------
# 2. DshProcessPool lifecycle, TTL reaping, capacity, and shutdown
# ---------------------------------------------------------------------------


async def test_process_pool_reuses_reaps_evicts_and_closes_all() -> None:
    clock = _FakeClock(100.0)
    created: list[_FakeHarness] = []

    def _factory(_spec: DshHarnessConfigSpec) -> _FakeHarness:
        h = _FakeHarness()
        created.append(h)
        return h

    pool = DshProcessPool(
        max_processes=2,
        idle_ttl_seconds=60.0,
        harness_factory=_factory,
        clock=clock,
    )

    # Warm reuse for same key
    async with pool.acquire(_sample_key("1"), _sample_spec("1")) as h1:
        assert pool.active_count == 1
    async with pool.acquire(_sample_key("1"), _sample_spec("1")) as h1_again:
        assert h1_again is h1
        assert len(created) == 1

    # Second key fits within max_processes=2
    clock.now = 110.0
    async with pool.acquire(_sample_key("2"), _sample_spec("2")) as h2:
        assert pool.active_count == 2
        assert h2 is not h1

    # Third key evicts LRU idle entry (key "1") and closes it
    clock.now = 120.0
    async with pool.acquire(_sample_key("3"), _sample_spec("3")):
        assert pool.active_count == 2
        assert h1.closed is True
        assert h2.closed is False

    # Idle TTL reaping closes expired idle processes
    clock.now = 200.0
    reaped = await pool.reap_idle()
    assert reaped == 2
    assert pool.active_count == 0
    assert all(h.closed for h in created)

    # close_all marks pool permanently closed and rejects new acquisitions
    await pool.close_all()
    assert pool.is_closed is True
    with pytest.raises(DshEngineError) as exc_info:
        async with pool.acquire(_sample_key("4"), _sample_spec("4")):
            pass
    assert exc_info.value.code == "dsh_pool_closed"


# ---------------------------------------------------------------------------
# 3. DshEngineAdapter streaming & error normalization
# ---------------------------------------------------------------------------


async def test_engine_adapter_streams_deltas_and_supports_resume() -> None:
    notifications = [
        Notification(
            method="session.event",
            payload={
                "sessionId": "clawith-t1",
                "event": {"type": "agent/assistant-stream", "data": {"delta": "Hi "}},
            },
        ),
        Notification(
            method="session.event",
            payload={
                "sessionId": "clawith-t1",
                "event": {"type": "tool/call", "data": {"name": "read_file"}},
            },
        ),
        Notification(
            method="session.event",
            payload={
                "sessionId": "clawith-t1",
                "event": {"type": "agent/assistant-stream", "data": {"delta": "there!"}},
            },
        ),
    ]
    harness = _FakeHarness(
        session_factory=lambda sid: _FakeSession(
            sid,
            final_response="Hi there!",
            finish_reason="stop",
            notifications=notifications,
        )
    )
    adapter = DshEngineAdapter()
    observed: list[DshStreamDelta] = []

    async def _on_delta(delta: DshStreamDelta) -> None:
        observed.append(delta)

    res = await adapter.run_turn(
        harness,
        DshTurnRequest(session_id="clawith-t1", prompt="Say hi", resume_existing=False),
        on_delta=_on_delta,
    )
    assert res.final_response == "Hi there!"
    assert res.tool_calls_observed == 1
    assert [d.content for d in observed if d.kind == "text"] == ["Hi ", "there!"]
    assert harness.started_sessions == ["clawith-t1"]

    # Resume path
    res2 = await adapter.run_turn(
        harness,
        DshTurnRequest(
            session_id="clawith-t1",
            prompt="Follow up",
            resume_existing=True,
            permission_mode="workspace-write",
        ),
    )
    assert res2.session_id == "clawith-t1"
    assert harness.resumed_sessions == [("clawith-t1", {"permission_mode": "workspace-write"})]


async def test_engine_adapter_auto_resumes_when_persisted_session_already_exists() -> None:
    adapter = DshEngineAdapter()
    attempts = 0

    def _session_factory(sid: str) -> _FakeSession:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return _FakeSession(
                sid, error=RuntimeError(f'session "{sid}" already exists')
            )
        return _FakeSession(sid, final_response="100", finish_reason="completed")

    harness = _FakeHarness(session_factory=_session_factory)
    res = await adapter.run_turn(
        harness,
        DshTurnRequest(session_id="clawith-existing", prompt="Add 16", resume_existing=False),
    )
    assert res.final_response == "100"
    assert harness.started_sessions == ["clawith-existing"]
    assert harness.resumed_sessions == [("clawith-existing", None)]


async def test_engine_adapter_normalizes_protocol_and_timeout_errors() -> None:
    adapter = DshEngineAdapter()

    h_proto = _FakeHarness(
        session_factory=lambda sid: _FakeSession(sid, error=SdkProtocolError("bad json"))
    )
    with pytest.raises(DshEngineError) as exc_proto:
        await adapter.run_turn(h_proto, DshTurnRequest(session_id="s1", prompt="x"))
    assert exc_proto.value.code == "dsh_protocol_error"
    assert exc_proto.value.retryable is True

    h_timeout = _FakeHarness(
        session_factory=lambda sid: _FakeSession(sid, error=TimeoutError("timed out"))
    )
    with pytest.raises(DshEngineError) as exc_to:
        await adapter.run_turn(h_timeout, DshTurnRequest(session_id="s1", prompt="x"))
    assert exc_to.value.code == "dsh_timeout"
    assert exc_to.value.retryable is True


# ---------------------------------------------------------------------------
# 4. Checkpoint observation classification & RoutingRuntimeDriver
# ---------------------------------------------------------------------------


def test_dsh_checkpoint_row_classifies_cleanly() -> None:
    now = datetime.now(UTC)
    run_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    cmd_id = uuid.uuid4()

    row_done = DshRuntimeCheckpoint(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        run_id=run_id,
        command_id=cmd_id,
        thread_id="t-1",
        checkpoint_id="dsh:cp-1",
        dsh_session_id="clawith-t-1",
        status="completed",
        lifecycle_json={"status": "completed", "next_route": "terminal", "final_answer": "ok"},
        snapshots_json={"session_context": {}, "session_context_version": 0, "initial_input": {}},
        metadata_json={},
        created_at=now,
    )
    obs = row_to_observation(row_done)
    assert classify_checkpoint(obs) == "terminal"
    assert obs.metadata["clawith_run_id"] == str(run_id)
    assert obs.metadata["clawith_command_id"] == str(cmd_id)


async def test_routing_driver_dispatches_by_runtime_type() -> None:
    calls: list[str] = []

    class _StubDriver:
        def __init__(self, name: str) -> None:
            self._name = name

        async def read_for_command(self, **kwargs):
            calls.append(f"{self._name}:read_for_command")

        async def read_latest(self, **kwargs):
            calls.append(f"{self._name}:read_latest")

        async def read_checkpoint(self, **kwargs):
            calls.append(f"{self._name}:read_checkpoint")

        async def execute(self, **kwargs):
            calls.append(f"{self._name}:execute")

    lg = _StubDriver("langgraph")
    dsh = _StubDriver("dsh")
    router = RoutingRuntimeDriver(
        langgraph_reader=lg,
        langgraph_executor=lg,
        dsh_reader=dsh,
        dsh_executor=dsh,
    )

    def _run(rt: str) -> RuntimeRunRecord:
        return RuntimeRunRecord(
            tenant_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            thread_id="th-1",
            runtime_type=rt,
            goal="test",
            run_kind="foreground",
            source_type="chat",
            model_id=str(uuid.uuid4()),
            graph_name="g",
            graph_version="v1",
        )

    cmd = RuntimeCommandRecord(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        command_type="start",
        payload={},
        actor_user_id=None,
        actor_agent_id=None,
    )
    fake_conn = SimpleNamespace()

    await router.execute(connection=fake_conn, run=_run("langgraph"), command=cmd, checkpoint=None)  # type: ignore[arg-type]
    await router.execute(connection=fake_conn, run=_run("dsh"), command=cmd, checkpoint=None)  # type: ignore[arg-type]
    assert calls == ["langgraph:execute", "dsh:execute"]

    with pytest.raises(CommandExecutionRejected) as exc_info:
        await router.execute(connection=fake_conn, run=_run("legacy"), command=cmd, checkpoint=None)  # type: ignore[arg-type]
    assert exc_info.value.code == "legacy_runtime"


async def test_standalone_dsh_runtime_server_health_and_turn(tmp_path) -> None:
    from httpx import ASGITransport, AsyncClient

    from app.dsh_runtime_server import create_dsh_runtime_app

    fake_pool = DshProcessPool(
        max_processes=2,
        idle_ttl_seconds=60.0,
        harness_factory=lambda _spec: _FakeHarness(
            session_factory=lambda sid: _FakeSession(
                sid, final_response="headless ok", finish_reason="completed"
            )
        ),
    )
    app = create_dsh_runtime_app(pool=fake_pool, home_root=tmp_path)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["runtime_engine"] == "dsh"

        resp = await client.post(
            "/v1/turns",
            json={
                "tenant_id": "1",
                "employee_id": "emp-1",
                "session_id": "sess-1",
                "prompt": "hi",
                "soul_markdown": "You are a helpful employee.",
                "model_settings": {
                    "provider": "openai",
                    "model": "MiniMax-M3.1-Flash",
                    "base_url": "https://api.minimaxi.com/v1",
                    "api_key": "sk-test",
                },
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["final_response"] == "headless ok"
        assert data["runtime_engine"] == "dsh"
        assert data["session_id"] == "bisheng-sess-1"
    await fake_pool.close_all()
