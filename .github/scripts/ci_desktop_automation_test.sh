#!/bin/sh
set -eu

: "${DRONE_BUILD_NUMBER:?}" "${DRONE_COMMIT:?}"
COMMIT_SHORT="$(printf '%.8s' "$DRONE_COMMIT")"
PROJECT="clawith-ci-$DRONE_BUILD_NUMBER-automation"
FRONTEND_CONTAINER="$PROJECT-frontend"
export COMPOSE_PROJECT_NAME="$PROJECT"
export CLAWITH_DOCKER_NETWORK="$PROJECT-network"
export IMAGE_TAG="ci-$DRONE_BUILD_NUMBER-$COMMIT_SHORT"
compose() { docker compose -p "$PROJECT" -f docker-compose.ci.yml --profile desktop-automation "$@"; }
cleanup() {
  STATUS=$?
  trap - EXIT
  if [ "$STATUS" -ne 0 ]; then
    compose logs --no-color --tail=250 >&2 || true
    docker logs --tail=100 "$FRONTEND_CONTAINER" >&2 2>/dev/null || true
  fi
  docker rm -f "$FRONTEND_CONTAINER" >/dev/null 2>&1 || true
  # Removes only this build's network, containers and named evidence/database volumes.
  if ! compose down -v --remove-orphans; then
    echo "Failed to remove owned CI containers/volumes for $PROJECT" >&2
    STATUS=1
  fi
  exit "$STATUS"
}
wait_healthy() {
  ID="$1"
  ATTEMPT=0
  until [ "$(docker inspect --format '{{.State.Health.Status}}' "$ID" 2>/dev/null || true)" = healthy ]; do
    ATTEMPT=$((ATTEMPT + 1))
    [ "$ATTEMPT" -lt 90 ] || return 1
    sleep 2
  done
}
main_versions() {
  compose exec -T postgres psql -U clawith -d clawith -Atc "
    SELECT 'public:' || string_agg(version_num, ',' ORDER BY version_num) FROM public.alembic_version;
    SELECT 'checkpoint:' || string_agg(v::text, ',' ORDER BY v) FROM langgraph_checkpoint.checkpoint_migrations;"
}
feature_heads() {
  compose exec -T desktop-automation python - <<'PY'
import asyncio
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from app.database import engine
from app.services.desktop_automation import migrate
config = Config()
config.set_main_option("script_location", str(Path(migrate.__file__).parent / "migrations"))
expected = set(ScriptDirectory.from_config(config).get_heads())
async def check():
    async with engine.connect() as db:
        actual = set((await db.execute(text("SELECT version_num FROM desktop_automation.alembic_version"))).scalars())
        assert actual == expected, (actual, expected)
    await engine.dispose()
asyncio.run(check())
print("independent automation migration heads verified:", sorted(expected))
PY
}
trap cleanup EXIT
trap 'exit 1' INT TERM
compose down -v --remove-orphans >/dev/null 2>&1 || true
compose up -d postgres redis
wait_healthy "$(compose ps -q postgres)"
wait_healthy "$(compose ps -q redis)"
# Main production startup applies public Alembic and checkpoint migrations first.
compose up -d backend
wait_healthy "$(compose ps -q backend)"
compose exec -T backend alembic current --check-heads
# Run deployment-policy positive/negative coverage with the shipped Python, no dev deps.
BACKEND_ID="$(compose ps -q backend)"
docker cp .github/scripts/desktop_automation_deploy_check.py "$BACKEND_ID:/tmp/desktop_automation_deploy_check.py"
docker cp .github/scripts/test_desktop_automation_deploy_check.py "$BACKEND_ID:/tmp/test_desktop_automation_deploy_check.py"
compose exec -T backend python /tmp/test_desktop_automation_deploy_check.py
[ "$(compose exec -T postgres psql -U clawith -d clawith -Atc 'SELECT count(*) > 0 FROM langgraph_checkpoint.checkpoint_migrations')" = t ]
BASELINE="$(main_versions)"
test -n "$BASELINE"
# Exercise shipped preflight before any feature schema migration.
compose run --rm -T --no-deps --entrypoint python desktop-automation - missing-tokens   < .github/scripts/ci_desktop_automation_preflight.py
compose run --rm -T --no-deps -e AUTOMATION_TENANT_ID=not-a-uuid --entrypoint python   desktop-automation - invalid-tenant < .github/scripts/ci_desktop_automation_preflight.py
[ "$(compose exec -T postgres psql -U clawith -d clawith -Atc "SELECT count(*) FROM pg_namespace WHERE nspname='desktop_automation'")" = 0 ]
[ "$(main_versions)" = "$BASELINE" ]
compose run --rm -T --no-deps desktop-automation --check-config
[ "$(compose exec -T postgres psql -U clawith -d clawith -Atc "SELECT count(*) FROM pg_namespace WHERE nspname='desktop_automation'")" = 0 ]
[ "$(main_versions)" = "$BASELINE" ]

