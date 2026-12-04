"""Durable checkpoint projection table for DeepSeek Harness (dsh) Runs."""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DshRuntimeCheckpoint(Base):
    """Append-only checkpoint snapshots for Runs executed by the dsh engine."""

    __tablename__ = "dsh_runtime_checkpoints"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_dsh_runtime_checkpoints"),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["agent_runs.tenant_id", "agent_runs.id"],
            name="fk_dsh_runtime_checkpoints_tenant_run_agent_runs",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "run_id",
            "checkpoint_id",
            name="uq_dsh_runtime_checkpoints_run_checkpoint",
        ),
        Index("ix_dsh_runtime_checkpoints_run_created", "run_id", "created_at"),
        Index("ix_dsh_runtime_checkpoints_run_command", "run_id", "command_id"),
        Index(
            "ix_dsh_runtime_checkpoints_tenant_thread_created",
            "tenant_id",
            "thread_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tenants.id",
            name="fk_dsh_runtime_checkpoints_tenant_id_tenants",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    command_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    thread_id: Mapped[str] = mapped_column(String(255), nullable=False)
    checkpoint_id: Mapped[str] = mapped_column(String(255), nullable=False)
    dsh_session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    lifecycle_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    snapshots_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    metadata_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
