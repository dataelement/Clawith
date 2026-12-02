"""Store user-reviewed recruitment procedures.

Background: guided recruitment freezes business rules before creating a resume.
Scope: nullable JSONB on recruitments; existing recruitment records are preserved.
Idempotent: add or remove the column only when necessary.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "f068_recruitment_sop"
down_revision = "f067_merge_recruitment_studio"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    return any(column["name"] == "sop" for column in sa.inspect(op.get_bind()).get_columns("recruitments"))


def upgrade() -> None:
    if not _has_column():
        op.add_column("recruitments", sa.Column("sop", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    if _has_column():
        op.drop_column("recruitments", "sop")