compose up -d desktop-automation
wait_healthy "$(compose ps -q desktop-automation)"
compose exec -T desktop-automation python -c 'import json,urllib.request; assert json.load(urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=5))["ready"] is True'
feature_heads
[ "$(main_versions)" = "$BASELINE" ]
ID="$(compose ps -q desktop-automation)"
[ "$(docker inspect "$ID" --format '{{.Image}}')" = "$(docker image inspect "clawith-desktop-automation:$IMAGE_TAG" --format '{{.Id}}')" ]
[ "$(docker image inspect "clawith-desktop-automation:$IMAGE_TAG" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}')" = "$DRONE_COMMIT" ]
compose exec -T desktop-automation python - <<'PY'
from pathlib import Path
# Read the container PID namespace directly; legacy host ps lacks docker top fields.
commands = []
for path in Path("/proc").glob("[0-9]*/cmdline"):
    try:
        commands.append(path.read_bytes().replace(b"\0", b" ").decode())
    except FileNotFoundError:
        pass  # A process may exit while enumerating /proc.
assert sum("uvicorn app.services.desktop_automation.application:app" in cmd for cmd in commands) == 1, commands
assert not any("uvicorn app.main:app" in cmd for cmd in commands), commands
PY
# No host port allocation: request frontend by its build-scoped container name.
compose run -d --no-deps --name "$FRONTEND_CONTAINER" frontend >/dev/null
ATTEMPT=0
until compose exec -T backend curl -fsS "http://$FRONTEND_CONTAINER:3000/" >/dev/null 2>&1; do
  ATTEMPT=$((ATTEMPT + 1))
  [ "$ATTEMPT" -lt 30 ] || exit 1
  sleep 2
done
compose exec -T backend python - create "$FRONTEND_CONTAINER" "$DRONE_BUILD_NUMBER" < .github/scripts/ci_desktop_automation_http.py
# The release acceptance uses target DB records and an in-memory short-lived token.
compose exec -T desktop-automation python - --verify-http --frontend-url "http://$FRONTEND_CONTAINER:3000" < .github/scripts/release_identity_check.py
compose exec -T desktop-automation python -c 'from pathlib import Path; Path("/data/desktop-automation/ci-persistence").write_text("evidence survives recreation")'
# Re-running only feature migrations must not change either other version stream.
compose exec -T desktop-automation python -m app.services.desktop_automation.migrate
feature_heads
[ "$(main_versions)" = "$BASELINE" ]
compose up -d --no-deps --force-recreate desktop-automation
wait_healthy "$(compose ps -q desktop-automation)"
compose exec -T desktop-automation python -c 'import json,urllib.request; from pathlib import Path; assert json.load(urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=5))["ready"] is True; assert Path("/data/desktop-automation/ci-persistence").read_text() == "evidence survives recreation"'
feature_heads
[ "$(main_versions)" = "$BASELINE" ]
# Nginx caches the old capability IP for up to 30s; retry read-only readiness only.
ATTEMPT=0
until [ "$(compose exec -T backend curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer invalid-ci-token' "http://$FRONTEND_CONTAINER:3000/api/automations")" = 401 ]; do
  ATTEMPT=$((ATTEMPT + 1))
  [ "$ATTEMPT" -lt 30 ] || exit 1
  sleep 2
done
compose exec -T backend python - persist "$FRONTEND_CONTAINER" "$DRONE_BUILD_NUMBER" < .github/scripts/ci_desktop_automation_http.py
compose exec -T desktop-automation python - --verify-http --frontend-url "http://$FRONTEND_CONTAINER:3000" < .github/scripts/release_identity_check.py
echo "Desktop automation startup, isolated migrations, HTTP proxy/auth and recreation persistence passed"
