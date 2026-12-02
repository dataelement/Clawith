"""Real PostgreSQL quota transactions and interview service regressions.

Set RECRUITMENT_TEST_DATABASE_URL to a disposable PostgreSQL database. Each
case creates and drops its own random schema. Only the four models exercised
here are installed, without unrelated foreign keys; this is not migration
coverage. Runtime dispatch and model resolution are doubles, not live runs.
"""

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import Enum, ForeignKeyConstraint, MetaData, String, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.dao.base import tenant_context
from app.database import bind_session_context
from app.models.agent import Agent
from app.models.chat_session import ChatSession
from app.models.recruitment import Recruitment
from app.models.user import User
from app.schemas.recruitment import ContinueInterview, Resume, StartInterview, Talk
from app.services import quota_guard
from app.services import recruitment as hr
from app.services import recruitment_interviews as interviews


@pytest_asyncio.fixture
async def quota_env(monkeypatch):
    url = os.environ.get("RECRUITMENT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RECRUITMENT_TEST_DATABASE_URL is required for PostgreSQL quota tests")
    schema = "quota_test_" + uuid.uuid4().hex
    engine = create_async_engine(url, execution_options={"schema_translate_map": {None: schema}})
    metadata = MetaData(schema=schema)
    for model in (User, Agent, Recruitment, ChatSession):
        table = model.__table__.to_metadata(metadata, schema=schema)
        # Retain actual columns/defaults/types, but do not install the entire
        # application graph merely to test quotas. Enum values remain strings.
        for constraint in list(table.constraints):
            if isinstance(constraint, ForeignKeyConstraint):
                table.constraints.remove(constraint)
        table.foreign_keys.clear()
        for column in table.columns:
            column.foreign_keys.clear()
            if isinstance(column.type, Enum):
                column.type = String(50)
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db, bind_session_context(db):
            user = User(display_name="Quota tester", tenant_id=uuid.uuid4(), role="member",
                        quota_message_limit=2, quota_message_period="daily", quota_messages_used=0)
            db.add(user)
            await db.flush()
            agent = Agent(name="Quota candidate", creator_id=user.id, tenant_id=user.tenant_id,
                          status="idle", is_expired=False)
            db.add(agent)
            await db.flush()
            resume = Resume(
                name="研究助理", role="整理资料", goal="准确摘要", audience="本人", scope="personal",
                boundaries=["仅使用提供的资料"], output="回复摘要", work_arrangement="手动",
                memory="当前会话", notification="当前会话", permissions="本人使用",
                capabilities=[{"key": "summarize", "name": "摘要", "description": "整理资料"}],
                interview_tasks=[{"title": "摘要", "instruction": "将收入100整理为摘要", "look_for": "数字准确"}],
            )
            row = Recruitment(tenant_id=user.tenant_id, owner_id=user.id, candidate_id=agent.id,
                              candidate_hash=hr.resume_hash(resume), resume=resume.model_dump(mode="json"),
                              revision=1, messages=[], interviews=[])
            session = ChatSession(tenant_id=user.tenant_id, agent_id=agent.id, user_id=user.id,
                                  session_type="direct", title="Quota interview")
            db.add_all([row, session])
            await db.commit()
            dispatch = AsyncMock(return_value=SimpleNamespace(handle=SimpleNamespace(run_id=uuid.uuid4())))

            @asynccontextmanager
            async def reader(_db):
                yield SimpleNamespace()

            monkeypatch.setattr(interviews, "open_run_state_reader", reader)
            monkeypatch.setattr(interviews, "enqueue_chat_runtime", dispatch)
            monkeypatch.setattr(interviews, "resolve_active_agent_model", AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4())))
            monkeypatch.setattr(interviews, "get_or_create_user_participant", AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4())))
            monkeypatch.setattr(interviews, "create_direct_session", AsyncMock(return_value=session))
            monkeypatch.setattr(interviews, "read_state", AsyncMock(return_value=SimpleNamespace(
                execution_status="waiting_user", waiting_correlation_id="quota-followup")))
            with tenant_context(user.tenant_id):
                yield SimpleNamespace(db=db, sessions=sessions, user=user, user_id=user.id, agent=agent, row=row,
                                      session=session, dispatch=dispatch, task=resume.interview_tasks[0])
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()


