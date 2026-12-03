"""Read-only tenant/Tool preflight, plus authenticated deployment acceptance.

Run inside the existing backend before upload, or inside the new capability after
startup. Never creates tenants, Tools, assignments or workflows. Tokens stay in RAM.
"""
import argparse
import asyncio
from datetime import timedelta
import json
import os
import sys
import urllib.error
import urllib.request
import uuid


async def check_records(fetch, tenant_id, tool_id):
    tenant = await fetch("SELECT id,is_active FROM tenants WHERE id=:id", {"id": tenant_id})
    if tenant is None:
        raise ValueError("AUTOMATION_TENANT_ID does not exist in the target database")
    if not tenant["is_active"]:
        raise ValueError("Configured automation tenant is inactive")
    tool = await fetch("SELECT tenant_id, enabled, type FROM tools WHERE id=:id", {"id": tool_id})
    if tool is None:
        raise ValueError("AUTOMATION_DRIVER_TOOL_ID is not registered in the target database")
    if not tool["enabled"] or tool["type"] != "mcp":
        raise ValueError("Configured desktop Tool must be an enabled MCP Tool")
    if tool["tenant_id"] is not None and str(tool["tenant_id"]) != str(tenant_id):
        raise ValueError("Configured desktop Tool belongs to a different tenant")


def verify_http(user, tenant_id, frontend_url="http://frontend:3000", *, opener=urllib.request.urlopen):
    from app.core.security import create_access_token
    token = create_access_token(str(user["id"]), user["role"],
                                expires_delta=timedelta(minutes=1), tenant_id=str(tenant_id))
    paths = ["/api/automations"]
    if os.getenv("AUTOMATION_SANDBOX_URL"):
        # Inventory is read-only: no VM allocation or desktop input.
        paths.append("/api/automations/desktops")
    for base, path in ((base, path) for base in ("http://127.0.0.1:8080", frontend_url) for path in paths):
        req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + token})
        try:
            with opener(req, timeout=10) as response:
                body = response.read(1024 * 1024 + 1)
                if response.status != 200 or len(body) > 1024 * 1024 or not isinstance(json.loads(body), list):
                    raise ValueError("Authenticated automation listing returned an invalid response")
        except urllib.error.HTTPError as exc:
            exc.close()
            raise ValueError("Authenticated automation listing rejected configured tenant: HTTP " + str(exc.code)) from None
        except (OSError, ValueError) as exc:
            if isinstance(exc, ValueError):
                raise
            raise ValueError("Authenticated automation listing is unreachable") from None
    compiler_url = os.getenv("AUTOMATION_COMPILER_URL")
    if compiler_url:
        try:
            # Compiler GET reports readiness without compiling or running code.
            with opener(urllib.request.Request(compiler_url), timeout=10) as response:
                body = response.read(65537)
                if response.status != 200 or len(body) > 65536:
                    raise ValueError("Configured compiler health response is invalid")
                health = json.loads(body)
                if not isinstance(health, dict) or health.get("ready") is not True or not health.get("compiler_fingerprint"):
                    raise ValueError("Configured compiler is not ready")
        except urllib.error.HTTPError as exc:
            exc.close()
            raise ValueError("Configured compiler health rejected: HTTP " + str(exc.code)) from None
        except (OSError, ValueError):
            raise ValueError("Configured compiler health is unavailable or invalid") from None
    print("Configured tenant authenticated service/proxy and provider checks passed")


async def run(tenant_id, tool_id, http, frontend_url):
    from sqlalchemy import text
    from app.database import engine
    try:
        async with engine.connect() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            async def fetch(query, params):
                return (await db.execute(text(query), params)).mappings().one_or_none()
            await check_records(fetch, tenant_id, tool_id)
            if http:
                user = (await db.execute(text("SELECT id,role FROM users WHERE tenant_id=:id AND is_active=true ORDER BY id LIMIT 1"), {"id": tenant_id})).mappings().one_or_none()
                if user is None:
                    raise ValueError("Configured tenant has no active user for authenticated acceptance")
                verify_http(user, tenant_id, frontend_url)
    finally:
        await engine.dispose()
    print("Target database tenant and desktop Tool validation passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", default=os.getenv("AUTOMATION_TENANT_ID"))
    parser.add_argument("--driver-tool-id", default=os.getenv("AUTOMATION_DRIVER_TOOL_ID"))
    parser.add_argument("--verify-http", action="store_true")
    parser.add_argument("--frontend-url", default="http://frontend:3000")
    args = parser.parse_args()
    try:
        tenant_id, tool_id = uuid.UUID(args.tenant_id or ""), uuid.UUID(args.driver_tool_id or "")
        asyncio.run(asyncio.wait_for(run(tenant_id, tool_id, args.verify_http, args.frontend_url), timeout=65))
    except ValueError as exc:
        print("Release identity check failed: " + str(exc), file=sys.stderr)
        return 1
    except Exception:
        # Database/transport errors may contain credentials; surface only the owning phase.
        print("Release identity check failed: target database or HTTP verification unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
