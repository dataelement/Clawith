#!/bin/sh
# Validate private configuration before touching the feature schema.
set -eu
if [ "$#" -gt 0 ] && { [ "$#" -ne 1 ] || [ "$1" != "--check-config" ]; }; then
  echo "Usage: desktop-automation-entrypoint.sh [--check-config]" >&2
  exit 2
fi

python - <<'PY'
import uuid
from urllib.parse import urlparse

from app.services.desktop_automation.settings import Settings

config = Settings.load()
uuid.UUID(config.tenant_id)
uuid.UUID(config.driver_tool_id)
urls = [config.driver_url, config.public_mcp_url]
urls.extend(value for value in (config.sandbox_url, config.compiler_url) if value)
for value in urls:
    if urlparse(value).scheme not in {"http", "https"} or not urlparse(value).hostname:
        raise RuntimeError("Desktop automation requires valid HTTP(S) provider URLs")
if not config.driver_token or not config.signing_key:
    raise RuntimeError("Desktop automation token and signing key must not be empty")
if config.sandbox_url and not config.sandbox_token:
    raise RuntimeError("Configured Windows sandbox requires a nonempty token")
if config.compiler_url and not config.compiler_token:
    raise RuntimeError("Configured compiler requires a nonempty token")
config.evidence_dir.mkdir(parents=True, exist_ok=True)
PY

# CD uses the exact image/mount/security context without migrating or starting it.
if [ "${1:-}" = "--check-config" ]; then
  exit 0
fi

# The feature owns its independent Alembic stream; never run the main entrypoint.
python -m app.services.desktop_automation.migrate
exec uvicorn app.services.desktop_automation.application:app --host 0.0.0.0 --port 8080 --workers 1
