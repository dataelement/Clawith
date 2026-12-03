"""Host-only check of the candidate Compose before large image upload.

Private configuration is resolved by Compose in memory, never sourced or logged.
Database checks execute read-only in the currently running backend image. This
script does not migrate schemas, install credentials or replace services.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from desktop_automation_deploy_check import check


def run(root, candidate, image_tag):
    compose = ["docker", "compose", "--project-directory", str(root), "--env-file", str(root / ".env"),
               "-f", str(candidate), "config", "--format", "json"]
    import os
    env = dict(os.environ, IMAGE_TAG=image_tag)
    result = subprocess.run(compose, capture_output=True, text=True, env=env, timeout=30)
    if result.returncode:
        # Compose stderr can contain interpolated secrets. Name required inputs instead.
        raise ValueError("Candidate Compose could not resolve; check .env, desktop-automation.env and required variables")
    config = json.loads(result.stdout)
    check(config, root / "nginx/default.conf")
    services = config["services"]
    feature = services["desktop-automation"]["environment"]
    for name in ("DATABASE_URL", "SECRET_KEY", "JWT_SECRET_KEY"):
        if feature.get(name) != services["backend-api"]["environment"].get(name):
            raise ValueError("Automation and backend must share " + name)
    current = subprocess.run(["docker", "ps", "--filter", "label=com.docker.compose.project=" + config["name"],
                              "--filter", "label=com.docker.compose.service=backend-api", "--format", "{{.ID}}"],
                             capture_output=True, text=True, check=True, timeout=10).stdout.split()
    if len(current) != 1:
        raise ValueError("Expected exactly one running backend-api for read-only target database preflight")
    running_env = subprocess.run(["docker", "inspect", "--format", "{{json .Config.Env}}", current[0]],
                                 capture_output=True, text=True, check=True, timeout=10)
    actual = dict(item.split("=", 1) for item in json.loads(running_env.stdout) if "=" in item)
    if actual.get("DATABASE_URL") != feature["DATABASE_URL"]:
        raise ValueError("Candidate database differs from running backend; explicit database cutover is required")
    identity = Path(__file__).with_name("release_identity_check.py").read_text()
    result = subprocess.run(["docker", "exec", "-i", current[0], "python", "-", "--tenant-id", feature["AUTOMATION_TENANT_ID"],
                             "--driver-tool-id", feature["AUTOMATION_DRIVER_TOOL_ID"]], input=identity, text=True, timeout=45)
    if result.returncode:
        raise ValueError("Target database tenant/desktop Tool check failed; no images uploaded or services replaced")
    print("Candidate configuration, proxy routes and target database identity passed before upload")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--compose", required=True, type=Path)
    parser.add_argument("--image-tag", required=True)
    args = parser.parse_args()
    try:
        run(args.root.resolve(), args.compose.resolve(), args.image_tag)
    except ValueError as exc:
        print("Release preflight failed: " + str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("Release preflight failed: required input, Docker or target database unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