async def usage(env):
    async with env.sessions() as observer:
        return (await observer.execute(select(User.quota_messages_used, User.quota_period_start)
                                       .where(User.id == env.user_id))).one()


async def add_interview(env):
    identifier = uuid.uuid4()
    env.row.interviews = [{"id": str(identifier), "candidate_id": str(env.agent.id),
                           "session_id": str(env.session.id), "run_id": str(uuid.uuid4())}]
    await env.db.commit()
    return identifier


@pytest.mark.parametrize("period,age", [("daily", 2), ("weekly", 8), ("monthly", 31)])
async def test_expired_period_resets_before_consumption(quota_env, period, age):
    env = quota_env
    old = datetime.now(UTC) - timedelta(days=age)
    env.user.quota_message_period = period
    env.user.quota_messages_used = env.user.quota_message_limit
    env.user.quota_period_start = old
    await env.db.commit()
    await quota_guard.consume_conversation_quota(env.db, env.user)
    assert env.user.quota_messages_used == 1
    assert env.user.quota_period_start > old
    assert (await usage(env))[0] == 2  # Reservation has not committed.
    await env.db.commit()
    assert (await usage(env))[0] == 1


async def test_initializes_period_once_without_early_commit(quota_env):
    env = quota_env
    assert (await usage(env)) == (0, None)
    await quota_guard.consume_conversation_quota(env.db, env.user)
    start = env.user.quota_period_start
    assert start is not None
    assert (await usage(env)) == (0, None)
    await env.db.commit()
    await quota_guard.consume_conversation_quota(env.db, env.user)
    assert env.user.quota_period_start == start
    await env.db.commit()
    assert (await usage(env)) == (2, start)
    with pytest.raises(quota_guard.QuotaExceeded, match="Message quota exceeded") as error:
        await quota_guard.consume_conversation_quota(env.db, env.user)
    assert error.value.quota_type == "conversation"
    await env.db.rollback()
    assert (await usage(env)) == (2, start)


async def test_permanent_period_does_not_reset(quota_env):
    env = quota_env
    old = datetime.now(UTC) - timedelta(days=400)
    env.user.quota_message_period = "permanent"
    env.user.quota_period_start = old
    env.user.quota_messages_used = 2
    await env.db.commit()
    with pytest.raises(quota_guard.QuotaExceeded):
        await quota_guard.consume_conversation_quota(env.db, env.user)
    await env.db.rollback()
    assert (await usage(env)) == (2, old)


@pytest.mark.parametrize("role", ["platform_admin", "org_admin"])
async def test_admin_is_exempt_without_counter_or_period_mutation(quota_env, role):
    env = quota_env
    env.user.role = role
    env.user.quota_message_limit = 0
    await env.db.commit()
    await quota_guard.consume_conversation_quota(env.db, env.user)
    await env.db.commit()
    assert (await usage(env)) == (0, None)


@pytest.mark.parametrize("reset", [False, True])
async def test_quota_and_business_mutation_roll_back_together(quota_env, reset):
    env = quota_env
    old = datetime.now(UTC) - timedelta(days=2) if reset else None
    env.user.quota_period_start = old
    env.user.quota_messages_used = 2 if reset else 0
    await env.db.commit()
    await quota_guard.consume_conversation_quota(env.db, env.user)
    env.row.revision = 2
    await env.db.flush()
    assert (await usage(env)) == (2 if reset else 0, old)
    row_id = env.row.id
    user_id = env.user.id
    await env.db.rollback()
    # Rollback expires ORM objects, so inspect from another real session.
    async with env.sessions() as observer:
        user = await observer.get(User, user_id)
        row = await observer.get(Recruitment, row_id)
        assert (user.quota_messages_used, user.quota_period_start) == (2 if reset else 0, old)
        assert row.revision == 1


