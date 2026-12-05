#!/usr/bin/env python3
"""Plot measured runtime budgets and profile changes; requires plot-requirements.txt."""
import argparse
import csv
import json
from pathlib import Path
import statistics

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent


def plot(screen, physics, sustained):
    dest = sustained / "plots"
    dest.mkdir(exist_ok=True)
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    runs = json.loads((screen / "results.json").read_text())["runs"]
    s = json.loads((sustained / "sustained/summary.json").read_text())
    runs["selected_sustained"] = s
    groups = [[f"strict_t{n}_r{rep}" for rep in (1, 2)] for n in (1, 2, 4, 8)]
    groups += [[name] for name in ("dt3_t4", "relaxed_t4", "coarser_t4", "selected_sustained")]
    labels = ["1 thread", "2 threads", "4 threads", "8 threads", "3 ms dt", "0.1%\ntolerance", "504\nparticles", "Selected: 3 ms\n0.05% P / 0.1% D\nfive minutes"]
    colors = ["#8998a8"]*4+["#b38b42", "#187aa0", "#779345", "#144c68"]
    fig, axes = plt.subplots(1, 2, figsize=(13, 5), layout="constrained")
    for ax, key, threshold, ylabel in (
            (axes[0], "experiment_capacity_including_bookkeeping", 1.25, "Simulated / compute time"),
            (axes[1], "frame_compute_p95_ms", 1000/30*.8, "95th percentile frame work (ms)")):
        values = [statistics.mean(runs[name][key] for name in group) for group in groups]
        ax.bar(range(len(groups)), values, color=colors)
        for i, group in enumerate(groups):
            ax.scatter([i]*len(group), [runs[name][key] for name in group], s=18, color="#26323c", zorder=3)
        ax.axhline(threshold, color="#ad3264", linestyle="--", label="20% headroom target")
        ax.set_xticks(range(len(labels)), labels, rotation=25, ha="right")
        ax.set_ylabel(ylabel)
        ax.grid(axis="y", alpha=.2)
        ax.legend(frameon=False, fontsize=9)
    fig.suptitle("Runtime screening: 935 particles, 2 ms, 0.01% unless labelled\nFour threads for quality variants; dots are separate runs")
    fig.savefig(dest / "candidates.png", dpi=160)
    plt.close(fig)

    windows = s["runtime_windows"]
    t = [w["time_s"] for w in windows]
    fig, axes = plt.subplots(3, 1, figsize=(12, 9), layout="constrained", sharex=True)
    durations = [t[0]]+[b-a for a, b in zip(t, t[1:])]
    axes[0].plot(t, [w["compute_ms"]/dt for w, dt in zip(windows, durations)], color="#187aa0", linewidth=1)
    axes[0].axhline(800, linestyle="--", color="#ad3264", label="20% headroom limit")
    axes[0].set_ylabel("Compute per simulated second (ms)")
    axes[0].set_ylim(bottom=0)
    axes[0].legend(frameon=False)
    axes[1].plot(t, [w["max_lateness_ms"] for w in windows], color="#b38b42", linewidth=1)
    axes[1].axhline(1000/30, linestyle="--", color="#ad3264", label="One display frame")
    axes[1].set_ylabel("Maximum deadline debt (ms)")
    axes[1].legend(frameon=False)
    axes[2].plot(t, [w["resident_mib"] for w in windows], color="#779345")
    axes[2].set_ylabel("Resident memory (MiB)")
    axes[2].set_xlabel("Experiment time (s), paced against a monotonic wall clock")
    for ax in axes:
        ax.grid(alpha=.2)
    fig.suptitle("Five-minute 3D fluid run, including 30 Hz native snapshot copies\n"
        f"{s['particles']} particles · {s['dt_s']*1000:g} ms · float SIMD · four threads · "
        f"{s['pressure_error_percent']:g}% pressure / {s['divergence_error_percent']:g}% divergence")
    fig.savefig(dest / "sustained.png", dpi=160)
    plt.close(fig)

    old = json.loads((HERE / "reference_results.json").read_text())["runs"]
    new = json.loads((physics / "suite.json").read_text())["runs"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5), layout="constrained")
    for ax, mode in zip(axes, ("decay", "driven")):
        for label, color in (("low", "#1668ba"), ("high", "#ad3264")):
            for source, style, caption in ((old, "o--", "double reference"), (new, "s-", "runtime profile")):
                names = [f"{mode}_{label}{suffix}" for suffix in ("", "_half_dt", "_fine")]
                ax.semilogy(range(3), [source[n]["late_mean_kinetic_energy_j"]/source[n]["fluid_mass_kg"] for n in names],
                            style, color=color, alpha=.9, label=f"{label} viscosity: {caption}")
        ax.set_xticks(range(3), ["Base, 935", "Finer dt, 935", "Finer particles, 2415"])
        ax.set_title(mode.capitalize())
        ax.set_ylabel("Mean late specific kinetic energy (J/kg)")
        ax.grid(alpha=.2)
        ax.legend(fontsize=8, frameon=False)
    old_dt = " / ".join(f"{old['driven_low'+suffix]['dt_s']*1000:g}" for suffix in ("", "_half_dt", "_fine"))
    new_dt = " / ".join(f"{new['driven_low'+suffix]['dt_s']*1000:g}" for suffix in ("", "_half_dt", "_fine"))
    fig.suptitle("Runtime quality tradeoff: viscosity ordering remains; residual energy changes\n"
        f"Reference timesteps: {old_dt} ms; runtime timesteps: {new_dt} ms")
    fig.savefig(dest / "physics-comparison.png", dpi=160)
    plt.close(fig)
    print(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screen", type=Path)
    parser.add_argument("physics", type=Path)
    parser.add_argument("sustained", type=Path)
    args = parser.parse_args()
    plot(args.screen.resolve(), args.physics.resolve(), args.sustained.resolve())
