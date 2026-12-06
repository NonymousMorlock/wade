#!/usr/bin/env python3
"""Reject a stale or unrecorded prebuilt Flutter solver before bundling it."""
import hashlib
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]


def check(library):
    manifest = json.loads((library.parent.parent / "build-manifest.json").read_text())["bridge"]
    for path, expected in manifest["source_sha256"].items():
        if hashlib.sha256((REPO / path).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Native source changed: {path}")
    if hashlib.sha256(library.read_bytes()).hexdigest() != manifest["library_sha256"]:
        raise ValueError("Native library differs from its build manifest")


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]))
    except (OSError, KeyError, ValueError) as error:
        sys.exit(f"{error}\nRebuild: python3 tools/fluid_probe/build.py --precision float --bridge")