@pytest.mark.parametrize("operation", ["start", "continue"])
@pytest.mark.parametrize("expiry", ["flag", "timestamp"])
async def test_actual_interview_entrypoints_reject_expired_agent(quota_env, operation, expiry):
    env = quota_env
    identifier = await add_interview(env) if operation == "continue" else None
    env.agent.is_expired = expiry == "flag"
    env.agent.expires_at = datetime.now(UTC) - timedelta(seconds=1) if expiry == "timestamp" else None
    await env.db.commit()
    with pytest.raises(HTTPException) as error:
        if operation == "start":
            await interviews.start(env.db, env.user, env.row.id,
                                   StartInterview(revision=1, request_id=uuid.uuid4(), task=env.task))
        else:
            await interviews.continue_interview(env.db, env.user, env.row.id, identifier,
                                                ContinueInterview(revision=1, request_id=uuid.uuid4(), content="补充合法资料"))
    assert error.value.status_code == 403
    assert "expired" in error.value.detail
    env.dispatch.assert_not_awaited()
    assert (await usage(env)) == (0, None)
    assert env.row.revision == 1


@pytest.mark.parametrize("operation", ["start", "continue"])
async def test_valid_interview_input_consumes_exactly_once(quota_env, operation):
    env = quota_env
    identifier = await add_interview(env) if operation == "continue" else None
    env.agent.expires_at = datetime.now(UTC) + timedelta(days=1)
    await env.db.commit()
    request_id = uuid.uuid4()
    if operation == "start":
        row = await interviews.start(env.db, env.user, env.row.id,
                                     StartInterview(revision=1, request_id=request_id, task=env.task))
        assert row.interviews[0]["id"] == str(request_id)
    else:
        row = await interviews.continue_interview(env.db, env.user, env.row.id, identifier,
                                                  ContinueInterview(revision=1, request_id=request_id, content="补充合法资料"))
        assert env.dispatch.await_args.kwargs["resume_correlation_id"] == "quota-followup"
    assert row.revision == 2
    assert env.user.quota_messages_used == 1
    assert (await usage(env)) == (0, None)
    env.dispatch.assert_awaited_once()
    assert env.dispatch.await_args.kwargs["message_id"] == request_id
    await env.db.commit()
    assert (await usage(env))[0] == 1


async def test_same_start_uuid_returns_existing_interview_after_quota_exhausted(quota_env):
    env = quota_env
    env.user.quota_message_limit = 1
    await env.db.commit()
    data = StartInterview(revision=1, request_id=uuid.uuid4(), task=env.task)
    first = await interviews.start(env.db, env.user, env.row.id, data)
    saved_interviews = first.interviews.copy()
    await env.db.commit()
    assert (await usage(env))[0] == 1
    retried = await interviews.start(env.db, env.user, env.row.id, data)
    assert retried.interviews == saved_interviews
    assert retried.revision == 2
    env.dispatch.assert_awaited_once()
    with pytest.raises(HTTPException) as error:
        await interviews.start(env.db, env.user, env.row.id,
                               StartInterview(revision=2, request_id=uuid.uuid4(), task=env.task))
    assert error.value.status_code == 403
    assert "Message quota exceeded" in error.value.detail
    assert (await usage(env))[0] == 1


@pytest.mark.parametrize("operation", ["start", "continue", "talk"])
async def test_exhausted_quota_denies_each_actual_input_boundary(quota_env, operation, monkeypatch):
    env = quota_env
    identifier = await add_interview(env) if operation == "continue" else None
    env.user.quota_messages_used = 2
    await env.db.commit()
    resolve_model = AsyncMock()
    monkeypatch.setattr(hr, "resolve_hr_model", resolve_model)
    with pytest.raises(HTTPException) as error:
        if operation == "start":
            await interviews.start(env.db, env.user, env.row.id,
                                   StartInterview(revision=1, request_id=uuid.uuid4(), task=env.task))
        elif operation == "continue":
            await interviews.continue_interview(env.db, env.user, env.row.id, identifier,
                                                ContinueInterview(revision=1, request_id=uuid.uuid4(), content="补充资料"))
        else:
            await hr.talk(env.db, env.user, env.row.id, Talk(revision=1, content="招聘研究助理"))
    assert error.value.status_code == 403
    assert "Message quota exceeded" in error.value.detail
    env.dispatch.assert_not_awaited()
    resolve_model.assert_not_awaited()
    await env.db.rollback()
    assert (await usage(env)) == (2, None)


