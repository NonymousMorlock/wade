#!/usr/bin/env python3
"""Run controlled viscosity comparisons sequentially, with numerical refinements."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
VISCOSITIES = {"low": 1e-6, "medium": 1e-4, "high": 1e-2}


def cases(base_dt=.002):
    result = {}
    for label, nu in VISCOSITIES.items():
        for mode in ("quiet", "decay", "driven"):
            result[f"{mode}_{label}"] = {
                "nu_m2_s": nu, "kick_m_s": 0. if mode == "quiet" else .03,
                "acceleration_m_s2": 6. if mode == "driven" else 0.,
                "snapshots": mode == "driven" and label != "medium",
            }
    for refinement, overrides in (("half_dt", {"dt_s": base_dt/2}),
                                  ("fine", {"radius_m": .005, "dt_s": .001})):
        for label in ("low", "high"):
            for mode in ("decay", "driven"):
                result[f"{mode}_{label}_{refinement}"] = {
                    **result[f"{mode}_{label}"], **overrides, "snapshots": False}
    for frequency, amplitude in ((4., 3.), (4., 6.), (8., 3.), (8., 6.)):
        result[f"sweep_f{frequency:g}_a{amplitude:g}"] = {
            "nu_m2_s": 1e-6, "frequency_hz": frequency,
            "acceleration_m_s2": amplitude, "snapshots": False}
    return result


def summarize(directory):
    summary = json.loads((directory / "summary.json").read_text())
    with (directory / "metrics.csv").open() as stream:
        rows = [r for r in csv.DictReader(stream) if r["stage"] == "experiment"]
    late = [r for r in rows if float(r["time_s"]) >= summary["duration_s"] / 2]
    for field in ("surface_mode_m", "com_x_m"):
        values = [float(r[field]) for r in late]
        mean = sum(values)/len(values)
        summary[f"late_rms_{field}"] = (sum(v*v for v in values)/len(values))**.5
        summary[f"late_std_{field}"] = (sum((v-mean)**2 for v in values)/len(values))**.5
    summary["late_mean_surface_rms_m"] = sum(float(r["surface_rms_m"]) for r in late)/len(late)
    summary["late_mean_positive_density_error"] = sum(float(r["mean_positive_density_error"]) for r in late)/len(late)
    summary["late_mean_absolute_density_error"] = sum(float(r["mean_absolute_density_error"]) for r in late)/len(late)
    return summary


def run(args):
    binary = args.binary.resolve()
    fingerprint = hashlib.sha256(binary.read_bytes()).hexdigest()
    base = json.loads(args.config.read_text())
    selected = cases(base["dt_s"])
    if args.cases:
        unknown = set(args.cases) - selected.keys()
        if unknown:
            raise ValueError(f"Unknown cases: {sorted(unknown)}")
        selected = {name: selected[name] for name in args.cases}
    dest = args.output.resolve()
    if dest.exists() and not args.resume:
        raise ValueError("Output exists; choose a fresh path or use --resume")
    dest.mkdir(parents=True, exist_ok=True)
    manifest_path = dest / "manifest.json"
    identity = {"binary_sha256": fingerprint, "threads": args.threads,
                "tank": base, "cases": selected}
    if manifest_path.exists():
        old = json.loads(manifest_path.read_text())
        previous = old["identity"]
        if any(previous[key] != identity[key] for key in ("binary_sha256", "threads", "tank")):
            raise ValueError("Resume requires exactly the same binary and configuration")
        if any(name not in selected or selected[name] != config
               for name, config in previous["cases"].items()):
            raise ValueError("Resume must include all previous cases with unchanged configuration")
        old["identity"] = identity
        manifest_path.write_text(json.dumps(old, indent=2) + "\n")
    else:
        cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")), "unknown")
        build_path = binary.parent.parent / "build-manifest.json"
        manifest_path.write_text(json.dumps({"identity": identity,
            "build": json.loads(build_path.read_text()) if build_path.exists() else None,
            "platform": platform.platform(), "cpu": cpu,
            "logical_cpus": os.cpu_count(), "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "probe_source_sha256": hashlib.sha256((HERE / "probe.cpp").read_bytes()).hexdigest(),
            "world_source_sha256": hashlib.sha256((HERE.parent.parent / "packages/wade_fluid/native/world.h").read_bytes()).hexdigest()}, indent=2) + "\n")
    env = {**os.environ, "OMP_NUM_THREADS": str(args.threads), "OMP_DYNAMIC": "FALSE"}
    summaries, failures = {}, {}
    for index, (name, overrides) in enumerate(selected.items(), 1):
        config = {**base, **overrides}
        run_dir = dest / name
        config_path = dest / f"{name}.json"
        print(f"[{index}/{len(selected)}] {name}", flush=True)
        if not (run_dir / "summary.json").exists():
            if run_dir.exists():
                raise ValueError(f"Incomplete result at {run_dir}; preserve it and use a new output directory")
            config_path.write_text(json.dumps(config, indent=2) + "\n")
            with (dest / f"{name}.log").open("w") as stream:
                result = subprocess.run([str(binary), str(config_path), str(run_dir)],
                    stdout=stream, stderr=subprocess.STDOUT, env=env)
            if result.returncode:
                failures[name] = {"exit_code": result.returncode,
                                  "log_tail": (dest / f"{name}.log").read_text()[-2000:]}
                print(f"  FAILED; see {name}.log", flush=True)
                continue
        summaries[name] = summarize(run_dir)
        s = summaries[name]
        if s["max_escaped_particles"] or s["max_pressure_iterations"] >= 200 or s["max_viscosity_iterations"] >= 200:
            failures[name] = {"reason": "Particle escape or solver iteration cap reached"}
        print(f"  {s['particles']} particles; late KE {s['late_mean_kinetic_energy_j']:.5g} J; "
              f"{s['simulation_to_wall_ratio']:.3f}x wall time; escaped {s['max_escaped_particles']}", flush=True)
        (dest / "suite.json").write_text(json.dumps({"runs": summaries, "failures": failures}, indent=2) + "\n")
    (dest / "suite.json").write_text(json.dumps({"runs": summaries, "failures": failures}, indent=2) + "\n")
    if failures:
        raise RuntimeError(f"{len(failures)} experiments failed; see suite.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=REPO / ".local/fluid_probe/double/bin/wade_fluid_probe")
    parser.add_argument("--config", type=Path, default=HERE / "tank.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--cases", nargs="+", choices=list(cases()))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    run(args)
