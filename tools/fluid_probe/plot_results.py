#!/usr/bin/env python3
"""Plot solver measurements and actual particle snapshots (requires matplotlib)."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

COLORS = {"low": "#1668ba", "medium": "#ca7900", "high": "#ad3264"}


def data(root, name):
    with (root / name / "metrics.csv").open() as stream:
        return [r for r in csv.DictReader(stream) if r["stage"] == "experiment"]


def plot(root):
    suite = json.loads((root / "suite.json").read_text())["runs"]
    dest = root / "plots"
    dest.mkdir(exist_ok=True)
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), layout="constrained")
    for col, mode in enumerate(("decay", "driven")):
        for label, color in COLORS.items():
            name = f"{mode}_{label}"
            if name not in suite:
                continue
            rows = data(root, name)
            t = [float(r["time_s"]) for r in rows]
            nu = suite[name]["nu_m2_s"]
            axes[0, col].semilogy(t, [float(r["kinetic_energy_j"]) for r in rows],
                                 color=color, label=f"ν = {nu:g} m²/s")
            axes[1, col].plot(t, [1000*float(r["surface_mode_m"]) for r in rows], color=color)
            quiet = f"quiet_{label}"
            if quiet in suite:
                background = data(root, quiet)
                qt = [float(r["time_s"]) for r in background]
                axes[0, col].semilogy(qt, [float(r["kinetic_energy_j"]) for r in background],
                    color=color, alpha=.45, linestyle=":", label=f"quiet, ν = {nu:g}")
                axes[1, col].plot(qt, [1000*float(r["surface_mode_m"]) for r in background],
                    color=color, alpha=.45, linestyle=":")
        axes[0, col].set_title("Free decay after impulse" if mode == "decay" else "Vertical shaker: 6 Hz, 6 m/s²")
        axes[0, col].set_ylabel("Kinetic energy (J)")
        axes[0, col].legend(frameon=False, fontsize=8)
        axes[1, col].set_ylabel("First surface mode estimate (mm)")
        axes[1, col].set_xlabel("Time after common settling stage (s)")
        for row in (0, 1):
            axes[row, col].grid(alpha=.2)
    fig.suptitle("Wade: 3D particle fluid — viscosity changes the solver response")
    for extension in ("png", "svg"):
        fig.savefig(dest / f"viscosity.{extension}", dpi=160)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(11, 4), layout="constrained")
    for ax, mode in zip(axes, ("decay", "driven")):
        for label, color in (("low", COLORS["low"]), ("high", COLORS["high"])):
            vals = []
            for suffix in ("", "_half_dt", "_fine"):
                s = suite.get(f"{mode}_{label}{suffix}")
                vals.append(s["late_mean_kinetic_energy_j"] / s["fluid_mass_kg"] if s else np.nan)
            ax.semilogy(range(3), vals, "o-", label=label, color=color)
        ax.set_xticks(range(3), ("base", "half timestep", "finer particles\n+ half timestep"))
        ax.set_ylabel("Mean late specific kinetic energy (J/kg)")
        ax.set_title(mode.capitalize())
        ax.grid(alpha=.2)
        ax.legend(frameon=False, title="Viscosity")
    fig.suptitle("Numerical refinement: viscosity response across resolutions")
    fig.savefig(dest / "refinement.png", dpi=160)
    plt.close(fig)

    # Particle positions come directly from the solver; no invented liquid mesh.
    low = root / "driven_low" / "particles.csv"
    high = root / "driven_high" / "particles.csv"
    if low.exists() and high.exists() and {"driven_low", "driven_high"} <= suite.keys():
        def snapshots(path):
            result = {}
            with path.open() as stream:
                for r in csv.DictReader(stream):
                    result.setdefault(float(r["time_s"]), []).append(
                        tuple(float(r[k]) for k in ("x_m", "z_m", "y_m", "speed_m_s")))
            return result
        frames = [snapshots(low), snapshots(high)]
        rows = [r for r in data(root, "driven_low") if float(r["time_s"]) >= 1.5]
        peak = float(max(rows, key=lambda r: float(r["kinetic_energy_j"]))["time_s"])
        t = min(frames[0], key=lambda s: abs(s-peak))
        fig = plt.figure(figsize=(12, 5), layout="constrained")
        for index, (label, frame) in enumerate(zip(("low", "high"), frames)):
            ax = fig.add_subplot(1, 2, index+1, projection="3d")
            a = np.array(frame[min(frame, key=lambda s: abs(s-t))])
            points = ax.scatter(a[:, 0], a[:, 1], a[:, 2], c=a[:, 3], s=5,
                                cmap="viridis", vmin=0, vmax=.3, alpha=.7)
            ax.set(xlim=(-.12, .12), ylim=(-.08, .08), zlim=(0, .14),
                   xlabel="x (m)", ylabel="z (m)", zlabel="height (m)",
                   title=f"ν = {suite['driven_'+label]['nu_m2_s']:g} m²/s")
            ax.set_box_aspect((.24, .16, .14))
            ax.view_init(elev=25, azim=-55)
        fig.colorbar(points, ax=fig.axes, shrink=.65, label="Speed (m/s)")
        fig.suptitle(f"Solver particles at t = {t:.2f} s (same shaker and initial state)")
        fig.savefig(dest / "particles.png", dpi=170)
        plt.close(fig)
    print(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    plot(parser.parse_args().results.resolve())
