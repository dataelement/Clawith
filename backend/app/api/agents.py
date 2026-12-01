"""Agent (Digital Employee) API routes."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from loguru import logger
from sqlalchemy import String, cast, delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.core.permissions import build_visible_agents_query, check_agent_access, is_agent_creator
from app.core.security import get_current_user
from app.database import async_session, get_db
from app.models.agent import Agent, AgentPermission, AgentTemplate
from app.models.agent_run import AgentRun
from app.models.agent_run_event import AgentRunEvent
from app.models.org import OrgMember
from app.models.audit import AuditLog, ChatMessage
from app.models.chat_session import ChatSession
from app.models.user import User
from app.schemas.schemas import AgentCreate, AgentOut, AgentUpdate
from app.services.storage import get_storage_backend
from app.services.timezone_utils import DEFAULT_TIMEZONE
from app.services.access_relationships import ensure_access_granted_platform_relationships
from app.services.quota_guard import check_agent_creation_quota, QuotaExceeded
from app.models.tenant import Tenant
from app.models.participant import Participant
from app.models.workspace import WorkspaceEditLock
from app.services.okr_agent_hook import hook_new_agent
from app.services.agent_manager import agent_manager
from app.models.skill import Skill
from app.services.resource_discovery import import_mcp_from_smithery
from app.services.agent_runtime.persistence import enqueue_cancel
from app.services.llm.model_resolution import load_active_model
from app.services.employee_studio import prepare_creation, compile_personality, bind_created_agent
from app.dao import agent_dao, tenant_dao, user_dao

router = APIRouter(prefix="/agents", tags=["agents"])
settings = get_settings()


async def _get_active_admin_users(db: AsyncSession, tenant_id: uuid.UUID | None) -> list[User]:
    if not tenant_id:
        return []
    return list(await user_dao.list_admin_users(tenant_id))


async def _validate_active_agent_model(
    db: AsyncSession,
    *,
    model_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    field_name: str,
) -> None:
    if model_id is None:
        return
    if await load_active_model(db, model_id=model_id, tenant_id=tenant_id) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} must reference an active model in the Agent tenant",
        )


async def _lazy_reset_token_counters(agent: Agent, db: AsyncSession) -> bool:
    """Reset daily/monthly token counters if the day or month has changed.

    Returns True if any counter was reset (caller should commit/flush).
    """
    from datetime import datetime, timezone as tz

    now = datetime.now(tz.utc)
    changed = False

    last_daily = agent.last_daily_reset
    if last_daily is None or last_daily.date() < now.date():
        agent.tokens_used_today = 0
        agent.cache_read_tokens_today = 0
        agent.cache_creation_tokens_today = 0
        agent.last_daily_reset = now
        changed = True

    last_monthly = agent.last_monthly_reset
    if last_monthly is None or (last_monthly.year, last_monthly.month) < (now.year, now.month):
        agent.tokens_used_month = 0
        agent.cache_read_tokens_month = 0
        agent.cache_creation_tokens_month = 0
        agent.last_monthly_reset = now
        changed = True

    return changed


async def _build_unread_count_by_agent(
    db: AsyncSession,
    agents: list[Agent],
    current_user: User,
) -> dict[str, int]:
    """Return unread assistant/system/tool message counts for the current user per agent.

    The sidebar only needs user-facing unread state, so we scope strictly to sessions owned by
    the current platform user and ignore agent-to-agent / trigger-only threads.
    """

    if not agents:
        return {}

    agent_ids = [agent.id for agent in agents]
    result = await db.execute(
        select(ChatSession.agent_id, func.count(ChatMessage.id))
        .join(ChatMessage, ChatMessage.conversation_id == cast(ChatSession.id, String))
        .where(
            ChatSession.agent_id.in_(agent_ids),
            ChatSession.user_id == current_user.id,
            ChatSession.is_group.is_(False),
            ChatSession.source_channel.notin_(["agent", "trigger"]),
            ChatMessage.role.in_(["assistant", "system", "tool_call"]),
            ChatMessage.created_at
            > func.coalesce(
                ChatSession.last_read_at_by_user,
                datetime(1970, 1, 1, tzinfo=timezone.utc),
            ),
        )
        .group_by(ChatSession.agent_id)
    )
    return {str(row[0]): int(row[1] or 0) for row in result.all()}


def _serialize_agent_out(agent: Agent, unread_count: int = 0) -> AgentOut:
    payload = AgentOut.model_validate(agent).model_dump()
    payload["unread_count"] = unread_count
    return AgentOut.model_validate(payload)


@router.get("/templates")
async def list_templates(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all available agent templates."""
    from app.models.agent import AgentTemplate

    result = await db.execute(
        select(AgentTemplate).order_by(AgentTemplate.is_builtin.desc(), AgentTemplate.created_at.asc())
    )
    templates = result.scalars().all()
    return [
        {
            "id": str(t.id),
            "name": t.name,
            "description": t.description,
            "icon": t.icon,
            "category": t.category,
            "is_builtin": t.is_builtin,
            "soul_template": t.soul_template,
            "default_skills": t.default_skills,
            "default_autonomy_policy": t.default_autonomy_policy,
            "capability_bullets": t.capability_bullets or [],
        }
        for t in templates
    ]


