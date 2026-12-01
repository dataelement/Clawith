import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import tools as tools_api
from app.services import hr_data_tools
from app.services import recruitment_authoring as authoring


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


@pytest.mark.asyncio
async def test_hr_tool_config_is_private_and_has_no_agent_override(monkeypatch):
    tenant_id = uuid.uuid4()
    agent = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id)
    tool = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, source="admin", type=hr_data_tools.TOOL_TYPE,
        config={hr_data_tools.PAYLOAD_KEY: "server-only-ciphertext"}, config_schema={},
    )
    assignment = SimpleNamespace(config={hr_data_tools.PAYLOAD_KEY: "copied-ciphertext"})

    class Database:
        def __init__(self):
            self.values = iter((tool, assignment, tool))

        async def execute(self, _statement):
            return _ScalarResult(next(self.values))

    async def manager(*_args):
        return agent

    async def assignments(*_args):
        return {str(tool.id): assignment}

    monkeypatch.setattr(tools_api, "_require_agent_tool_manager", manager)
    monkeypatch.setattr(tools_api, "_load_agent_tool_assignments", assignments)
    db = Database()
    response = await tools_api.get_agent_tool_config(
        agent.id, tool.id, SimpleNamespace(role="org_admin", tenant_id=tenant_id), db,
    )
    assert response == {"global_config": {}, "agent_config": {}, "merged_config": {}, "config_schema": {}}

    with pytest.raises(HTTPException, match="没有可编辑的员工级配置") as error:
        await tools_api.update_agent_tool_config(
            agent.id, tool.id, tools_api.AgentToolConfigUpdate(config={"value": "replacement"}),
            SimpleNamespace(role="org_admin", tenant_id=tenant_id), db,
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_public_company_config_keeps_normal_tool_behavior(monkeypatch):
    expected = {"endpoint": "configured"}

    async def company_config(*_args):
        return expected

    monkeypatch.setattr(tools_api, "get_tool_company_config", company_config)
    regular = SimpleNamespace(type="mcp")
    private = SimpleNamespace(type=hr_data_tools.TOOL_TYPE)
    assert await tools_api._public_tool_company_config(object(), regular, uuid.uuid4()) == expected
    assert await tools_api._public_tool_company_config(object(), private, uuid.uuid4()) == {}


def test_invalid_source_configuration_isolated_by_tenant(monkeypatch):
    tenant_id = uuid.uuid4()
    other_tenant_id = uuid.uuid4()
    settings = authoring.get_settings()
    monkeypatch.setattr(settings, "HR_AUTHORING_MCP_SOURCES", {
        "unrelated-invalid": {"tenant_id": str(other_tenant_id), "label": "Incomplete"},
        "current-valid": {
            "tenant_id": str(tenant_id), "label": "Orders", "url": "https://mcp.example.test/read",
            "tool_name": "lookup_order",
            "samples": [{"label": "Found", "arguments": {"order_id": "DEMO-1"},
                         "expected": {"status": "FOUND"}}],
        },
    })
    user = SimpleNamespace(role="org_admin", tenant_id=tenant_id)
    assert authoring.source_options(user) == [authoring.SourceOption(id="current-valid", label="Orders")]

    monkeypatch.setattr(settings, "HR_AUTHORING_MCP_SOURCES", {
        "current-invalid": {"tenant_id": str(tenant_id), "label": "Incomplete"},
    })
    with pytest.raises(HTTPException, match="当前企业配置") as error:
        authoring.source_options(user)
    assert error.value.status_code == 503
