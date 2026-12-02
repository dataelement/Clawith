"""Concrete DeepSeek Harness (dsh) driver for Runtime Command Worker inputs."""

from __future__ import annotations

import uuid
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import Settings, get_settings
from app.services.agent_runtime.answer_stream import AnswerStreamWriter
from app.services.agent_runtime.command_worker import (
    CheckpointObservation,
    CommandExecutionRejected,
    RetryableCommandError,
    RuntimeCommandRecord,
    RuntimeRunRecord,
    RuntimeSessionFactory,
)
from app.services.agent_runtime.state import RunInputSnapshots, RuntimeLifecycle
from app.services.dsh_runtime.adapter import (
    DshEngineAdapter,
    DshEngineError,
    DshStreamDelta,
    DshTurnRequest,
)
from app.services.dsh_runtime.checkpoint_store import DshCheckpointStore
from app.services.dsh_runtime.context_bridge import resolve_dsh_execution_context
from app.services.dsh_runtime.pool import DshProcessPool

_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


class SnapshotFactoryProtocol(Protocol):
    """Protocol shared with RuntimeInputSnapshotFactory."""

    async def capture(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
    ) -> RunInputSnapshots: ...


def _require_scope(run: RuntimeRunRecord, command: RuntimeCommandRecord) -> None:
    if command.tenant_id != run.tenant_id or command.run_id != run.run_id:
        raise CommandExecutionRejected(
            "command_scope_mismatch",
            "Runtime command does not belong to the locked Run",
        )
    if not run.thread_id.strip():
        raise RetryableCommandError(
            "runtime_identity_mismatch",
            "Runtime thread_id must not be blank",
        )