async def _agent_to_out(
    db: AsyncSession,
    agent: Agent,
    viewer_id: uuid.UUID,
) -> AgentOut:
    """Serialize one agent with ``onboarded_for_me`` for the given viewer."""
    from app.services.onboarding import is_onboarded

    model = AgentOut.model_validate(agent)
    model.onboarded_for_me = await is_onboarded(db, agent.id, viewer_id)
    return model


async def _agents_to_out(
    db: AsyncSession,
    agents: list[Agent],
    viewer_id: uuid.UUID,
) -> list[AgentOut]:
    """List variant that fetches all junction rows in one query."""
    from app.services.onboarding import onboarded_agent_ids

    onboarded = await onboarded_agent_ids(db, viewer_id, [a.id for a in agents])
    out: list[AgentOut] = []
    for a in agents:
        model = AgentOut.model_validate(a)
        model.onboarded_for_me = a.id in onboarded
        out.append(model)
    return out


@router.get("/", response_model=list[AgentOut])
async def list_agents(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all agents the current user has access to."""
    stmt = build_visible_agents_query(
        current_user,
        tenant_id=current_user.tenant_id,
    ).order_by(Agent.created_at.desc())

    result = await db.execute(stmt)
    agents = result.scalars().all()
    # Lazy reset token counters
    needs_flush = False
    for a in agents:
        if await _lazy_reset_token_counters(a, db):
            needs_flush = True
    if needs_flush:
        await db.commit()
    unread_by_agent = await _build_unread_count_by_agent(db, agents, current_user)
    from app.services.onboarding import onboarded_agent_ids

    onboarded = await onboarded_agent_ids(db, current_user.id, [a.id for a in agents])
    out: list[AgentOut] = []
    for a in agents:
        model = _serialize_agent_out(a, unread_by_agent.get(str(a.id), 0))
        model.onboarded_for_me = a.id in onboarded
        out.append(model)
    return out


async def _background_agent_setup(
    agent_id: uuid.UUID,
    personality: str,
    boundaries: str,
    skill_ids: list[uuid.UUID],
    template_skill_folder_names: list[str],
    template_mcp_servers: list[str],
    include_default_skills: bool = True,
) -> None:
    """Run all creation tasks asynchronously with small, short-lived transactions."""
    # 1. Initialize agent file system from template
    try:
        async with async_session() as db:
            agent = await agent_dao.get(agent_id)
            if not agent:
                logger.error(f"[background_agent_setup] Agent {agent_id} not found")
                return
            await agent_manager.initialize_agent_files(
                db,
                agent,
                personality=personality,
                boundaries=boundaries,
            )
            await db.commit()
    except Exception as e:
        logger.exception(f"Error during agent file initialization for {agent_id}: {e}")
        async with async_session() as db:
            agent_result = await db.execute(
                select(Agent).where(
                    Agent.id == agent_id,
                    Agent.deleted_at.is_(None),
                )
            )
            agent = agent_result.scalar_one_or_none()
            if agent:
                agent.status = "error"
                await db.commit()
        return

    # 2. Skill resolution (reads from DB)
    skill_files_to_write = []
    try:
        async with async_session() as db:
            default_ids = set()
            if include_default_skills:
                default_result = await db.execute(select(Skill).where(Skill.is_default))
                default_ids = {s.id for s in default_result.scalars().all()}

            template_skill_ids = set()
            if template_skill_folder_names:
                tpl_skills_r = await db.execute(select(Skill).where(Skill.folder_name.in_(template_skill_folder_names)))
                template_skill_ids = {s.id for s in tpl_skills_r.scalars().all()}

            all_skill_ids = set(skill_ids) | default_ids | template_skill_ids

            if all_skill_ids:
                skills_result = await db.execute(
                    select(Skill).where(Skill.id.in_(all_skill_ids)).options(selectinload(Skill.files))
                )
                skills = skills_result.scalars().all()
                agent_prefix = agent_manager._agent_storage_prefix(agent_id)
                for skill in skills:
                    for sf in skill.files:
                        skill_files_to_write.append(
                            (f"{agent_prefix}/skills/{skill.folder_name}/{sf.path}", sf.content)
                        )
    except Exception as e:
        logger.exception(f"Error resolving skills for agent {agent_id}: {e}")
        async with async_session() as db:
            agent_result = await db.execute(
                select(Agent).where(
                    Agent.id == agent_id,
                    Agent.deleted_at.is_(None),
                )
            )
            agent = agent_result.scalar_one_or_none()
            if agent:
                agent.status = "error"
                await db.commit()
        return

    # 3. Skills Copying (I/O only, NO db connection held!)
    if skill_files_to_write:
        try:
            import asyncio

            storage = get_storage_backend()
            await asyncio.gather(
                *[storage.write_text(key, content, encoding="utf-8") for key, content in skill_files_to_write]
            )
            logger.info(f"[_skills_copy] background agent={agent_id} files={len(skill_files_to_write)} completed")
        except Exception as e:
            logger.exception(f"Error copying skills files for agent {agent_id}: {e}")
            async with async_session() as db:
                agent_result = await db.execute(
                    select(Agent).where(
                        Agent.id == agent_id,
                        Agent.deleted_at.is_(None),
                    )
                )
                agent = agent_result.scalar_one_or_none()
                if agent:
                    agent.status = "error"
                    await db.commit()
            return

    # 4. Install template MCP servers
    if template_mcp_servers:
        for server_id in template_mcp_servers:
            try:
                result_msg = await import_mcp_from_smithery(
                    server_id=server_id,
                    agent_id=agent_id,
                    config={},
                )
                if result_msg.startswith("❌"):
                    logger.warning(
                        f"[create_agent] background MCP pre-install for '{server_id}' "
                        f"on agent {agent_id} reported error: {result_msg[:200]}"
                    )
                else:
                    logger.info(
                        f"[create_agent] background MCP pre-install '{server_id}' succeeded for agent {agent_id}"
                    )
            except Exception as e:
                logger.warning(
                    f"[create_agent] background MCP pre-install for '{server_id}' on agent {agent_id} raised: {e}"
                )

    # 5. Start container and Hook OKR Agent
    try:
        async with async_session() as db:
            agent_result = await db.execute(
                select(Agent).where(
                    Agent.id == agent_id,
                    Agent.deleted_at.is_(None),
                )
            )
            agent = agent_result.scalar_one_or_none()
            if not agent:
                logger.error(f"[background_agent_setup] Agent {agent_id} not found before starting container")
                return

            await agent_manager.start_container(db, agent)

            if agent.tenant_id:
                await hook_new_agent(db, agent.id, agent.tenant_id)

            await db.commit()
    except Exception as e:
        logger.exception(f"Error starting container for agent {agent_id}: {e}")
        async with async_session() as db:
            agent_result = await db.execute(
                select(Agent).where(
                    Agent.id == agent_id,
                    Agent.deleted_at.is_(None),
                )
            )
            agent = agent_result.scalar_one_or_none()
            if agent:
                agent.status = "error"
                await db.commit()


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_agent(
    data: AgentCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new digital employee (any authenticated user)."""
    # Check agent creation quota
    try:
        await check_agent_creation_quota(current_user.id)
    except QuotaExceeded as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=e.message)

    # A TTL of 0 or less means the agent never expires.
    ttl_hours = current_user.quota_agent_ttl_hours

    # Determine target tenant: normally user's tenant; admins can override via payload
    target_tenant_id = current_user.tenant_id
    if current_user.role in ("platform_admin", "org_admin") and data.tenant_id:
        target_tenant_id = data.tenant_id

    blueprint = None
    specification = None
    if data.employee_blueprint_id is not None:
        assert data.employee_blueprint_revision is not None
        blueprint, specification = await prepare_creation(
            db, current_user, data.employee_blueprint_id, data.employee_blueprint_revision,
            target_tenant_id=target_tenant_id,
        )
        # The saved specification is authoritative, even for direct API callers.
        data = data.model_copy(update={
            "name": specification.name.strip(),
            "role_description": specification.objective[:500],
            "personality": compile_personality(specification),
            "boundaries": "\n".join(specification.boundaries),
            "skill_ids": list(dict.fromkeys(specification.skill_ids)),
            "template_id": None,
            "permission_scope_type": "user",
            "permission_scope_ids": [],
            "autonomy_policy": {
                "execute_code": "L3", "access_business_system_write": "L3",
                "financial_operations": "L3", "send_external_message": "L3",
                "delete_files": "L3", "modify_soul": "L3",
            },
        })

    recruitment_row = None
    recruitment_resume = None
    if data.recruitment_id is not None:
        from app.services.recruitment import confirmed_sop, prepare_candidate, compile_personality as compile_recruitment_personality
        assert data.recruitment_revision is not None
        recruitment_row, recruitment_resume = await prepare_candidate(
            db, current_user, data.recruitment_id, data.recruitment_revision,
            target_tenant_id=target_tenant_id,
        )
        data = data.model_copy(update={
            "name": recruitment_resume.name,
            "role_description": recruitment_resume.role,
            "agent_type": "native",
            "personality": compile_recruitment_personality(recruitment_resume, confirmed_sop(recruitment_row)),
            "boundaries": "\n".join(recruitment_resume.boundaries),
            "skill_ids": list({i for c in recruitment_resume.capabilities if c.selected for i in c.skill_ids}),
            "template_id": None,
            "permission_scope_type": "user", "permission_scope_ids": [], "permission_access_level": "use",
            "autonomy_policy": None,
        })

    # Get default limits from target tenant
    max_llm_calls = 1000
    default_max_triggers = 20
    default_min_poll = 5
    default_webhook_rate = 5
    default_heartbeat_interval = 240  # model default
    tenant_default_model_id = None
    if target_tenant_id:
        tenant_result = await db.execute(select(Tenant).where(Tenant.id == target_tenant_id))
        tenant = tenant_result.scalar_one_or_none()
        if tenant:
            ttl_hours = tenant.default_agent_ttl_hours
            max_llm_calls = tenant.default_max_llm_calls_per_day or 1000
            default_max_triggers = tenant.default_max_triggers or 20
            default_min_poll = tenant.min_poll_interval_floor or 5
            default_webhook_rate = tenant.max_webhook_rate_ceiling or 5
            tenant_default_model_id = tenant.default_model_id
            # Enforce heartbeat floor: new agents must respect company minimum
            if (
                tenant.min_heartbeat_interval_minutes
                and tenant.min_heartbeat_interval_minutes > default_heartbeat_interval
            ):
                default_heartbeat_interval = tenant.min_heartbeat_interval_minutes

    # Use a requested model only after an Active check. A stale deleted tenant
    # default is ignored without rewriting the historical Tenant reference.
    effective_primary_model_id = data.primary_model_id
    if effective_primary_model_id is not None:
        await _validate_active_agent_model(
            db,
            model_id=effective_primary_model_id,
            tenant_id=target_tenant_id,
            field_name="primary_model_id",
        )
    elif tenant_default_model_id is not None:
        active_default = await load_active_model(
            db,
            model_id=tenant_default_model_id,
            tenant_id=target_tenant_id,
        )
        effective_primary_model_id = active_default.id if active_default is not None else None
    await _validate_active_agent_model(
        db,
        model_id=data.fallback_model_id,
        tenant_id=target_tenant_id,
        field_name="fallback_model_id",
    )
    if blueprint is not None and effective_primary_model_id is None:
        raise HTTPException(400, "创建岗位员工需要配置可用模型")
    if recruitment_row is not None and effective_primary_model_id is None:
        raise HTTPException(400, "组装候选员工需要配置可用模型")
    expires_at = datetime.now(timezone.utc) + timedelta(hours=ttl_hours) if ttl_hours and ttl_hours > 0 else None

    agent = Agent(
        name=data.name,
        role_description=data.role_description,
        bio=data.bio,
        avatar_url=data.avatar_url,
        creator_id=current_user.id,
        tenant_id=target_tenant_id,
        agent_type=data.agent_type or "native",
        primary_model_id=effective_primary_model_id,
        fallback_model_id=data.fallback_model_id,
        max_tokens_per_day=data.max_tokens_per_day,
        max_tokens_per_month=data.max_tokens_per_month,
        template_id=data.template_id,
        status="creating" if data.agent_type != "openclaw" else "idle",
        expires_at=expires_at,
        max_llm_calls_per_day=max_llm_calls,
        max_triggers=default_max_triggers,
        min_poll_interval_min=default_min_poll,
        webhook_rate_limit=default_webhook_rate,
        heartbeat_interval_minutes=default_heartbeat_interval,
    )
    if data.autonomy_policy:
        agent.autonomy_policy = data.autonomy_policy

    db.add(agent)
    await db.flush()

    if blueprint is not None and specification is not None:
        bind_created_agent(db, blueprint, specification, agent.id)
    if recruitment_row is not None:
        from app.services.recruitment import bind_candidate
        assert recruitment_resume is not None
        await bind_candidate(db, recruitment_row, recruitment_resume, agent)

    # Auto-create Participant identity for the new agent
    db.add(
        Participant(
            type="agent",
            ref_id=agent.id,
            display_name=agent.name,
            avatar_url=agent.avatar_url,
        )
    )
    await db.flush()

    # Set permissions
    access_level = data.permission_access_level if data.permission_access_level in ("use", "manage") else "use"
    if data.permission_scope_type not in ("company", "user", "custom"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported permission_scope_type")
    if data.permission_scope_type == "company":
        agent.access_mode = "company"
        agent.company_access_level = access_level
        db.add(AgentPermission(agent_id=agent.id, scope_type="company", access_level=access_level))
    elif data.permission_scope_type == "user":
        agent.access_mode = "private"
        agent.company_access_level = access_level
        if data.permission_scope_ids:
            for scope_id in data.permission_scope_ids:
                db.add(
                    AgentPermission(agent_id=agent.id, scope_type="user", scope_id=scope_id, access_level=access_level)
                )
        else:
            # "仅自己" — insert creator as the only permitted user
            db.add(
                AgentPermission(agent_id=agent.id, scope_type="user", scope_id=current_user.id, access_level="manage")
            )
    elif data.permission_scope_type == "custom":
        agent.access_mode = "custom"
        agent.company_access_level = access_level
        db.add(AgentPermission(agent_id=agent.id, scope_type="user", scope_id=current_user.id, access_level="manage"))

    await db.flush()
    await ensure_access_granted_platform_relationships(db, agent, created_by_user_id=current_user.id)

    # For OpenClaw agents: skip file system and container setup, generate API key
    if agent.agent_type == "openclaw":
        raw_key = f"oc-{secrets.token_urlsafe(32)}"
        agent.api_key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
        agent.status = "idle"
        await db.commit()

        if agent.tenant_id:
            await hook_new_agent(db, agent.id, agent.tenant_id)
            await db.commit()

        out_model = await _agent_to_out(db, agent, current_user.id)
        out = out_model.model_dump()
        out["api_key"] = raw_key  # Return once on creation
        return out

    # Resolve template settings
    folder_names = []
    template_mcp_servers = []
    if data.template_id:
        tpl_r = await db.execute(select(AgentTemplate).where(AgentTemplate.id == data.template_id))
        tpl = tpl_r.scalar_one_or_none()
        if tpl:
            folder_names = list(tpl.default_skills or [])
            template_mcp_servers = list(tpl.default_mcp_servers or [])

    # Prepare return response before transaction is committed
    out = await _agent_to_out(db, agent, current_user.id)

    # Commit initial state to DB so background task can read the agent row
    await db.commit()

    # Dispatch heavy setup to background task
    background_tasks.add_task(
        _background_agent_setup,
        agent_id=agent.id,
        personality=data.personality or "",
        boundaries=data.boundaries or "",
        skill_ids=list(data.skill_ids or []),
        template_skill_folder_names=folder_names,
        template_mcp_servers=template_mcp_servers,
        include_default_skills=recruitment_row is None,
    )

    return out


@router.get("/{agent_id}")
async def get_agent(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get agent details."""
    agent, access_level = await check_agent_access(db, current_user, agent_id)
    # Lazy reset token counters
    if await _lazy_reset_token_counters(agent, db):
        await db.commit()
    out_model = await _agent_to_out(db, agent, current_user.id)
    out = out_model.model_dump()
    out["access_level"] = access_level

    # Resolve creator username (one extra query, only on detail page).
    # IMPORTANT: User.username is an association_proxy to User.identity.username.
    # We must eagerly load the identity relationship (selectinload) to avoid
    # async lazy-loading errors (SQLAlchemy raises MissingGreenlet in async context).
    if agent.creator_id:
        creator = await user_dao.get_with_identity(agent.creator_id)
        out["creator_username"] = creator.username if creator else None

    # Resolve effective timezone (agent → tenant → platform default)
    effective_tz = agent.timezone
    if not effective_tz and agent.tenant_id:
        tenant = await tenant_dao.get(agent.tenant_id)
        if tenant:
            effective_tz = tenant.timezone
    if not effective_tz:
        effective_tz = DEFAULT_TIMEZONE
    out["effective_timezone"] = effective_tz

    return out


@router.get("/{agent_id}/permissions")
async def get_agent_permissions(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get agent permission scope."""
    agent, access_level = await check_agent_access(db, current_user, agent_id)
    perms = await agent_dao.list_permissions(agent_id)
    can_manage = access_level == "manage"
    is_owner = is_agent_creator(current_user, agent)
    access_mode = getattr(agent, "access_mode", None) or "company"

    if not perms:
        return {
            "scope_type": access_mode,
            "scope_ids": [],
            "user_access": [],
            "access_level": "manage" if is_owner else "use",
            "effective_access_level": access_level,
            "can_manage": can_manage,
            "is_owner": is_owner,
            "creator_id": str(agent.creator_id) if agent.creator_id else None,
        }

    scope_type = access_mode
    scope_ids = [str(p.scope_id) for p in perms if p.scope_type == "user" and p.scope_id]
    perm_access_level = getattr(agent, "company_access_level", None) or next(
        (p.access_level for p in perms if p.scope_type == "company"),
        "use",
    )

    # Resolve names for display
    scope_names = []
    user_access = []
    display_user_ids = {uuid.UUID(sid) for sid in scope_ids}
    if access_mode == "custom":
        if agent.creator_id:
            display_user_ids.add(agent.creator_id)
        display_user_ids.update(admin.id for admin in await _get_active_admin_users(db, agent.tenant_id))

    if display_user_ids:
        users = await user_dao.list_by_ids(list(display_user_ids))
        users_by_id = {str(u.id): u for u in users}
        access_by_user_id = {
            str(perm.scope_id): (perm.access_level or "use")
            for perm in perms
            if perm.scope_type == "user" and perm.scope_id
        }
        ordered_user_ids = [str(uid) for uid in display_user_ids]
        ordered_user_ids.sort(
            key=lambda sid: (
                (users_by_id.get(sid).display_name or users_by_id.get(sid).username or "")
                if users_by_id.get(sid)
                else ""
            )
        )
        for perm in perms:
            if perm.scope_type != "user" or not perm.scope_id:
                continue
            sid = str(perm.scope_id)
            if sid not in ordered_user_ids:
                ordered_user_ids.append(sid)

        for sid in ordered_user_ids:
            u = users_by_id.get(sid)
            if not u:
                continue
            is_creator = agent.creator_id == u.id
            is_admin = u.role in ("platform_admin", "org_admin")
            is_required = access_mode == "custom" and (is_creator or is_admin)
            item = {
                "id": sid,
                "name": u.display_name or u.username,
                "username": u.username,
                "email": u.email,
                "role": u.role,
                "access_level": "manage" if is_required else access_by_user_id.get(sid, "use"),
                "is_required": is_required,
                "required_reason": "creator" if is_creator else "company_admin" if is_admin else None,
            }
            scope_names.append({"id": sid, "name": item["name"]})
            user_access.append(item)

    return {
        "scope_type": scope_type,
        "scope_ids": scope_ids,
        "scope_names": scope_names,
        "user_access": user_access,
        "access_level": perm_access_level,
        "effective_access_level": access_level,
        "can_manage": can_manage,
        "is_owner": is_owner,
        "creator_id": str(agent.creator_id) if agent.creator_id else None,
    }


@router.put("/{agent_id}/permissions")
async def update_agent_permissions(
    agent_id: uuid.UUID,
    data: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update agent permission scope (owner or platform_admin only)."""
    agent, access_level = await check_agent_access(db, current_user, agent_id)
    if access_level != "manage":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only manager can change permissions")

    scope_type = data.get("scope_type", "company")
    scope_ids = data.get("scope_ids", [])
    user_access = data.get("user_access", [])
    access_level = data.get("access_level", "use")
    if access_level not in ("use", "manage"):
        access_level = "use"
    if scope_type not in ("company", "user", "private", "custom"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported scope_type")
    if scope_type == "user":
        scope_type = "private"

    # Delete existing permissions
    from sqlalchemy import delete as sql_delete

    await db.execute(sql_delete(AgentPermission).where(AgentPermission.agent_id == agent_id))

    # Insert new permissions
    if scope_type == "company":
        agent.access_mode = "company"
        agent.company_access_level = access_level
        db.add(AgentPermission(agent_id=agent_id, scope_type="company", access_level=access_level))
    elif scope_type == "private":
        agent.access_mode = "private"
        agent.company_access_level = access_level
        # "Only me" means private to the agent creator, even when an org admin
        # is managing a company-visible agent created by someone else.
        db.add(
            AgentPermission(
                agent_id=agent_id,
                scope_type="user",
                scope_id=agent.creator_id or current_user.id,
                access_level="manage",
            )
        )
    elif scope_type == "custom":
        agent.access_mode = "custom"
        agent.company_access_level = access_level
        seen_user_ids: set[uuid.UUID] = set()
        creator_id = agent.creator_id or current_user.id
        required_manager_ids = {creator_id}
        required_manager_ids.update(admin.id for admin in await _get_active_admin_users(db, agent.tenant_id))
        for item in user_access:
            sid = item.get("id") or item.get("user_id")
            if not sid:
                continue
            uid = uuid.UUID(str(sid))
            if uid in seen_user_ids:
                continue
            lvl = item.get("access_level", "use")
            if lvl not in ("use", "manage"):
                lvl = "use"
            if uid in required_manager_ids:
                lvl = "manage"
            seen_user_ids.add(uid)
            db.add(AgentPermission(agent_id=agent_id, scope_type="user", scope_id=uid, access_level=lvl))
        for sid in scope_ids:
            uid = uuid.UUID(str(sid))
            if uid not in seen_user_ids:
                seen_user_ids.add(uid)
                db.add(
                    AgentPermission(
                        agent_id=agent_id,
                        scope_type="user",
                        scope_id=uid,
                        access_level="manage" if uid in required_manager_ids else access_level,
                    )
                )
        for uid in required_manager_ids:
            if uid not in seen_user_ids:
                db.add(AgentPermission(agent_id=agent_id, scope_type="user", scope_id=uid, access_level="manage"))

    await db.flush()
    relationships_changed = await ensure_access_granted_platform_relationships(
        db,
        agent,
        created_by_user_id=current_user.id,
    )
    if relationships_changed:
        from app.api.relationships import _regenerate_relationships_file

        await _regenerate_relationships_file(db, agent_id)

    await db.commit()
    return {"status": "ok"}


@router.get("/{agent_id}/permissions/candidates")
async def get_agent_permission_candidates(
    agent_id: uuid.UUID,
    search: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return org members that can be granted custom access.

    For members without a linked platform account (user_id is None), we call
    get_platform_user_by_org_member which will find-or-create a User using the
    member's email/phone, then link it back to the OrgMember row.
    """
    agent, access_level = await check_agent_access(db, current_user, agent_id)
    if access_level != "manage":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only manager can change permissions")

    member_query = select(OrgMember).where(
        OrgMember.tenant_id == agent.tenant_id,
        OrgMember.status == "active",
    )
    if search:
        pattern = f"%{search}%"
        member_query = member_query.where(
            OrgMember.name.ilike(pattern)
            | OrgMember.email.ilike(pattern)
            | OrgMember.name_translit_full.ilike(pattern)
            | OrgMember.name_translit_initial.ilike(pattern)
        )

    members_result = await db.execute(member_query.order_by(OrgMember.name.asc()).limit(50))
    members = members_result.scalars().all()

    # For members already linked, batch-load User rows for display info.
    linked_user_ids = [m.user_id for m in members if m.user_id]
    users_by_id: dict[uuid.UUID, User] = {}
    if linked_user_ids:
        users_result = await db.execute(
            select(User)
            .where(User.id.in_(linked_user_ids), User.tenant_id == agent.tenant_id)
            .options(selectinload(User.identity))
        )
        users_by_id = {u.id: u for u in users_result.scalars().all()}

    from app.services.channel_user_service import get_platform_user_by_org_member

    candidates = []
    for m in members:
        if m.user_id:
            u = users_by_id.get(m.user_id)
        else:
            # No platform account yet — find-or-create one from OrgMember info
            # and link it back so future lookups hit Case 1.
            try:
                u = await get_platform_user_by_org_member(db, m, agent_tenant_id=agent.tenant_id)
            except Exception:
                # If user creation fails for any reason, skip this member
                continue

        if u is None:
            continue

        candidates.append(
            {
                "id": str(u.id),  # always a valid User.id
                "name": m.name,
                "username": u.username if u else None,
                "email": m.email or (u.email if u else None),
                "title": m.title or None,
                "avatar_url": m.avatar_url or None,
            }
        )

    await db.commit()

    return {
        "users": candidates,
        "agents": [],
    }


@router.patch("/{agent_id}", response_model=AgentOut)
async def update_agent(
    agent_id: uuid.UUID,
    data: AgentUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update agent settings (creator or admin)."""
    agent, _access = await check_agent_access(db, current_user, agent_id)

    is_admin = current_user.role in ("platform_admin", "org_admin")

    if not is_agent_creator(current_user, agent) and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only creator or admin can update agent settings"
        )

    update_data = data.model_dump(exclude_unset=True)

    for field_name in ("primary_model_id", "fallback_model_id"):
        if field_name in update_data:
            await _validate_active_agent_model(
                db,
                model_id=update_data[field_name],
                tenant_id=agent.tenant_id,
                field_name=field_name,
            )

    # expires_at: admin only
    if "expires_at" in update_data:
        if not is_admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admin can modify agent expiry time")
        from datetime import datetime, timezone as tz

        new_expires = update_data["expires_at"]
        # Allow any value: extend, shorten, or null (permanent).
        # Re-activate the agent if new expiry is in the future or cleared.
        if new_expires is None or new_expires > datetime.now(tz.utc):
            if agent.is_expired:
                agent.is_expired = False
                agent.status = "idle"

    # Enforce heartbeat floor from tenant
    clamped_fields = []  # track fields adjusted by tenant floor
    if "heartbeat_interval_minutes" in update_data and current_user.tenant_id:
        from app.models.tenant import Tenant

        t_result = await db.execute(select(Tenant).where(Tenant.id == current_user.tenant_id))
        tenant = t_result.scalar_one_or_none()
        if tenant and update_data["heartbeat_interval_minutes"] < tenant.min_heartbeat_interval_minutes:
            update_data["heartbeat_interval_minutes"] = tenant.min_heartbeat_interval_minutes
            clamped_fields.append(
                {
                    "field": "heartbeat_interval_minutes",
                    "requested": update_data["heartbeat_interval_minutes"],
                    "applied": tenant.min_heartbeat_interval_minutes,
                    "reason": "company_floor",
                }
            )

    # Enforce trigger limit floors from tenant
    trigger_fields = {"min_poll_interval_min", "webhook_rate_limit", "max_triggers"}
    if trigger_fields & set(update_data.keys()) and current_user.tenant_id:
        from app.models.tenant import Tenant

        t_result = await db.execute(select(Tenant).where(Tenant.id == current_user.tenant_id))
        tenant = t_result.scalar_one_or_none()
        if tenant:
            if "min_poll_interval_min" in update_data:
                original = update_data["min_poll_interval_min"]
                update_data["min_poll_interval_min"] = max(original, tenant.min_poll_interval_floor)
                if update_data["min_poll_interval_min"] != original:
                    clamped_fields.append(
                        {
                            "field": "min_poll_interval_min",
                            "requested": original,
                            "applied": update_data["min_poll_interval_min"],
                            "reason": "company_floor",
                        }
                    )
            if "webhook_rate_limit" in update_data:
                original = update_data["webhook_rate_limit"]
                update_data["webhook_rate_limit"] = min(original, tenant.max_webhook_rate_ceiling)
                if update_data["webhook_rate_limit"] != original:
                    clamped_fields.append(
                        {
                            "field": "webhook_rate_limit",
                            "requested": original,
                            "applied": update_data["webhook_rate_limit"],
                            "reason": "company_ceiling",
                        }
                    )

    for field, value in update_data.items():
        setattr(agent, field, value)
    await db.flush()

    # Sync Participant display_name / avatar if changed
    if "name" in update_data or "avatar_url" in update_data:
        from app.models.participant import Participant

        p_r = await db.execute(select(Participant).where(Participant.type == "agent", Participant.ref_id == agent_id))
        p = p_r.scalar_one_or_none()
        if p:
            if "name" in update_data:
                p.display_name = agent.name
            if "avatar_url" in update_data:
                p.avatar_url = agent.avatar_url
            await db.flush()

    out_model = await _agent_to_out(db, agent, current_user.id)
    out = out_model.model_dump()
    if clamped_fields:
        out["_clamped_fields"] = clamped_fields
    return out


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Logically delete an Agent while retaining its history and Workspace."""
    agent, _access = await check_agent_access(
        db,
        current_user,
        agent_id,
        include_deleted=True,
    )
    if not is_agent_creator(current_user, agent) and current_user.role not in (
        "super_admin",
        "org_admin",
        "platform_admin",
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only creator or admin can delete agent")

    # System agents (OKR Agent, etc.) cannot be deleted — they are seeded by the
    # platform and required for core features. Disable them via settings instead.
    if agent.is_system:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System agents cannot be deleted. Disable the related feature (e.g. OKR) in Company Settings instead.",
        )

    if agent.deleted_at is None:
        agent.deleted_at = datetime.now(timezone.utc)
        agent.status = "stopped"
        db.add(
            AuditLog(
                user_id=current_user.id,
                agent_id=agent.id,
                action="agent_deleted",
                details={
                    "resource_id": str(agent.id),
                    "tenant_id": str(agent.tenant_id) if agent.tenant_id else None,
                    "name": agent.name,
                },
            )
        )
        await db.commit()

    if agent.tenant_id is not None:
        run_result = await db.execute(
            select(AgentRun.id)
            .where(
                AgentRun.tenant_id == agent.tenant_id,
                AgentRun.agent_id == agent.id,
                ~exists().where(
                    AgentRunEvent.run_id == AgentRun.id,
                    AgentRunEvent.event_type.in_(
                        ("run_completed", "run_failed", "run_cancelled")
                    ),
                ),
            )
            .order_by(AgentRun.created_at, AgentRun.id)
        )
        for run_id in run_result.scalars().all():
            await enqueue_cancel(
                db,
                tenant_id=agent.tenant_id,
                run_id=run_id,
                idempotency_key=f"agent-delete:{agent.id}:run:{run_id}",
                reason="agent_deleted",
                actor_user_id=current_user.id,
            )

    await db.execute(
        delete(WorkspaceEditLock).where(WorkspaceEditLock.agent_id == agent.id)
    )
    await db.commit()

    try:
        removed = await agent_manager.remove_container(agent)
        if removed:
            await db.commit()
        else:
            logger.warning(
                "Container removal requires retry for logically deleted Agent {}",
                agent.id,
            )
    except Exception:
        logger.exception(
            "Container removal failed for logically deleted Agent {}",
            agent.id,
        )


@router.post("/{agent_id}/start", response_model=AgentOut)
async def start_agent(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Start an agent's container."""
    agent, access_level = await check_agent_access(db, current_user, agent_id)
    if access_level != "manage":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only manager can start agent")

    from app.services.agent_manager import agent_manager

    await agent_manager.start_container(db, agent)
    await db.flush()
    return await _agent_to_out(db, agent, current_user.id)


@router.post("/{agent_id}/stop", response_model=AgentOut)
async def stop_agent(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stop an agent's container."""
    agent, access_level = await check_agent_access(db, current_user, agent_id)
    if access_level != "manage":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only manager can stop agent")

    from app.services.agent_manager import agent_manager

    await agent_manager.stop_container(agent)
    await db.flush()
    return await _agent_to_out(db, agent, current_user.id)


# ─── Agent-Level Approvals ──────────────────────────────


@router.get("/{agent_id}/approvals")
async def list_agent_approvals(
    agent_id: uuid.UUID,
    status_filter: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List approval requests for a specific agent. Only creator or admin can view."""
    agent, _access = await check_agent_access(db, current_user, agent_id)
    if not is_agent_creator(current_user, agent) and current_user.role not in ("platform_admin", "org_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only agent creator or admin can view approvals"
        )

    from app.models.audit import ApprovalRequest

    query = select(ApprovalRequest).where(ApprovalRequest.agent_id == agent_id)
    if status_filter:
        query = query.where(ApprovalRequest.status == status_filter)
    query = query.order_by(ApprovalRequest.created_at.desc())
    result = await db.execute(query)
    approvals = result.scalars().all()

    return [
        {
            "id": str(a.id),
            "agent_id": str(a.agent_id),
            "action_type": a.action_type,
            "details": a.details,
            "status": a.status,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "resolved_at": a.resolved_at.isoformat() if a.resolved_at else None,
            "resolved_by": str(a.resolved_by) if a.resolved_by else None,
        }
        for a in approvals
    ]


@router.post("/{agent_id}/approvals/{approval_id}/resolve")
async def resolve_agent_approval(
    agent_id: uuid.UUID,
    approval_id: uuid.UUID,
    data: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Approve or reject a pending approval for a specific agent."""
    agent, _access = await check_agent_access(db, current_user, agent_id)

    from app.services.autonomy_service import autonomy_service

    action = data.get("action", "reject")
    try:
        approval = await autonomy_service.resolve_approval(db, approval_id, current_user, action)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    await db.commit()
    return {
        "id": str(approval.id),
        "status": approval.status,
        "resolved_at": approval.resolved_at.isoformat() if approval.resolved_at else None,
    }


# ─── OpenClaw API Key Management ────────────────────────


@router.post("/{agent_id}/api-key")
async def generate_or_reset_api_key(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Generate or regenerate API key for an OpenClaw agent."""
    agent, _access = await check_agent_access(db, current_user, agent_id)
    if not is_agent_creator(current_user, agent) and current_user.role not in ("platform_admin", "org_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only creator or admin can manage API keys")
    if getattr(agent, "agent_type", "native") != "openclaw":
        raise HTTPException(status_code=400, detail="API keys are only available for OpenClaw agents")

    raw_key = f"oc-{secrets.token_urlsafe(32)}"
    agent.api_key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    await db.commit()

    return {"api_key": raw_key, "message": "Key configured successfully."}


@router.get("/{agent_id}/gateway-messages")
async def list_gateway_messages(
    agent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent gateway messages for an OpenClaw agent."""
    agent, _access = await check_agent_access(db, current_user, agent_id)

    from app.models.gateway_message import GatewayMessage

    result = await db.execute(
        select(GatewayMessage)
        .where(GatewayMessage.agent_id == agent_id)
        .order_by(GatewayMessage.created_at.desc())
        .limit(50)
    )
    messages = result.scalars().all()

    out = []
    for m in messages:
        sender_name = None
        if m.sender_agent_id:
            r = await db.execute(select(Agent.name).where(Agent.id == m.sender_agent_id))
            sender_name = r.scalar_one_or_none()
        out.append(
            {
                "id": str(m.id),
                "sender_agent_name": sender_name,
                "content": m.content,
                "status": m.status,
                "result": m.result,
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "delivered_at": m.delivered_at.isoformat() if m.delivered_at else None,
                "completed_at": m.completed_at.isoformat() if m.completed_at else None,
            }
        )
    return out
