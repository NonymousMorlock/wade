#!/usr/bin/env python3
"""Gate sustained capacity and compare a faster profile with the physical reference."""
import argparse
import csv
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def assess(physics, sustained):
    p = json.loads((physics / "suite.json").read_text())
    a = json.loads((physics / "assessment.json").read_text())
    reference = json.loads((HERE / "reference_results.json").read_text())["runs"]
    result = json.loads((sustained / "results.json").read_text())
    s = result["runs"]["sustained"]
    config = json.loads((sustained / "sustained/config.json").read_text())
    pm = json.loads((physics / "manifest.json").read_text())["identity"]
    sm = json.loads((sustained / "manifest.json").read_text())
    checks = {
        "physics_suite_passed": a["passed"] and not p["failures"],
        "same_binary_as_physics_suite": pm["binary_sha256"] == sm["binary_sha256"],
        "same_threads_as_physics_suite": pm["threads"] == s["openmp_threads"],
        "same_physics_as_validated_driven_low": all(config.get(k) == v
            for k, v in {**pm["tank"], **pm["cases"]["driven_low"]}.items()
            if k not in ("duration_s", "snapshots")),
        "five_simulated_and_wall_minutes": s["duration_s"] >= 300 and s["experiment_wall_s"] >= 300,
        "paced_30hz_bounded_snapshot_copies": s["paced"] and s["runtime_snapshots"]
            and s["runtime_snapshot_hz"] == 30
            and s["runtime_snapshot_count"] == round(30*s["duration_s"]),
        "finite_contained_no_failures": not result["failures"] and s["max_escaped_particles"] == 0,
        "iteration_budget": all(s[key] < 200 for key in (
            "max_pressure_iterations", "max_divergence_iterations", "max_viscosity_iterations")),
        "overall_20_percent_headroom": s["experiment_capacity_including_bookkeeping"] >= 1.25,
        "p95_frame_20_percent_headroom": s["frame_compute_p95_ms"] <= .8*1000/30,
        "no_accumulated_debt": s["deadline_lateness_final_ms"] <= config["dt_s"]*1000,
        "maximum_debt_within_one_frame": s["deadline_lateness_max_ms"] <= 1000/30,
    }
    windows = s["runtime_windows"]
    previous = 0.
    normalized_work = []
    for w in windows:
        duration = w["time_s"]-previous
        if duration >= 1.-config["dt_s"]-1e-6:
            normalized_work.append(w["compute_ms"]/duration)
        previous = w["time_s"]
    checks["every_full_second_20_percent_headroom"] = len(normalized_work) >= 300 and all(
        ms <= 800 for ms in normalized_work)
    memory = [w["resident_mib"] for w in windows if w["time_s"] >= 10]
    checks["resident_growth_after_warmup_under_8mib"] = bool(memory) and max(memory)-min(memory) < 8
    diagnostics = {"max_one_second_compute_ms": max(normalized_work),
        "resident_span_after_warmup_mib": max(memory)-min(memory)}
    # These are new profile-comparison gates in addition to the existing qualitative
    # tests. A 25% energy bound is limited to low-viscosity signals above the residual
    # floor; it is not an analytical or continuum-accuracy claim.
    for suffix in ("", "_half_dt", "_fine"):
        for mode in ("decay", "driven"):
            name = f"{mode}_low{suffix}"
            relative = abs(p["runs"][name]["late_mean_kinetic_energy_j"] /
                reference[name]["late_mean_kinetic_energy_j"]-1)
            checks[f"{name}:energy_change_under_25_percent"] = relative <= .25
            diagnostics[f"{name}:relative_energy_change"] = relative
    with (sustained / "sustained/metrics.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    checks["all_exported_metrics_finite"] = all(math.isfinite(float(v))
        for r in rows for k, v in r.items() if k != "stage")
    late = [r for r in rows if r["stage"] == "experiment" and float(r["time_s"]) >= 10]
    checks["sustained_density_and_surface_coverage"] = all(
        float(r["mean_positive_density_error"]) <= .001 and int(r["occupied_surface_bins"]) == 96
        for r in late)
    diagnostics["maximum_sustained_mean_compression"] = max(float(r["mean_positive_density_error"]) for r in late)
    capacity_keys = ("physics_suite_passed", "same_binary_as_physics_suite", "same_threads_as_physics_suite",
        "same_physics_as_validated_driven_low", "five_simulated_and_wall_minutes",
        "paced_30hz_bounded_snapshot_copies", "finite_contained_no_failures", "iteration_budget",
        "overall_20_percent_headroom", "p95_frame_20_percent_headroom", "no_accumulated_debt",
        "every_full_second_20_percent_headroom", "all_exported_metrics_finite")
    out = {"passed": all(checks.values()),
        "capacity_target_passed": all(checks[k] for k in capacity_keys),
        "checks": checks, "diagnostics": diagnostics,
        "limits": "Linux synthetic-drive prototype only. Snapshot test packs and copies two preallocated native buffers; it does not measure Dart transfer, rendering, audio latency, or other devices."}
    (sustained / "assessment.json").write_text(json.dumps(out, indent=2)+"\n")
    print(json.dumps(out, indent=2))
    return out["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("physics", type=Path)
    parser.add_argument("sustained", type=Path)
    args = parser.parse_args()
    raise SystemExit(0 if assess(args.physics.resolve(), args.sustained.resolve()) else 1)
