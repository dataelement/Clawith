"""Remove physical foreign keys from recruitment-owned snapshots.

Background: dossier and blueprint UUIDs are logical references; deleting a user,
tenant or Agent must not erase snapshots, clear their references or be blocked.
Scope: remove only foreign keys from the two product tables, including databases
already at f068. Preserve rows, columns, unique constraints and indexes.
Idempotent: inspect actual constraint names on upgrade and existing constraints on
downgrade. Rollback restores the original delete actions as NOT VALID foreign
keys: historical dangling references remain intact, while subsequent writes are
checked. Operators may validate constraints after resolving those references.
"""

import sqlalchemy as sa

from alembic import op

revision = "f069_recruitment_logical_refs"
down_revision = "f068_recruitment_sop"
branch_labels = None
depends_on = None


# The original f066 constraints, for a data-preserving rollback.
_REFERENCES = {
    "employee_blueprints": (
        ("tenant_id", "tenants", None),
        ("created_by", "users", None),
        ("published_agent_id", "agents", "RESTRICT"),
    ),
    "recruitments": (
        ("tenant_id", "tenants", "CASCADE"),
        ("owner_id", "users", "CASCADE"),
        ("candidate_id", "agents", "SET NULL"),
    ),
}


def upgrade() -> None:
    for table in _REFERENCES:
        for constraint in sa.inspect(op.get_bind()).get_foreign_keys(table):
            op.drop_constraint(constraint["name"], table, type_="foreignkey")


def downgrade() -> None:
    for table, references in _REFERENCES.items():
        existing = {tuple(fk["constrained_columns"]) for fk in sa.inspect(op.get_bind()).get_foreign_keys(table)}
        for column, target, ondelete in references:
            if (column,) not in existing:
                op.create_foreign_key(
                    f"{table}_{column}_fkey",
                    table,
                    target,
                    [column],
                    ["id"],
                    ondelete=ondelete,
                    postgresql_not_valid=True,
                )
