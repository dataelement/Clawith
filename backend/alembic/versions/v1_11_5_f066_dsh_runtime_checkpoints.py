"""Add dsh runtime_type support and dsh_runtime_checkpoints table.

Background:
    Clawith introduces DeepSeek Harness (dsh) as a switchable durable Agent
    Runtime engine alongside LangGraph. Runs routed to dsh persist their
    product-compatible checkpoint projections in ``dsh_runtime_checkpoints``
    without depending on the LangGraph Postgres saver schema.

Scope:
    1. Relax ``agent_runs`` check constraints ``ck_agent_runs_runtime_type``
       and ``ck_agent_runs_langgraph_model`` to permit ``runtime_type = 'dsh'``
       while still requiring ``model_id IS NOT NULL`` for durable runtimes.
    2. Create ``dsh_runtime_checkpoints`` table and supporting indexes.

Idempotent:
    Table and index creation check existing database state via SQLAlchemy
    ``inspect()``. Constraint updates drop-if-exists before re-creating.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f066_dsh_runtime_checkpoints"
down_revision: str | None = "f065_feishu_group_target"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. Update agent_runs check constraints for runtime_type='dsh'.
    existing_checks = {
        constraint["name"]
        for constraint in inspector.get_check_constraints("agent_runs")
        if constraint.get("name")
    }
    if "ck_agent_runs_runtime_type" in existing_checks:
        op.drop_constraint("ck_agent_runs_runtime_type", "agent_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_runs_runtime_type",
        "agent_runs",
        "runtime_type IN ('legacy', 'langgraph', 'dsh')",
    )

    if "ck_agent_runs_langgraph_model" in existing_checks:
        op.drop_constraint("ck_agent_runs_langgraph_model", "agent_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_runs_langgraph_model",
        "agent_runs",
        "runtime_type NOT IN ('langgraph', 'dsh') OR model_id IS NOT NULL",
    )

    # 2. Create dsh_runtime_checkpoints table if missing.
    if not inspector.has_table("dsh_runtime_checkpoints"):
        op.create_table(
            "dsh_runtime_checkpoints",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("command_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("thread_id", sa.String(length=255), nullable=False),
            sa.Column("checkpoint_id", sa.String(length=255), nullable=False),
            sa.Column("dsh_session_id", sa.String(length=255), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column(
                "lifecycle_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
            sa.Column(
                "snapshots_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
            sa.Column(
                "metadata_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.PrimaryKeyConstraint("id", name="pk_dsh_runtime_checkpoints"),
            sa.ForeignKeyConstraint(
                ["tenant_id"],
                ["tenants.id"],
                name="fk_dsh_runtime_checkpoints_tenant_id_tenants",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "run_id"],
                ["agent_runs.tenant_id", "agent_runs.id"],
                name="fk_dsh_runtime_checkpoints_tenant_run_agent_runs",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint(
                "run_id",
                "checkpoint_id",
                name="uq_dsh_runtime_checkpoints_run_checkpoint",
            ),
        )
        op.create_index(
            "ix_dsh_runtime_checkpoints_run_created",
            "dsh_runtime_checkpoints",
            ["run_id", "created_at"],
            unique=False,
        )
        op.create_index(
            "ix_dsh_runtime_checkpoints_run_command",
            "dsh_runtime_checkpoints",
            ["run_id", "command_id"],
            unique=False,
        )
        op.create_index(
            "ix_dsh_runtime_checkpoints_tenant_thread_created",
            "dsh_runtime_checkpoints",
            ["tenant_id", "thread_id", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("dsh_runtime_checkpoints"):
        op.drop_table("dsh_runtime_checkpoints")

    existing_checks = {
        constraint["name"]
        for constraint in inspector.get_check_constraints("agent_runs")
        if constraint.get("name")
    }
    if "ck_agent_runs_langgraph_model" in existing_checks:
        op.drop_constraint("ck_agent_runs_langgraph_model", "agent_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_runs_langgraph_model",
        "agent_runs",
        "runtime_type <> 'langgraph' OR model_id IS NOT NULL",
    )

    if "ck_agent_runs_runtime_type" in existing_checks:
        op.drop_constraint("ck_agent_runs_runtime_type", "agent_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_runs_runtime_type",
        "agent_runs",
        "runtime_type IN ('legacy', 'langgraph')",
    )
