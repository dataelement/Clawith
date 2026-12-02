"""Check the actual shipped entrypoint rejects invalid config before migration."""
from pathlib import Path
import subprocess
import sys

mode = sys.argv[1]
assert mode in ("missing-tokens", "invalid-tenant")
if mode == "invalid-tenant":
    tokens = Path("/tmp/automation-ci")
    tokens.mkdir(mode=0o700)
    (tokens / "signing-key").write_text("ci-disposable-signing-key")
    (tokens / "driver-token").write_text("ci-disposable-driver-token")
# A timeout is a test failure (server startup), never evidence of config rejection.
result = subprocess.run(["/bin/sh", "/app/desktop-automation-entrypoint.sh"], timeout=30)
assert result.returncode != 0, f"Entrypoint accepted {mode}"
print(f"Entrypoint rejected {mode} before migration")
