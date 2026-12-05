#!/usr/bin/env python3
"""Collect completed, compatible experiment batches while preserving provenance."""
import argparse
import json
from pathlib import Path
import shutil

from run_suite import summarize


def merge(sources, destination):
    destination = destination.resolve()
    if destination.exists():
        raise ValueError("Destination must be new")
    prepared, provenance, seen = [], [], set()
    common = None
    for source in sources:
        source = source.resolve()
        manifest = json.loads((source / "manifest.json").read_text())
        identity = manifest["identity"]
        signature = {key: identity[key] for key in ("binary_sha256", "tank")}
        if common is not None and signature != common:
            raise ValueError("Batches must use the same binary and base configuration")
        common = signature
        suite = json.loads((source / "suite.json").read_text())
        if suite["failures"]:
            raise ValueError(f"Batch contains failed cases: {source}")
        for name in suite["runs"]:
            if name in seen:
                raise ValueError(f"Duplicate case: {name}")
            seen.add(name)
            actual = json.loads((source / name / "config.json").read_text())
            expected = {**identity["tank"], **identity["cases"][name]}
            if actual != expected:
                raise ValueError(f"Case configuration differs from manifest: {name}")
            summary = summarize(source / name)
            if summary["openmp_threads"] != identity["threads"]:
                raise ValueError(f"Thread count differs from manifest: {name}")
            prepared.append((source, name, summary))
        provenance.append({"path": str(source), "manifest": manifest,
                           "completed_cases": list(suite["runs"])})
    destination.mkdir(parents=True)
    results = {}
    for source, name, summary in prepared:
        shutil.copytree(source / name, destination / name)
        for suffix in (".json", ".log"):
            shutil.copyfile(source / (name + suffix), destination / (name + suffix))
        results[name] = summary
    (destination / "manifest.json").write_text(json.dumps({
        "common": common, "sources": provenance}, indent=2) + "\n")
    (destination / "suite.json").write_text(json.dumps({"runs": results, "failures": {}}, indent=2) + "\n")
    print(f"Collected {len(results)} completed runs into {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    merge(args.sources, args.output)
