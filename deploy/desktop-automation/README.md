# Desktop workflow capability

## Unified application deployment

`desktop-automation` is part of root `docker-compose.yml` and release
`docker-compose.cd.yml`. Run the ordinary application Compose commands; no
second Compose project is needed. The service has its own same-commit image,
one Uvicorn worker on port8080, and the shared network alias
`clawith-desktop-automation`. Host access is loopback-only on18128 by default.
The frontend waits for backend and automation health and proxies the existing
`/api/automations` and `/api/automation-mcp/` routes.

Before the first start:

1. Copy `deploy/desktop-automation/env.example` to `desktop-automation.env` beside
   the application Compose file. Fill the existing tenant UUID, raw desktop Tool
   UUID and real Cua Driver URL. Database, Redis and auth keys are supplied from
   the same Compose values as the backend, not duplicated in the feature env file.
2. Provision `secrets/desktop-automation/driver-token` and `signing-key` privately.
   For a configured Windows host also provision `sandbox-token`. For a configured
   compiler provision `compiler-token` and enable its token path in the env file.
   Files must be readable by the container runtime UID (the current image inherits
   root with all capabilities dropped), not only by the SSH deployment user.
   Preserve existing signing keys; rotating one invalidates published credentials.
3. Set `AUTOMATION_ENV_FILE` / `AUTOMATION_SECRETS_DIR` in the application `.env`
   when using different paths. The secrets directory must exist; Compose must not
   turn a missing private path into a new empty directory. Never commit these files.

For local source builds, Docker Compose2.18+ and BuildKit/buildx are required:

```sh
docker compose up -d --build
```

The service build uses the backend service as an additional build context,
so a clean build produces a matching base before the automation overlay. The
Dockerfile-specific ignore list transfers only feature source and its entrypoint,
excluding private configuration. Drone builds the overlay using the exact target
backend image and gives all three application images the same revision label.

For a release deployment, use the same `IMAGE_TAG` for all application services:

```sh
IMAGE_TAG=<verified-image-tag> docker compose -f docker-compose.cd.yml up -d
```

The service entrypoint validates required private configuration, applies only
`python -m app.services.desktop_automation.migrate`, then starts the independent
FastAPI application. A failed configuration or migration aborts startup. It never
runs the main backend entrypoint, bootstrap or Agent scheduler. The feature owns
`desktop_automation.alembic_version`; public Runtime migrations remain independent.

Evidence is retained in the Compose-owned `automation-evidence` volume. Retain
the same Compose project name when upgrading. Never use `down -v` for production
updates. Back up the feature schema, evidence volume and signing key together.
Before migrating an existing standalone deployment, stop accepting new desktop
work, confirm no recording/playback or in-flight input, retain its private config
and keys, copy its evidence into the unified project volume, and stop the old
capability before starting the new one. Do not run two capability instances against
the same feature state/desktop. The old standalone Compose file is retained for
existing installations during this explicit cutover.

## CI/CD coverage and boundary

The configured Drone pipeline is `.github/drone.yml` (the root `.drone.yml` is
only a lint/unit pipeline). CI builds the third image, starts an isolated database
and real capability image, verifies independent/idempotent migrations, checks
authenticated workflow persistence and denial cases through the frontend proxy,
and restarts the capability to verify persisted data. All generated credentials
and data are disposable and scoped to the CI build; no real desktop is contacted.

Tag releases export/upload/load all three images and recreate `backend-api`,
`backend-worker`, `desktop-automation`, and `frontend`. Missing private feature
configuration fails before service replacement. Deployment acceptance requires
both main API health, capability health and a working authenticated API route
through the frontend; an unauthorized response is expected only for the
unauthenticated deployment smoke probe. Read `deploy/RELEASE_DEPLOYMENT.md` for
server prerequisites and release behavior.

This pipeline does not provision Windows VMs, Cua Driver or the private Python
compiler provider. Configure those existing endpoints before enabling actual
recording/playback. Process health and workflow CRUD do not establish real GUI
execution or business acceptance. The compiler alone owns its Docker access;
the capability never mounts Docker/libvirt sockets or guest credentials.

Use exactly one capability replica. Check active recordings/playbacks before
updates; interrupted playback is unknown and must not be replayed automatically.
For Vite development, `AUTOMATION_DEV_URL` defaults to `http://127.0.0.1:18128`.
The owning contract and provider-specific acceptance live in
`docs/agent-notes/desktop-automation.md`.

## Persistent Windows host

The Windows host owns libvirt, writable overlays, separate NVRAM/TPM state,
leases and idle managed-save. The Runtime/capability receive no hypervisor or
Docker socket. Prepare a generalized clean Windows image with QEMU Guest Agent,
virtio drivers, the interactive Clawith account, Cua bridge and application
catalog. Keep the sealed backing image immutable while any overlay exists.
Run Sysprep in an elevated administrator session, never the System/QGA session.
The development acceptance found that System-context sealing breaks XAML shell
registration on modern Windows. Record the sealing principal and verify a fresh
clone before rollout. Set `WINDOWS_SANDBOX_TEMPLATE` to an immutable versioned
backing image path; existing overlays retain their original backing reference.
Production images need the operator's Windows licensing; the development
acceptance uses a Windows evaluation image.

Install the host package `backend/app/services/desktop_automation/sandbox_host`
and run `setup-windows-host.py` on the designated KVM host. Inspect its explicit
network, bind address, storage and quota settings before reuse on another host.
Place a pinned Python environment beside the package (FastAPI 0.115.12,
uvicorn 0.34.2, httpx 0.28.1), then start/enable
`clawith-windows-sandbox.service` after sealing the template.

Set `AUTOMATION_SANDBOX_URL` in the private feature env file and put its private
gateway token in `AUTOMATION_SECRETS_DIR/sandbox-token` for unified Compose.
The old standalone Compose uses `AUTOMATION_SANDBOX_TOKEN_PATH` instead. The separate
`AUTOMATION_MANAGED_APPLICATIONS` catalog uses installed guest-local paths.
The existing catalog remains only for explicitly pinned pre-cutover Runs.
`AUTOMATION_LEGACY_RUN_IDS` may contain only genuine already-running Run IDs;
remove each entry once the Run ends. Never use a blanket shared-desktop fallback.

Before capability replacement, inspect active/release-pending recordings,
running playback and in-flight desktop Tool receipts; do not cut over mid-input.
Retain existing keys, compiler configuration and evidence mounts. Apply only
this capability's migration head. Start/restore uses a bounded HTTP 425 response
while initialization continues; the response guarantees no input was sent.
The client may retry that response, never an uncertain write.

Back up host private state (encrypted by the operator's backup service), VM
overlays, NVRAM, TPM state and managed-save memory together. A saved desktop
releases guest CPU/RAM and retains disk/memory state; it is not deletion or a
backup. Migrating saved memory requires compatible pinned CPU/device layout.
Do not transfer a used overlay to another account.
