#!/usr/bin/env python3
"""Measure sequential runtime profiles or a paced sustained run, with provenance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import time

HERE = Path(__file__).resolve().parent


def run(args):
    dest = args.output.resolve()
    if dest.exists():
        raise ValueError("Preserve previous evidence; choose a new output directory")
    binary = args.binary.resolve()
    base = json.loads(args.config.read_text())
    base.update(runtime_snapshots=True, runtime_snapshot_hz=30., snapshots=False)
    if args.mode == "screen":
        profiles = {f"strict_t{n}_r{rep}": (n, {})
                    for rep in (1, 2) for n in (1, 2, 4, 8)}
        profiles.update({
            "dt3_t4": (4, {"dt_s": .003}),
            "relaxed_t4": (4, {"pressure_error_percent": .1, "divergence_error_percent": .1}),
            "coarser_t4": (4, {"radius_m": .008}),
        })
    elif args.mode == "sustained":
        profiles = {"sustained": (args.threads, {"duration_s": args.duration, "paced": True})}
    else:
        profiles = {"trial": (args.threads, {})}
    dest.mkdir(parents=True)
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    manifest = {"binary": str(binary), "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256((HERE / "probe.cpp").read_bytes()).hexdigest(),
            "world_source_sha256": hashlib.sha256((HERE.parent.parent / "packages/wade_fluid/native/world.h").read_bytes()).hexdigest(),
        "cpu": cpu, "platform": platform.platform(), "base": base,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "profiles": {name: {"threads": n, "overrides": overrides} for name, (n, overrides) in profiles.items()}}
    manifest["openmp_environment"] = {key: os.environ.get(key) for key in (
        "OMP_PROC_BIND", "OMP_PLACES", "OMP_WAIT_POLICY", "GOMP_SPINCOUNT")}
    if args.affinity:
        manifest["openmp_environment"].update(OMP_PROC_BIND=args.affinity, OMP_PLACES="cores")
    build_manifest = binary.parent.parent / "build-manifest.json"
    if build_manifest.exists():
        manifest["build"] = json.loads(build_manifest.read_text())
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    summaries, failures = {}, {}
    for name, (threads, overrides) in profiles.items():
        config = {**base, **overrides}
        path = dest / f"{name}.json"
        path.write_text(json.dumps(config, indent=2)+"\n")
        print(f"Starting {name}, {threads} threads", flush=True)
        env = {**os.environ, "OMP_NUM_THREADS": str(threads), "OMP_DYNAMIC": "FALSE"}
        if args.affinity:
            env.update(OMP_PROC_BIND=args.affinity, OMP_PLACES="cores")
        with (dest / f"{name}.log").open("w") as log:
            result = subprocess.run([str(binary), str(path), str(dest / name)], env=env,
                                    stdout=log, stderr=subprocess.STDOUT)
        summary_path = dest / name / "summary.json"
        if summary_path.exists():
            s = json.loads(summary_path.read_text())
            summaries[name] = s
            print(f"  capacity {s['experiment_capacity_ratio']:.3f}x; "
                  f"frame p95 {s['frame_compute_p95_ms']:.3f} ms; escaped {s['max_escaped_particles']}", flush=True)
        if result.returncode:
            failures[name] = {"exit_code": result.returncode, "log_tail": (dest / f"{name}.log").read_text()[-2000:]}
        (dest / "results.json").write_text(json.dumps({"runs": summaries, "failures": failures}, indent=2)+"\n")
    if failures:
        raise RuntimeError(f"{len(failures)} rejected profiles; see results.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=HERE / "tank.json")
    parser.add_argument("--mode", choices=("screen", "sustained", "trial"), default="screen")
    parser.add_argument("--affinity", choices=("close", "spread"))
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--duration", type=float, default=300.)
    args = parser.parse_args()
    if args.threads < 1 or args.duration <= 0:
        parser.error("threads and duration must be positive")
    run(args)
