# Production release deployment

Production releases are proposed and published by GitHub Actions, while Drone
owns CI validation, artifact transfer, and production deployment.

## Release flow

1. Manually run the `Release` GitHub Actions workflow.
2. GitHub Actions calculates the next version, updates the version files, drafts
   release notes, and opens a `release/vX.Y.Z` pull request.
3. Merging that pull request creates and pushes the annotated `vX.Y.Z` tag.
4. Drone receives the tag webhook and runs the complete pipeline:
   - upload only candidate Compose/check scripts to `.release-preflight` and validate host configuration, proxy routes and real database tenant/Tool records before image builds;
   - validate the required Feishu webhook without sending a message;
   - build the previous/target backend/frontend images and same-commit desktop-automation image;
   - validate fresh-database migrations;
   - validate a fresh application deployment;
   - validate upgrading from the previous stable release;
   - validate desktop-automation migration isolation, authenticated APIs, proxying and restart persistence;
   - export and transfer the target images;
   - load the images and recreate the production application services;
   - verify the proxied API health endpoint;
   - send a Feishu notification when the release succeeds or fails.
5. GitHub Actions publishes the GitHub Release and finishes without waiting for
   Drone. Drone continues the deployment asynchronously and reports its status
   on the tagged commit.

Only tags matching `refs/tags/v*` enter the Drone release pipeline. Branch
pushes and pull requests run tests and export/validate the local image archive,
but never upload release inputs, send notifications or deploy services. The Drone
pipeline concurrency limit is1 because remote artifact names and services are
shared; this serializes all runs, including PR CI.

## Drone configuration

The repository must be trusted by Drone because the CI steps use privileged
containers and the host Docker socket.

Configure these Drone repository secrets:

| Name | Purpose |
| --- | --- |
| `PROXY` | Optional HTTP/HTTPS proxy used during clone and image builds |
| `PRIVATE_SERVER_IP` | Production server hostname or IP address |
| `sshpwd` | Password for the production deployment user |
| `FEISHU_DEPLOY_WEBHOOK` | Feishu custom bot webhook for successful deployment notifications |

The deployment currently connects as `qinrui` on port `10022` and writes
release artifacts to `/home/qinrui/clawith_new`.

GitHub Actions no longer requires the production SSH key, known-hosts entry, or
the former `CLAWITH_DEPLOY_*` production environment variables.

## Server prerequisites

The production server must provide:

- Docker with the Compose plugin and Python3 for the deployment configuration preflight;
- permission for `qinrui` to use Docker;
- `/home/qinrui/clawith_new/.env`;
- `/home/qinrui/clawith_new/nginx/default.conf`;
- the external Docker network named by
  `CLAWITH_DOCKER_NETWORK` (default: `clawith_network`);
- existing PostgreSQL, Redis, and MinIO services reachable on that network as
  `postgres`, `redis`, and `minio`;
- `/data/agent_data` for persistent agent data;
- private `desktop-automation.env` and `secrets/desktop-automation/driver-token`
  and `signing-key` (override paths via `AUTOMATION_ENV_FILE` / `AUTOMATION_SECRETS_DIR`);
- optional sandbox/compiler token files when their external providers are configured;
- the frontend nginx template must proxy `/api/automations` and `/api/automation-mcp/`
  to `clawith-desktop-automation:8080`;
- one existing running `backend-api` in the same Compose project for read-only
  target database preflight (initial installation/database cutover is an explicit
  operator action rather than silently validating a different database);
- the configured automation tenant must exist and be active and its desktop Tool must be an
  enabled MCP Tool in that tenant (or an existing global Tool). Deployment never
  creates tenants, Tools, assignments or permissions to make preflight pass.

Configure existing tenant/desktop Tool UUIDs and provider endpoints using
`deploy/desktop-automation/env.example`. Missing private configuration fails
before image builds/large uploads; mounted-container secret readability is
checked again before application services are replaced. CI credentials are never used on the
server. Evidence persists in the Compose `automation-evidence` volume. Preserve
the project name and private signing key, and back up schema/evidence/key together.
See `deploy/desktop-automation/README.md` for standalone-to-unified cutover and
external Windows/Cua/compiler requirements. These providers are not provisioned
by the application pipeline.

`ss-nodes.json` is optional. If it is absent, Drone creates a safe empty JSON
array and the application starts without the optional SS/Discord proxy. An
existing real configuration is preserved.

## Deployment behavior

Drone uploads:

- `clawith-images-new.tar` containing all three same-commit images;
- `clawith-images-new.tar.sha256`, verified before `docker load`;
- `docker-compose.cd.yml` and read-only deployment helpers;
- `image-tag.txt`.

Before the large upload, only bounded size metadata and capacity-check code are
transferred. For archive size A, reserve A in `/tmp` for SCP staging, A at the
release directory for extraction, and2A at DockerRootDir for load staging/layers,
plus512MiB on each distinct filesystem. Shared devices sum all roles. Insufficient
space fails with required/available counts before the large SCP transfer. Existing
layers are deliberately not credited; operators free space without automatic
Docker image/volume pruning.

A single `docker save` archive shares inherited backend layers instead of storing
them twice. Archive manifest checks run on PR and tag CI before transfer. Before
tag uploads, Drone verifies the canonical release directory, reports disk/inode
usage, and removes only the four exact disposable archive paths used by this
pipeline (legacy separate-image archives and the new combined archive). It never
prunes Docker images or volumes, or removes configuration/business data.

The remote deployment loads the transferred images and force-recreates only
`backend-api`, `backend-worker`, `desktop-automation`, and `frontend`. PostgreSQL,
Redis, and MinIO are not recreated. Desktop automation validates configuration
and applies its own feature migrations at startup, never the main Runtime head.
Deployment succeeds only after main API health is `ok`, capability health reports
`ready: true`, and the frontend automation route rejects an unauthenticated probe
with an authentication status rather than404/502. In addition, a read-only
acceptance helper selects one active user in the configured tenant, generates a
one-minute token in memory and requires HTTP200 workflow listings through both
the service and frontend. Tokens and workflow contents are never logged. Missing
tenants/Tools and logged-in403 responses cannot be reported as deployment success.
The readiness loops allow up to five minutes each with diagnostic logs on failure.
When a managed Windows gateway is configured, authenticated desktop inventory
GETs must also succeed through both service and frontend. A configured compiler
must return its ready/fingerprint GET response. These checks do not allocate VMs,
compile scripts, reserve desktops or submit input. Real Windows execution and
business outcomes remain separate acceptance. Provider URLs must be routable
from the capability container: do not copy another host's Docker-only bridge
address. Use an authenticated private/VPN endpoint with source restrictions;
never publish a guest desktop or compiler endpoint to the public Internet.

Drone sends the release result, tag, build link, and short commit SHA to the
configured Feishu custom bot. The success message is sent only after the health
check passes. Any failure during a tag pipeline, including build, test,
transfer, restart, or health-check failures, sends a failure message. A
notification API error fails the Drone step so the missing notification is
visible. Empty/invalid `FEISHU_DEPLOY_WEBHOOK` is rejected before image builds.
Notification payloads use JSON serialization and actual line breaks; transport
uses a10-second timeout, bounded response and Feishu integer `code: 0` validation.
There are no redirects or retries, and errors never print webhook URLs, credentials
or response bodies. PR tests mock transport and send no external messages.

If Drone fails, the GitHub tag and Release remain published for investigation.
Fix or rerun the Drone build for that tag; do not move or reuse a published
release tag.
