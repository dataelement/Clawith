"""Read-only capacity gate, run on the release host before the large SCP upload.

CLI: release_storage_check.py METADATA --release-dir DIR --docker-root DIR
METADATA is a JSON object of at most 4096 bytes with archive_bytes: a positive
integer, the size of
the uncompressed, shared docker-save tar (not the SCP gzip transport).

Reserve one archive for drone-scp staging in /tmp, one for the extracted tar
in DIR, and two at DockerRootDir for docker-load staging plus installed layers.
The fixed 512 MiB margin on EACH distinct filesystem covers transport/tar
overhead and small release files. Group roles by st_dev before comparing free
bytes, so shared filesystems must satisfy the aggregate requirement. No credit
is taken for existing Docker layers or files that might later be removed.
All paths must already be directories; this helper creates/removes nothing.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys


MARGIN_BYTES = 512 * 1024 * 1024
SCP_TEMP_DIR = Path("/tmp")


def archive_size(metadata):
    """Validate the metadata trust boundary, including JSON booleans/floats."""
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be a JSON object with archive_bytes")
    size = metadata.get("archive_bytes")
    if type(size) is not int or size <= 0:
        raise ValueError("archive_bytes must be a positive integer")
    return size


def check(metadata, release_dir, docker_root):
    """Return per-device diagnostics, raising ValueError if any device is short."""
    size = archive_size(metadata)
    filesystems = {}
    for role, raw_path, required in (
        ("scp_tmp", SCP_TEMP_DIR, size),
        ("release", release_dir, size),
        ("docker_load", docker_root, 2 * size),
    ):
        if not str(raw_path).strip():
            raise ValueError(f"{role} path must be an existing directory")
        path = Path(raw_path).resolve(strict=True)
        if not path.is_dir():
            raise ValueError(f"{role} path must be an existing directory: {path}")
        device = os.stat(path).st_dev
        free = shutil.disk_usage(path).free
        entry = filesystems.setdefault(device, {
            "device": device, "paths": [], "available_bytes": free,
            "required_bytes": MARGIN_BYTES,
        })
        entry["paths"].append(f"{role}={path}")
        # Use the lowest observation if concurrent writes change the free count.
        entry["available_bytes"] = min(entry["available_bytes"], free)
        entry["required_bytes"] += required
    reports = list(filesystems.values())
    shortages = [entry for entry in reports
                 if entry["available_bytes"] < entry["required_bytes"]]
    if shortages:
        raise ValueError("insufficient release storage: " + "; ".join(
            f"{', '.join(entry['paths'])}: "
            f"available_bytes={entry['available_bytes']} "
            f"required_bytes={entry['required_bytes']} "
            f"shortfall_bytes={entry['required_bytes'] - entry['available_bytes']}"
            for entry in shortages
        ))
    return reports


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("--release-dir", required=True)
    parser.add_argument("--docker-root", required=True,
                        help="host DockerRootDir from docker info --format {{.DockerRootDir}}")
    args = parser.parse_args(argv)
    try:
        with args.metadata.open("rb") as source:
            raw = source.read(4097)
        if len(raw) > 4096:
            raise ValueError("metadata must be at most 4096 bytes")
        metadata = json.loads(raw.decode("utf-8"))
        reports = check(metadata, args.release_dir, args.docker_root)
    except (OSError, ValueError) as exc:
        print(f"Release storage check failed: {exc}", file=sys.stderr)
        return 1
    for entry in reports:
        print(f"Release storage OK: {', '.join(entry['paths'])}: "
              f"available_bytes={entry['available_bytes']} "
              f"required_bytes={entry['required_bytes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
