"""Run inside the built backend via stdin; no pytest/dev dependencies or driver I/O."""
import asyncio
import json
import sys
import urllib.error
import urllib.request
import uuid

from app.core.security import create_access_token
from app.database import engine
from app.models.tenant import Tenant
from app.models.user import User
from app.models.tool import Tool

TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")
USER = uuid.UUID("33333333-3333-4333-8333-333333333333")
OTHER_USER = uuid.UUID("44444444-4444-4444-8444-444444444444")
OTHER_TENANT = uuid.UUID("55555555-5555-4555-8555-555555555555")
OUTSIDER = uuid.UUID("66666666-6666-4666-8666-666666666666")
MODE, FRONTEND, BUILD = sys.argv[1:]
NAME = f"ci-{BUILD}-automation-persistence"


async def seed():
    # Only disposable project-local DB fixtures; Core inserts apply model defaults.
    async with engine.begin() as db:
        await db.execute(Tenant.__table__.insert().values(
            id=TENANT, name=f"CI automation {BUILD}", slug=f"ci-automation-{BUILD}"
        ))
        await db.execute(Tool.__table__.insert().values(
            id=uuid.UUID("22222222-2222-4222-8222-222222222222"),
            tenant_id=TENANT, name="ci-desktop-driver", display_name="CI desktop driver",
            type="mcp", enabled=True, mcp_server_url="http://127.0.0.1:9/mcp"
        ))
        await db.execute(User.__table__.insert().values(
            id=USER, tenant_id=TENANT, display_name="CI automation", role="member", is_active=True
        ))
        await db.execute(User.__table__.insert().values(
            id=OTHER_USER, tenant_id=TENANT, display_name="CI other member", role="member", is_active=True
        ))
        await db.execute(Tenant.__table__.insert().values(
            id=OTHER_TENANT, name="CI other company", slug=f"ci-other-{BUILD}"
        ))
        await db.execute(User.__table__.insert().values(
            id=OUTSIDER, tenant_id=OTHER_TENANT, display_name="CI outsider", role="member", is_active=True
        ))
    await engine.dispose()


def request(base, method="GET", body=None, token=None, suffix=""):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base}/api/automations{suffix}", method=method, headers=headers,
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


if MODE == "create":
    asyncio.run(seed())
TOKEN = create_access_token(str(USER), "member", tenant_id=str(TENANT))
# Both the service boundary and frontend proxy must enforce authentication.
for base in ("http://clawith-desktop-automation:8080", f"http://{FRONTEND}:3000"):
    for method, body in (("GET", None), ("POST", {"name": "must-not-exist"})):
        status, result = request(base, method, body)
        assert status in (401, 403), (base, method, status, result)
    status, result = request(base, token="invalid-ci-token")
    assert status in (401, 403), (base, status, result)

proxy = f"http://{FRONTEND}:3000"
if MODE == "create":
    status, created = request(proxy, "POST", {"name": NAME, "description": "CI persisted via nginx"}, TOKEN)
    assert status == 200 and created["name"] == NAME, (status, created)
    uuid.UUID(created["id"])
    update = {"name": NAME, "description": "CI updated via nginx", "revision": created["revision"], "script": created["draft"]}
    status, updated = request(proxy, "PUT", update, TOKEN, suffix=f"/{created['id']}")
    assert status == 200 and updated["revision"] == created["revision"] + 1, (status, updated)
    assert updated["description"] == update["description"], updated
    status, stale = request(proxy, "PUT", update, TOKEN, suffix=f"/{created['id']}")
    assert status == 409, (status, stale)
else:
    assert MODE == "persist", MODE
for base in (proxy, "http://clawith-desktop-automation:8080"):
    status, rows = request(base, token=TOKEN)
    assert status == 200 and isinstance(rows, list), (base, status, rows)
    matching = [row for row in rows if row["name"] == NAME]
    assert len(matching) == 1, (base, rows)
    assert matching[0]["description"] == "CI updated via nginx", matching[0]
    assert all(row["name"] != "must-not-exist" for row in rows), rows
    other_token = create_access_token(str(OTHER_USER), "member", tenant_id=str(TENANT))
    status, result = request(base, token=other_token, suffix=f"/{matching[0]['id']}")
    assert status == 404, (base, status, result)
    status, result = request(base, token=other_token)
    assert status == 200 and result == [], (base, status, result)
    outsider_token = create_access_token(str(OUTSIDER), "member", tenant_id=str(OTHER_TENANT))
    for method, body in (("GET", None), ("POST", {"name": "must-not-exist"})):
        status, result = request(base, method, body, outsider_token)
        assert status == 403, (base, method, status, result)
print(f"automation HTTP {MODE}: authenticated create/list, direct/proxy denial and persistence passed")
