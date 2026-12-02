"""Validate resolved CD configuration before recreating any production service.

Usage: docker compose ... config --format json | python3 this-script.py
Compose itself checks env_file existence; never create production fixtures here.
"""
import json
from pathlib import Path
import re
import sys
import uuid
from urllib.parse import urlparse


def check(config, nginx_path=Path("nginx/default.conf")):
    service = config["services"]["desktop-automation"]
    mount = next(v for v in service["volumes"] if v["target"] == "/run/automation")
    secrets = Path(mount["source"])
    if mount["type"] != "bind" or not mount.get("read_only") or not secrets.is_dir():
        raise ValueError("Desktop automation requires an existing read-only private secrets bind")
    env = service["environment"]
    for key in ("DATABASE_URL", "REDIS_URL", "SECRET_KEY", "JWT_SECRET_KEY"):
        if not env.get(key):
            raise ValueError(f"Desktop automation requires {key}")
    for key in ("AUTOMATION_TENANT_ID", "AUTOMATION_DRIVER_TOOL_ID"):
        try:
            uuid.UUID(env.get(key, ""))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"Desktop automation requires valid UUID {key}") from exc
    for key in ("AUTOMATION_DRIVER_URL", "AUTOMATION_MCP_URL", "AUTOMATION_SANDBOX_URL", "AUTOMATION_COMPILER_URL"):
        value = env.get(key, "")
        if not value and key in ("AUTOMATION_SANDBOX_URL", "AUTOMATION_COMPILER_URL"):
            continue
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"Desktop automation requires valid HTTP(S) {key}")
    required = ["signing-key", "driver-token"]
    for key, filename in (("AUTOMATION_SIGNING_KEY_FILE", "signing-key"),
                          ("AUTOMATION_DRIVER_TOKEN_FILE", "driver-token"),
                          ("AUTOMATION_SANDBOX_TOKEN_FILE", "sandbox-token"),
                          ("AUTOMATION_COMPILER_TOKEN_FILE", "compiler-token")):
        enabled = filename in required or bool(env.get(key.replace("_TOKEN_FILE", "_URL")))
        # Settings.load also reads an explicitly configured compiler token without a URL.
        if filename == "compiler-token" and env.get(key):
            enabled = True
        if enabled:
            if env.get(key) != f"/run/automation/{filename}":
                raise ValueError(f"Desktop automation requires {key}=/run/automation/{filename}")
            if filename not in required:
                required.append(filename)
    # Secret contents/permissions belong to the container runtime identity.
    # The mounted image runs --check-config before any service replacement.
    # Host nginx overrides the image template in CD. Reject missing routes early.
    nginx = re.sub(r"#.*", "", nginx_path.read_text())
    for route in ("/api/automations", "/api/automation-mcp/"):
        blocks = re.findall(r"location\s+[^{}]*" + re.escape(route) + r"[^{}]*\{([^{}]*)\}", nginx)
        if not any("proxy_pass" in block and "clawith-desktop-automation:8080" in block for block in blocks):
            raise ValueError(f"Production nginx must proxy {route} to clawith-desktop-automation:8080")


if __name__ == "__main__":
    check(json.load(sys.stdin))
    print("Desktop automation deployment preflight passed")
