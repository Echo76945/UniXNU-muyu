#!/usr/bin/env python3
"""Verify the exact object set used to link the package134 battery kext."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if sha256(args.archive) != manifest["archive_sha256"]:
        raise SystemExit("object archive SHA-256 does not match the manifest")

    expected = manifest["objects"]
    actual = {
        path.name: sha256(path)
        for path in args.directory.iterdir()
        if path.is_file()
    }
    if set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        raise SystemExit(f"object set mismatch: missing={missing} extra={extra}")
    wrong = [
        name for name in sorted(expected)
        if actual[name] != expected[name]
    ]
    if wrong:
        raise SystemExit(f"object SHA-256 mismatch: {wrong}")

    print(f"objects={len(expected)} archive_sha256={manifest['archive_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
