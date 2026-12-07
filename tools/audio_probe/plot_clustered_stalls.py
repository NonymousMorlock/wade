#!/usr/bin/env python3
"""Plot the age of the callback represented by the snapshot held by the Scene."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt

from assess_clustered_stalls import scene_ticks
from assess_ownership import sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("assessment", type=Path)
    parser.add_argument("output_prefix", type=Path)
    args = parser.parse_args()
    result = json.loads(args.assessment.read_text())
    fig, grid = plt.subplots(
        2, 2, sharex=True, sharey=True, figsize=(11, 6), layout="constrained"
    )
    for row, source in enumerate(("music", "microphone")):
        for policy, color in [("reset", "#236589"), ("covered", "#b44f14")]:
            for repeat in (1, 2):
                name = f"{source}-{policy}-{repeat}"
                record = result["runs"][name]
                root = args.trial / name
                if sha(root / "profile-final.log") != record["log_sha256"]:
                    raise ValueError(f"{name}: Scene trace differs from assessment")
                ticks = scene_ticks(root)
                for col, pair in enumerate(record["pairs"]):
                    x, y = [], []
                    start = pair["start_us"]
                    for a, b in zip(ticks, ticks[1:]):
                        left, right = (
                            max(a.time, start),
                            min(b.time, start + result["window_us"]),
                        )
                        if left < right:
                            x.extend([(left - start) / 1000, (right - start) / 1000])
                            y.extend(
                                [
                                    (left - a.callback) / 1000,
                                    (right - a.callback) / 1000,
                                ]
                            )
                    label = "120 ms rebase" if policy == "reset" else "250 ms catch-up"
                    grid[row, col].plot(
                        x,
                        y,
                        color=color,
                        ls="-" if repeat == 1 else "--",
                        alpha=0.9 if repeat == 1 else 0.65,
                        lw=1.3,
                        label=f"{label}, run {repeat}",
                    )
    for col, title in enumerate(
        ("138 + 138 ms, four batches apart", "138 + 213 ms, three batches apart")
    ):
        grid[0, col].set_title(title)
        grid[1, col].set_xlabel("Time from first scheduled hold (ms)")
    for row, name in enumerate(("Playback", "Loopback")):
        grid[row, 0].set_ylabel(f"{name}\nCallback age (ms)")
    for ax in grid.flat:
        ax.axhline(150, ls=":", c=".3", lw=1)
        ax.grid(axis="y", alpha=0.2)
    fig.legend(
        *grid[0, 0].get_legend_handles_labels(), loc="outside lower center", ncols=4
    )
    for ext in (".png", ".svg"):
        fig.savefig(args.output_prefix.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