@pytest.mark.parametrize("operation", ["start", "continue"])
async def test_failed_runtime_acceptance_does_not_commit_quota(quota_env, operation):
    env = quota_env
    identifier = await add_interview(env) if operation == "continue" else None
    env.dispatch.return_value = None
    row_id, user_id = env.row.id, env.user.id
    with pytest.raises(HTTPException) as error:
        if operation == "start":
            await interviews.start(env.db, env.user, row_id,
                                   StartInterview(revision=1, request_id=uuid.uuid4(), task=env.task))
        else:
            await interviews.continue_interview(env.db, env.user, row_id, identifier,
                                                ContinueInterview(revision=1, request_id=uuid.uuid4(), content="补充资料"))
    assert error.value.status_code == 503
    assert env.user.quota_messages_used == 1
    assert (await usage(env)) == (0, None)
    await env.db.rollback()
    async with env.sessions() as observer:
        user = await observer.get(User, user_id)
        row = await observer.get(Recruitment, row_id)
        assert (user.quota_messages_used, user.quota_period_start) == (0, None)
        assert row.revision == 1
        assert len(row.interviews) == (1 if operation == "continue" else 0)


async def test_lock_refreshes_stale_authentication_snapshot(quota_env):
    env = quota_env
    async with env.sessions() as writer:
        await writer.execute(update(User).where(User.id == env.user.id).values(quota_messages_used=2))
        await writer.commit()
    assert env.user.quota_messages_used == 0
    with pytest.raises(quota_guard.QuotaExceeded):
        await quota_guard.consume_conversation_quota(env.db, env.user)
    assert env.user.quota_messages_used == 2


async def test_competing_transactions_cannot_spend_last_slot_twice(quota_env):
    env = quota_env
    env.user.quota_message_limit = 1
    await env.db.commit()
    async with env.sessions() as other:
        stale_user = await other.get(User, env.user.id)
        await quota_guard.consume_conversation_quota(env.db, env.user)
        competing = asyncio.create_task(quota_guard.consume_conversation_quota(other, stale_user))
        try:
            # The second transaction must remain blocked while the first
            # reservation owns the row lock, then reload usage after commit.
            finished, _ = await asyncio.wait({competing}, timeout=0.05)
            assert not finished
            await env.db.commit()
            with pytest.raises(quota_guard.QuotaExceeded):
                await asyncio.wait_for(competing, timeout=5)
            await other.rollback()
        finally:
            if not competing.done():
                competing.cancel()
                await asyncio.gather(competing, return_exceptions=True)
    assert (await usage(env))[0] == 1


async def test_talk_failure_rolls_back_initial_period_and_usage(quota_env, monkeypatch):
    env = quota_env
    model = AsyncMock(side_effect=HTTPException(400, "No usable model"))
    monkeypatch.setattr(hr, "resolve_hr_model", model)
    row_id, user_id = env.row.id, env.user.id
    with pytest.raises(HTTPException, match="No usable model"):
        await hr.talk(env.db, env.user, row_id, Talk(revision=1, content="招聘研究助理"))
    assert env.user.quota_messages_used == 1
    assert env.user.quota_period_start is not None
    assert (await usage(env)) == (0, None)
    await env.db.rollback()
    async with env.sessions() as observer:
        user = await observer.get(User, user_id)
        row = await observer.get(Recruitment, row_id)
        assert (user.quota_messages_used, user.quota_period_start) == (0, None)
        assert row.revision == 1 and row.messages == []
