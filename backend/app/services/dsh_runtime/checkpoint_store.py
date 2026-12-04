"""Product-compatible checkpoint persistence for DeepSeek Harness (dsh) Runs."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import desc, select

from app.models.dsh_runtime_checkpoint import DshRuntimeCheckpoint
from app.services.agent_runtime.command_worker import (
    CheckpointObservation,
    RuntimeSessionFactory,
)
from app.services.agent_runtime.state import (
    JsonObject,
    RunInputSnapshots,
    RuntimeGraphState,
    RuntimeLifecycle,
)

_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
_WAITING_STATUSES = frozenset({"waiting_user", "waiting_external", "waiting_agent"})


@dataclass(frozen=True, slots=True)
class _DshTaskStub:
    name: str
    error: str | None = None


@dataclass(frozen=True, slots=True)
class _DshInterruptStub:
    value: object


def serialize_snapshots(snapshots: RunInputSnapshots) -> dict[str, Any]:
    """Serialize RunInputSnapshots into a JSON-safe dictionary."""
    return {
        "session_context": dict(snapshots.session_context),
        "session_context_version": snapshots.session_context_version,
        "recent_session_messages": [dict(item) for item in snapshots.recent_session_messages],
        "related_run_summaries": [dict(item) for item in snapshots.related_run_summaries],
        "initial_input": dict(snapshots.initial_input),
        "pending_session_messages": [dict(item) for item in snapshots.pending_session_messages],
    }


def deserialize_snapshots(raw: dict[str, Any]) -> RunInputSnapshots:
    """Reconstruct RunInputSnapshots from persisted JSON."""
    return RunInputSnapshots(
        session_context=cast(JsonObject, raw.get("session_context") or {}),
        session_context_version=int(raw.get("session_context_version") or 0),
        recent_session_messages=tuple(
            cast(JsonObject, item)
            for item in (raw.get("recent_session_messages") or ())
            if isinstance(item, dict)
        ),
        related_run_summaries=tuple(
            cast(JsonObject, item)
            for item in (raw.get("related_run_summaries") or ())
            if isinstance(item, dict)
        ),
        initial_input=cast(JsonObject, raw.get("initial_input") or {}),
        pending_session_messages=tuple(
            cast(JsonObject, item)
            for item in (raw.get("pending_session_messages") or ())
            if isinstance(item, dict)
        ),
    )


def row_to_observation(row: DshRuntimeCheckpoint) -> CheckpointObservation:
    """Convert a persisted DshRuntimeCheckpoint row into a CheckpointObservation."""
    lifecycle = cast(RuntimeLifecycle, dict(row.lifecycle_json or {}))
    status = str(lifecycle.get("status") or row.status)
    snapshots = deserialize_snapshots(dict(row.snapshots_json or {}))
    state = cast(
        RuntimeGraphState,
        {
            "snapshots": snapshots,
            "messages": [],
            "lifecycle": lifecycle,
        },
    )

    if status in _TERMINAL_STATUSES:
        next_nodes: tuple[str, ...] = ()
        tasks: tuple[object, ...] = ()
        interrupts: tuple[object, ...] = ()
    elif status in _WAITING_STATUSES:
        next_nodes = ("wait",)
        tasks = (_DshTaskStub(name="wait"),)
        interrupts = (_DshInterruptStub(value=lifecycle.get("waiting_request")),)
    else:
        next_nodes = ("model",)
        tasks = (_DshTaskStub(name="model"),)
        interrupts = ()

    metadata: dict[str, object] = dict(row.metadata_json or {})
    metadata.setdefault("run_id", str(row.run_id))
    metadata.setdefault("clawith_run_id", str(row.run_id))
    metadata.setdefault("tenant_id", str(row.tenant_id))
    metadata.setdefault("dsh_session_id", row.dsh_session_id)
    if row.command_id is not None:
        metadata.setdefault("command_id", str(row.command_id))
        metadata.setdefault("clawith_command_id", str(row.command_id))

    return CheckpointObservation(
        checkpoint_id=row.checkpoint_id,
        state=state,
        next_nodes=next_nodes,
        tasks=tasks,
        interrupts=interrupts,
        metadata=metadata,
        created_at=row.created_at,
    )


class DshCheckpointStore:
    """Append-only persistence for dsh runtime checkpoints.

    Uses its own short-lived database sessions (independent of the advisory-lock
    connection) so committed checkpoints survive after ``run_with_thread_lock``
    closes its lock connection.
    """

    def __init__(self, session_factory: RuntimeSessionFactory) -> None:
        self._session_factory = session_factory

    async def save(
        self,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        command_id: uuid.UUID | None,
        thread_id: str,
        dsh_session_id: str,
        lifecycle: RuntimeLifecycle,
        snapshots: RunInputSnapshots,
        metadata: dict[str, Any] | None = None,
        checkpoint_id: str | None = None,
    ) -> CheckpointObservation:
        """Persist one checkpoint row in its own committed transaction."""
        resolved_checkpoint_id = checkpoint_id or f"dsh:{uuid.uuid4()}"
        status = str(lifecycle["status"])
        merged_metadata: dict[str, Any] = dict(metadata or {})
        merged_metadata["run_id"] = str(run_id)
        merged_metadata["clawith_run_id"] = str(run_id)
        merged_metadata["tenant_id"] = str(tenant_id)
        merged_metadata["dsh_session_id"] = dsh_session_id
        if command_id is not None:
            merged_metadata["command_id"] = str(command_id)
            merged_metadata["clawith_command_id"] = str(command_id)

        row = DshRuntimeCheckpoint(
            tenant_id=tenant_id,
            run_id=run_id,
            command_id=command_id,
            thread_id=thread_id,
            checkpoint_id=resolved_checkpoint_id,
            dsh_session_id=dsh_session_id,
            status=status,
            lifecycle_json=dict(lifecycle),
            snapshots_json=serialize_snapshots(snapshots),
            metadata_json=merged_metadata,
        )
        async with self._session_factory() as db:
            db.add(row)
            await db.commit()
            await db.refresh(row)
        return row_to_observation(row)

    async def read_for_command(
        self,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        command_id: uuid.UUID,
    ) -> CheckpointObservation | None:
        """Read the latest checkpoint created by one specific command."""
        async with self._session_factory() as db:
            result = await db.execute(
                select(DshRuntimeCheckpoint)
                .where(
                    DshRuntimeCheckpoint.tenant_id == tenant_id,
                    DshRuntimeCheckpoint.run_id == run_id,
                    DshRuntimeCheckpoint.command_id == command_id,
                )
                .order_by(
                    desc(DshRuntimeCheckpoint.created_at),
                    desc(DshRuntimeCheckpoint.id),
                )
                .limit(1)
            )
            row = result.scalar_one_or_none()
        return row_to_observation(row) if row is not None else None

    async def read_latest(
        self,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
    ) -> CheckpointObservation | None:
        """Read the latest checkpoint for a Run."""
        async with self._session_factory() as db:
            result = await db.execute(
                select(DshRuntimeCheckpoint)
                .where(
                    DshRuntimeCheckpoint.tenant_id == tenant_id,
                    DshRuntimeCheckpoint.run_id == run_id,
                )
                .order_by(
                    desc(DshRuntimeCheckpoint.created_at),
                    desc(DshRuntimeCheckpoint.id),
                )
                .limit(1)
            )
            row = result.scalar_one_or_none()
        return row_to_observation(row) if row is not None else None

    async def read_by_checkpoint_id(
        self,
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        checkpoint_id: str,
    ) -> CheckpointObservation | None:
        """Read one exact checkpoint by its stable checkpoint_id."""
        async with self._session_factory() as db:
            result = await db.execute(
                select(DshRuntimeCheckpoint).where(
                    DshRuntimeCheckpoint.tenant_id == tenant_id,
                    DshRuntimeCheckpoint.run_id == run_id,
                    DshRuntimeCheckpoint.checkpoint_id == checkpoint_id,
                )
            )
            row = result.scalar_one_or_none()
        return row_to_observation(row) if row is not None else None