def _extract_resume_prompt(command: RuntimeCommandRecord) -> str:
    payload = command.payload.get("payload")
    if isinstance(payload, dict):
        for key in ("user_message", "message", "content", "text", "reply"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return "Continue."


class DshRuntimeDriver:
    """Implements RuntimeCheckpointReader and RuntimeCommandExecutor via dsh."""

    def __init__(
        self,
        *,
        session_factory: RuntimeSessionFactory,
        snapshot_factory: SnapshotFactoryProtocol,
        process_pool: DshProcessPool,
        checkpoint_store: DshCheckpointStore,
        adapter: DshEngineAdapter | None = None,
        settings: Settings | None = None,
        answer_stream_enabled: bool = True,
    ) -> None:
        self._session_factory = session_factory
        self._snapshot_factory = snapshot_factory
        self._pool = process_pool
        self._store = checkpoint_store
        self._adapter = adapter or DshEngineAdapter()
        self._settings = settings or get_settings()
        self._answer_stream_enabled = answer_stream_enabled

    async def read_for_command(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
    ) -> CheckpointObservation | None:
        del connection
        return await self._store.read_for_command(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
            command_id=command.id,
        )

    async def read_latest(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
    ) -> CheckpointObservation | None:
        del connection
        return await self._store.read_latest(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
        )

    async def read_checkpoint(
        self,
        *,
        run: RuntimeRunRecord,
        checkpoint_id: str,
    ) -> CheckpointObservation | None:
        return await self._store.read_by_checkpoint_id(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
            checkpoint_id=checkpoint_id,
        )

    async def read_by_checkpoint_id(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        checkpoint_id: str,
    ) -> CheckpointObservation | None:
        del connection
        return await self._store.read_by_checkpoint_id(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
            checkpoint_id=checkpoint_id,
        )

    async def execute(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
        checkpoint: CheckpointObservation | None,
    ) -> None:
        _require_scope(run, command)
        if command.command_type == "cancel":
            await self._execute_cancel(connection, run, command, checkpoint)
            return
        if command.command_type == "start":
            await self._execute_start(connection, run, command, checkpoint)
            return
        if command.command_type == "resume":
            await self._execute_resume(connection, run, command, checkpoint)
            return
        raise CommandExecutionRejected(
            "unsupported_command",
            f"Unsupported command_type {command.command_type!r}",
        )

    async def _execute_cancel(
        self,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
        checkpoint: CheckpointObservation | None,
    ) -> None:
        if checkpoint is not None:
            status = checkpoint.state["lifecycle"]["status"]
            if status in _TERMINAL_STATUSES:
                return
            snapshots = checkpoint.state["snapshots"]
            dsh_session_id = str(
                checkpoint.metadata.get("dsh_session_id") or f"clawith-{run.thread_id}"
            )
            step_count = int(checkpoint.state["lifecycle"].get("model_step_count", 0))
        else:
            snapshots = RunInputSnapshots(
                session_context={},
                session_context_version=0,
                recent_session_messages=(),
                related_run_summaries=(),
                initial_input={},
            )
            dsh_session_id = f"clawith-{run.thread_id}"
            step_count = 0

        reason = command.payload.get("reason")
        lifecycle: RuntimeLifecycle = {
            "status": "cancelled",
            "next_route": "terminal",
            "reason": str(reason) if isinstance(reason, str) and reason.strip() else "cancelled",
            "model_step_count": step_count,
        }
        await self._store.save(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
            command_id=command.id,
            thread_id=run.thread_id,
            dsh_session_id=dsh_session_id,
            lifecycle=lifecycle,
            snapshots=snapshots,
        )

    async def _execute_start(
        self,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
        checkpoint: CheckpointObservation | None,
    ) -> None:
        if checkpoint is not None and checkpoint.state["lifecycle"]["status"] in _TERMINAL_STATUSES:
            return
        snapshots = (
            checkpoint.state["snapshots"]
            if checkpoint is not None
            else await self._snapshot_factory.capture(
                connection=connection,
                run=run,
                command=command,
            )
        )
        await self._run_dsh_turn(
            connection=connection,
            run=run,
            command=command,
            snapshots=snapshots,
            resume_existing=False,
            override_prompt=None,
            prior_step_count=0,
        )

    async def _execute_resume(
        self,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
        checkpoint: CheckpointObservation | None,
    ) -> None:
        if checkpoint is None:
            raise CommandExecutionRejected(
                "thread_not_started",
                "resume requires an existing dsh checkpoint",
            )
        status = checkpoint.state["lifecycle"]["status"]
        if status in _TERMINAL_STATUSES:
            raise CommandExecutionRejected(
                "already_terminal",
                "Cannot resume a terminal dsh Run",
            )
        snapshots = checkpoint.state["snapshots"]
        prior_step_count = int(checkpoint.state["lifecycle"].get("model_step_count", 0))
        await self._run_dsh_turn(
            connection=connection,
            run=run,
            command=command,
            snapshots=snapshots,
            resume_existing=True,
            override_prompt=_extract_resume_prompt(command),
            prior_step_count=prior_step_count,
        )

    async def _run_dsh_turn(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
        snapshots: RunInputSnapshots,
        resume_existing: bool,
        override_prompt: str | None,
        prior_step_count: int,
    ) -> None:
        if run.agent_id is None:
            raise CommandExecutionRejected(
                "dsh_agent_required",
                "dsh runtime requires a concrete agent_id",
            )
        agent_uuid = uuid.UUID(run.agent_id)
        model_uuid = uuid.UUID(run.model_id)

        try:
            async with self._session_factory() as db:
                resolved = await resolve_dsh_execution_context(
                    db,
                    settings=self._settings,
                    tenant_id=run.tenant_id,
                    agent_id=agent_uuid,
                    model_id=model_uuid,
                    thread_id=run.thread_id,
                    goal=run.goal,
                    snapshots=snapshots,
                    include_agent_identity=not resume_existing,
                )
        except DshEngineError as exc:
            await self._save_failure(
                connection=connection,
                run=run,
                command=command,
                snapshots=snapshots,
                dsh_session_id=f"clawith-{run.thread_id}",
                error_code=exc.code,
                error_message=str(exc),
                step_count=prior_step_count,
            )
            return

        stream_writer: AnswerStreamWriter | None = None
        if self._answer_stream_enabled and run.run_kind == "foreground":
            stream_writer = AnswerStreamWriter(
                session_factory=self._session_factory,
                tenant_id=run.tenant_id,
                run_id=run.run_id,
                agent_id=agent_uuid,
                attempt_id=command.id,
            )

        async def _on_delta(delta: DshStreamDelta) -> None:
            if stream_writer is not None and delta.kind == "text" and delta.content:
                await stream_writer.write(delta.content)

        turn_request = DshTurnRequest(
            session_id=resolved.dsh_session_id,
            prompt=override_prompt if override_prompt is not None else resolved.prompt,
            resume_existing=resume_existing,
        )

        try:
            async with self._pool.acquire(
                resolved.process_key,
                resolved.harness_spec,
            ) as harness:
                turn_result = await self._adapter.run_turn(
                    harness,
                    turn_request,
                    on_delta=_on_delta if stream_writer is not None else None,
                )
        except DshEngineError as exc:
            if exc.retryable:
                raise RetryableCommandError(exc.code, str(exc)) from exc
            await self._save_failure(
                connection=connection,
                run=run,
                command=command,
                snapshots=snapshots,
                dsh_session_id=resolved.dsh_session_id,
                error_code=exc.code,
                error_message=str(exc),
                step_count=prior_step_count + 1,
            )
            return
        finally:
            if stream_writer is not None:
                await stream_writer.close()

        final_answer = turn_result.final_response
        if turn_result.finish_reason == "error":
            await self._save_failure(
                connection=connection,
                run=run,
                command=command,
                snapshots=snapshots,
                dsh_session_id=turn_result.session_id,
                error_code="dsh_turn_error",
                error_message=final_answer or "DeepSeek Harness returned finish_reason=error",
                step_count=prior_step_count + 1,
            )
            return

        lifecycle: RuntimeLifecycle = {
            "status": "completed",
            "next_route": "terminal",
            "reason": turn_result.finish_reason or "completed",
            "model_step_count": prior_step_count + 1,
            "final_answer": final_answer,
            "result_summary": {"text": final_answer[:2000]} if final_answer else None,
        }
        await self._store.save(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
            command_id=command.id,
            thread_id=run.thread_id,
            dsh_session_id=turn_result.session_id,
            lifecycle=lifecycle,
            snapshots=snapshots,
            metadata={
                "finish_reason": turn_result.finish_reason,
                "tool_calls_observed": turn_result.tool_calls_observed,
                "duration_ms": turn_result.duration_ms,
                "input_tokens": turn_result.input_tokens,
                "output_tokens": turn_result.output_tokens,
                "cache_read_tokens": turn_result.cache_read_tokens,
                "total_tokens": turn_result.total_tokens,
                "steps_count": turn_result.steps_count,
                "trace": list(turn_result.trace),
                "runtime_engine": "dsh",
            },
        )

    async def _save_failure(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
        snapshots: RunInputSnapshots,
        dsh_session_id: str,
        error_code: str,
        error_message: str,
        step_count: int,
    ) -> None:
        lifecycle: RuntimeLifecycle = {
            "status": "failed",
            "next_route": "terminal",
            "reason": error_code,
            "model_step_count": step_count,
            "error": {
                "code": error_code,
                "message": error_message[:2000],
            },
        }
        await self._store.save(
            tenant_id=run.tenant_id,
            run_id=run.run_id,
            command_id=command.id,
            thread_id=run.thread_id,
            dsh_session_id=dsh_session_id,
            lifecycle=lifecycle,
            snapshots=snapshots,
            metadata={"runtime_engine": "dsh"},
        )
