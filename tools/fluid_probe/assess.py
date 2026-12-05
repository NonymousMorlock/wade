#!/usr/bin/env python3
"""Check experiment outputs, forcing, controls, and viscosity ordering."""
import argparse
import csv
import json
import math
from pathlib import Path
import statistics

HERE = Path(__file__).resolve().parent


def rows(root, name):
    with (root / name / "metrics.csv").open() as stream:
        return list(csv.DictReader(stream))


def oscillation(samples, key, start=.05, stop=1.):
    return statistics.pstdev(float(r[key]) for r in samples
        if r["stage"] == "experiment" and start <= float(r["time_s"]) <= stop)


def assess(root):
    suite = json.loads((root / "suite.json").read_text())
    checks = {}
    diagnostics = {}
    runs = suite["runs"]
    checks["all_cases_completed"] = not suite["failures"] and set(runs) == set(__import__("run_suite").cases())
    for name, summary in runs.items():
        samples = rows(root, name)
        config = json.loads((root / name / "config.json").read_text())
        finite = all(math.isfinite(float(value)) for r in samples
            for key, value in r.items() if key != "stage")
        checks[f"{name}:finite_contained"] = finite and summary["max_escaped_particles"] == 0
        checks[f"{name}:iteration_budget"] = (summary["max_pressure_iterations"] < 200
            and summary["max_viscosity_iterations"] < 200
            and all(int(r["divergence_iterations"]) < 200 for r in samples))
        checks[f"{name}:surface_probes"] = all(int(r["occupied_surface_bins"]) == 96 for r in samples)
        # Independent numerical quadrature verifies the substep-average shaker
        # recorded in exported samples, including its sign and start/ramp timing.
        max_drive_error = 0.
        for r in samples:
            if r["stage"] != "experiment":
                continue
            end = float(r["time_s"])
            dt = config["dt_s"]
            n = 64
            def drive(t):
                return config["acceleration_m_s2"] * (1-math.exp(-max(t, 0.)/config["ramp_s"])) * math.sin(2*math.pi*config["frequency_hz"]*t)
            expected = sum(drive(end-dt+(i+.5)*dt/n) for i in range(n))/n
            max_drive_error = max(max_drive_error, abs(expected-float(r["container_acceleration_m_s2"])))
        checks[f"{name}:drive_average"] = max_drive_error < 2e-6
        diagnostics[f"{name}:max_drive_quadrature_error_m_s2"] = max_drive_error
        diagnostics[f"{name}:early_com_std_m"] = oscillation(samples, "com_x_m")
        diagnostics[f"{name}:early_surface_mode_std_m"] = oscillation(samples, "surface_mode_m")

    for suffix in ("", "_half_dt", "_fine"):
        for mode in ("decay", "driven"):
            low, high = (f"{mode}_{label}{suffix}" for label in ("low", "high"))
            if low not in runs or high not in runs:
                continue
            ratio = runs[low]["late_mean_kinetic_energy_j"] / runs[high]["late_mean_kinetic_energy_j"]
            diagnostics[f"{mode}{suffix}:low_high_late_energy_ratio"] = ratio
            checks[f"{mode}{suffix}:viscosity_order"] = ratio > 2.
            checks[f"{mode}{suffix}:identical_settling"] = math.isclose(
                runs[low]["settled_kinetic_energy_j"], runs[high]["settled_kinetic_energy_j"], rel_tol=1e-8, abs_tol=1e-12)
    if {"decay_low", "quiet_low", "driven_low"} <= runs.keys():
        a = diagnostics["decay_low:early_com_std_m"]
        b = diagnostics["quiet_low:early_com_std_m"]
        diagnostics["seed_to_quiet_com_ratio"] = a/b
        checks["seeded_motion_above_quiet_background"] = a > 5*b
        ratio = runs["driven_low"]["late_mean_kinetic_energy_j"] / runs["decay_low"]["late_mean_kinetic_energy_j"]
        diagnostics["driven_to_decay_late_energy_ratio"] = ratio
        checks["prescribed_drive_response"] = ratio > 2.
    result = {"passed": all(checks.values()), "checks": checks, "diagnostics": diagnostics,
              "interpretation": "Feasibility checks; passing does not establish continuum convergence, capillary calibration, Faraday onset, or real-time performance."}
    (root / "assessment.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return result["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    raise SystemExit(0 if assess(parser.parse_args().results.resolve()) else 1)
