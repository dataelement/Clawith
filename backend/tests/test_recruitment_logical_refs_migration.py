"""Recruitment references survive parent deletion and deployed-schema upgrades.

Set TEST_POSTGRES_URL to a disposable PostgreSQL database to run DDL round trips.
Each integration case uses an isolated schema and rolls back its transaction.
"""

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from app.models.employee_blueprint import EmployeeBlueprint
from app.models.recruitment import Recruitment

BACKEND = Path(__file__).resolve().parents[1]
REVISION = "f069_recruitment_logical_refs"
MODELS = (EmployeeBlueprint.__table__, Recruitment.__table__)


def _load(filename):
    spec = importlib.util.spec_from_file_location(filename, BACKEND / "alembic/versions" / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_single_head_follows_deployed_f068():
    config = Config()
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == [REVISION]
    assert script.get_revision(REVISION).down_revision == "f068_recruitment_sop"


def test_models_keep_logical_uuid_references_and_snapshot_constraints():
    for table in MODELS:
        assert not table.foreign_keys
        assert table.c.tenant_id.nullable is False
        assert len(table.indexes) == 1
    assert EmployeeBlueprint.__table__.c.created_by.nullable is False
    assert Recruitment.__table__.c.owner_id.nullable is False
    assert EmployeeBlueprint.__table__.c.published_agent_id.unique is True
    assert Recruitment.__table__.c.candidate_id.nullable is True


@pytest.fixture
def postgres_connection():
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is required for PostgreSQL DDL verification")
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                schema = "recruitment_refs_" + uuid.uuid4().hex
                connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
                connection.execute(sa.text(f'SET LOCAL search_path TO "{schema}"'))
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def _alembic_config(tmp_path, connection):
    # Run real Alembic commands against this isolated connection, without loading
    # the application env.py or requiring unrelated production tables/services.
    (tmp_path / "versions").symlink_to(BACKEND / "alembic/versions", target_is_directory=True)
    (tmp_path / "env.py").write_text(
        "from alembic import context\n"
        "context.configure(connection=context.config.attributes['connection'])\n"
        "with context.begin_transaction():\n"
        "    context.run_migrations()\n"
    )
    config = Config()
    config.set_main_option("script_location", str(tmp_path))
    config.attributes["connection"] = connection
    return config


@pytest.mark.parametrize("deployed", [True, False], ids=["deployed-f068", "fresh-metadata"])
def test_upgrade_and_rollback_preserve_snapshots(postgres_connection, tmp_path, monkeypatch, deployed):
    connection = postgres_connection
    operations = Operations(MigrationContext.configure(connection))
    for table in ("tenants", "users", "agents"):
        connection.execute(sa.text(f"CREATE TABLE {table} (id UUID PRIMARY KEY)"))
    if deployed:
        for filename in (
            "v1_11_5_f066_employee_blueprints.py",
            "v1_11_5_f066_recruitment.py",
            "v1_11_5_f068_recruitment_sop.py",
        ):
            module = _load(filename)
            monkeypatch.setattr(module, "op", operations)
            module.upgrade()
        # Discovery must use actual names, not PostgreSQL's default naming.
        connection.execute(sa.text(
            "ALTER TABLE recruitments RENAME CONSTRAINT recruitments_candidate_id_fkey TO custom_candidate_reference"
        ))
    else:
        for table in MODELS:
            table.create(connection)
    config = _alembic_config(tmp_path, connection)
    command.stamp(config, "f068_recruitment_sop")
    ids = {name: uuid.uuid4() for name in ("tenant", "user", "agent", "blueprint", "recruitment")}
    for table, key in (("tenants", "tenant"), ("users", "user"), ("agents", "agent")):
        connection.execute(sa.text(f"INSERT INTO {table} VALUES (:id)"), {"id": ids[key]})
    connection.execute(sa.text(
        "INSERT INTO employee_blueprints "
        "(id, tenant_id, created_by, published_agent_id, requirement, specification, revision) "
        "VALUES (:blueprint, :tenant, :user, :agent, 'preserve draft', :specification, 2)"
    ), {**ids, "specification": '{"job":"analyst"}'})
    connection.execute(sa.text(
        "INSERT INTO recruitments "
        "(id, tenant_id, owner_id, candidate_id, revision, messages, resume, interviews, sop) "
        "VALUES (:recruitment, :tenant, :user, :agent, 3, '[]', :resume, '[]', :sop)"
    ), {**ids, "resume": '{"name":"candidate"}', "sop": '{"approved":true}'})

    def snapshots():
        return [connection.execute(sa.text(f"SELECT * FROM {table.name}")).all() for table in MODELS]

    def schema_contract():
        inspector = sa.inspect(connection)
        return {
            table.name: (
                [
                    {**column, "type": str(column["type"])}
                    for column in inspector.get_columns(table.name)
                ],
                inspector.get_indexes(table.name),
                inspector.get_unique_constraints(table.name),
            )
            for table in MODELS
        }

    before = snapshots()
    schema_before = schema_contract()
    command.upgrade(config, "head")
    assert schema_contract() == schema_before
    for table in MODELS:
        assert sa.inspect(connection).get_foreign_keys(table.name) == []
    assert snapshots() == before
    # Re-running the DDL is harmless even when a metadata-created DB has no FKs.
    module = _load("v1_11_5_f069_recruitment_logical_refs.py")
    monkeypatch.setattr(module, "op", operations)
    module.upgrade()
    for table in ("agents", "users", "tenants"):
        connection.execute(sa.text(f"DELETE FROM {table}"))
        assert snapshots() == before
    # The blueprint's one-published-agent constraint remains authoritative.
    with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
        connection.execute(sa.text(
            "INSERT INTO employee_blueprints "
            "SELECT :id, tenant_id, created_by, requirement, specification, revision, "
            "published_agent_id, published_at, updated_at FROM employee_blueprints"
        ), {"id": uuid.uuid4()})

    # Orphan references created by the supported parent-deletion behavior must
    # not force destructive data cleanup just to roll back the schema.
    command.downgrade(config, "-1")
    module.downgrade()  # Already-restored constraints are skipped.
    expected_actions = {
        "employee_blueprints": {"tenant_id": None, "created_by": None, "published_agent_id": "RESTRICT"},
        "recruitments": {"tenant_id": "CASCADE", "owner_id": "CASCADE", "candidate_id": "SET NULL"},
    }
    for table, actions in expected_actions.items():
        foreign_keys = sa.inspect(connection).get_foreign_keys(table)
        assert {fk["constrained_columns"][0]: fk["options"].get("ondelete") for fk in foreign_keys} == actions
    assert snapshots() == before
    assert schema_contract() == schema_before
    validation = connection.execute(sa.text(
        "SELECT convalidated FROM pg_constraint WHERE contype = 'f' "
        "AND conrelid IN ('employee_blueprints'::regclass, 'recruitments'::regclass)"
    )).scalars().all()
    assert validation == [False] * 6
    # NOT VALID still rejects new invalid references after rollback.
    with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
        connection.execute(sa.text("UPDATE recruitments SET candidate_id = :id"), {"id": uuid.uuid4()})
    command.upgrade(config, "head")
    assert snapshots() == before
    assert MigrationContext.configure(connection).get_current_revision() == REVISION
    for table in MODELS:
        assert sa.inspect(connection).get_foreign_keys(table.name) == []
