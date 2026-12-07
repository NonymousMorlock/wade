#!/usr/bin/env python3
"""Plot measured worker completion debt and input age around the three playback stalls."""

import argparse
from pathlib import Path

import matplotlib.pyplot as plt

from assess_worker_catchup import trial_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    fig, axes = plt.subplots(2, 3, figsize=(11, 5.5), sharex=True, sharey="row")
    for policy, label in [
        ("reset", "120 ms rebase"),
        ("covered", "Coverage-checked catch-up"),
    ]:
        rows = trial_rows(args.trial / f"music-{policy}")
        for col, event in enumerate(r for r in rows if r["injection_us"]):
            wake = event["woke_us"]
            selected = [
                r for r in rows if r["steps"] and -350000 < r["done_us"] - wake < 750000
            ]
            x = [(r["done_us"] - wake) / 1000 for r in selected]
            axes[0, col].plot(
                x,
                [max(r["done_us"] - r["deadline_us"], 0) / 1000 for r in selected],
                ".",
                label=label,
                markersize=5,
            )
            axes[1, col].plot(
                x,
                [(r["done_us"] - r["callback_us"]) / 1000 for r in selected],
                ".",
                markersize=5,
            )
            axes[0, col].set_title(
                f"Requested stall {event['injection_us'] / 1000:.0f} ms"
            )
            axes[1, col].set_xlabel("Time from wake (ms)")
    for ax in axes.flat:
        ax.set_xticks([-300, 0, 300, 600])
        ax.axvline(0, color=".6", linewidth=0.8)
        ax.grid(axis="y", alpha=0.2)
    axes[0, 0].set_ylabel("Finish past deadline (ms)")
    axes[1, 0].set_ylabel("Callback to snapshot copy (ms)")
    fig.legend(*axes[0, 0].get_legend_handles_labels(), loc="upper center", ncol=2)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    for ext in ("svg", "png"):
        fig.savefig(args.output / f"playback-recovery.{ext}", dpi=160)


if __name__ == "__main__":
    main()
