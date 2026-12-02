# Database migration bootstrap

Alembic owns the application schema. `initial_schema` creates the current ORM
metadata for an empty database; later historical migrations must therefore
accept their already-present target schema. A successful health endpoint alone
does not establish that migrations or the runtime are ready.

`f065_feishu_group_target` adds nullable UUID `delivery_target_id` columns to
`agent_schedules` and `agent_triggers`. It adds missing columns, preserves matching
existing columns, and rejects incompatible types or nullability before any DDL.
Its revision and parent remain unchanged. Databases that already applied this
revision require no new migration. Downgrade removes only columns that exist.

Verify the positive, partial and incompatible schema cases with
`tests/test_feishu_group_target_migration.py`. Deployment verification must also
run the complete migration chain on an empty PostgreSQL database and exercise
the `f065` downgrade/upgrade path. Never stamp a failed migration as successful
or allow startup to continue past a migration failure.

## CI PostgreSQL on the legacy runner

The CentOS 7 runner (kernel 3.10, Docker 24.0.6) rejects operations used by the
current `postgres:15-alpine` image under Docker's default seccomp profile. The
failure occurs during `initdb`, before Alembic runs; it must not be treated as a
schema migration failure. On runner 115, default-profile initialization reproduced
`Operation not permitted` for `postmaster.pid` and WAL files, while the same image
with `seccomp=unconfined` initialized and passed transactional SQL writes.

`docker-compose.ci.yml` therefore disables seccomp only for the disposable CI
PostgreSQL service shared by migration, fresh-deployment, and upgrade tests. This
relaxes syscall filtering for that test database; it does not change host-wide
Docker policy or production Compose. Remove the workaround after upgrading the
runner runtime/security profile and verifying that the same image initializes
under the default profile. Verification must include the full Drone CI path; the
container initialization and SQL probes alone do not establish migration success.
