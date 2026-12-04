"""Route RuntimeCheckpointReader and RuntimeCommandExecutor by run.runtime_type."""

from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.agent_runtime.command_worker import (
    CheckpointObservation,
    CommandExecutionRejected,
    RuntimeCheckpointReader,
    RuntimeCommandExecutor,
    RuntimeCommandRecord,
    RuntimeRunRecord,
)


class ExactCheckpointReader(RuntimeCheckpointReader, Protocol):
    """Checkpoint reader that also supports exact checkpoint_id lookup."""

    async def read_checkpoint(
        self,
        *,
        run: RuntimeRunRecord,
        checkpoint_id: str,
    ) -> CheckpointObservation | None: ...


class RoutingRuntimeDriver:
    """Dispatch checkpoint reads and command execution to the owning engine."""

    def __init__(
        self,
        *,
        langgraph_reader: ExactCheckpointReader,
        langgraph_executor: RuntimeCommandExecutor,
        dsh_reader: ExactCheckpointReader,
        dsh_executor: RuntimeCommandExecutor,
    ) -> None:
        self._langgraph_reader = langgraph_reader
        self._langgraph_executor = langgraph_executor
        self._dsh_reader = dsh_reader
        self._dsh_executor = dsh_executor

    def _reader_for(self, run: RuntimeRunRecord) -> ExactCheckpointReader:
        if run.runtime_type == "dsh":
            return self._dsh_reader
        if run.runtime_type == "langgraph":
            return self._langgraph_reader
        raise CommandExecutionRejected(
            "legacy_runtime",
            f"Unsupported durable runtime_type {run.runtime_type!r}",
        )

    def _executor_for(self, run: RuntimeRunRecord) -> RuntimeCommandExecutor:
        if run.runtime_type == "dsh":
            return self._dsh_executor
        if run.runtime_type == "langgraph":
            return self._langgraph_executor
        raise CommandExecutionRejected(
            "legacy_runtime",
            f"Unsupported durable runtime_type {run.runtime_type!r}",
        )

    async def read_for_command(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
        command: RuntimeCommandRecord,
    ) -> CheckpointObservation | None:
        return await self._reader_for(run).read_for_command(
            connection=connection,
            run=run,
            command=command,
        )

    async def read_latest(
        self,
        *,
        connection: AsyncConnection,
        run: RuntimeRunRecord,
    ) -> CheckpointObservation | None:
        return await self._reader_for(run).read_latest(
            connection=connection,
            run=run,
        )

    async def read_checkpoint(
        self,
        *,
        run: RuntimeRunRecord,
        checkpoint_id: str,
    ) -> CheckpointObservation | None:
        return await self._reader_for(run).read_checkpoint(
            run=run,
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
        await self._executor_for(run).execute(
            connection=connection,
            run=run,
            command=command,
            checkpoint=checkpoint,
        )
