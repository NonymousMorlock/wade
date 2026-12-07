#!/usr/bin/env python3
"""Plot sustained playback windows and incomplete substeps around controls."""

import argparse
import json
from itertools import accumulate
from pathlib import Path

import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assessment", type=Path)
    parser.add_argument("prefix", type=Path)
    args = parser.parse_args()
    runs = json.loads(args.assessment.read_text())["runs"]
    fig, axes = plt.subplots(3, 1, figsize=(9, 8), layout="constrained")
    colors = {60: "#166987", 80: "#9b5019"}
    for record in runs.values():
        if not record["sustained"]:
            continue
        ms = record["setting_us"] // 1000
        windows = record["windows"]
        start = next(i for i, w in enumerate(windows) if w["phase"] == "restart") + 1
        windows = windows[start:]
        x = list(accumulate(w["seconds"] for w in windows))
        for ax, y in zip(
            axes[:2],
            [
                [w["callback_p95_ms"] for w in windows],
                [100 * w["headroom"] for w in windows],
            ],
        ):
            ax.plot(x, y, ".-", lw=1.5, color=colors[ms], label=f"{ms} ms")
    axes[0].set_ylabel("Callback age p95 (ms)")
    axes[0].set_title("Five-minute playback after restarting the track")
    axes[0].legend(ncols=2)
    axes[1].axhline(20, color=".4", ls=":", lw=1.2)
    axes[1].set_ylabel("Worker headroom (%)")
    axes[1].set_xlabel("Elapsed steady time (s)")
    phases = ["startup", "seek", "restart"]
    for i, r in enumerate(runs.values()):
        ms = r["setting_us"] // 1000
        counts = {
            w["phase"]: w["missing"] for w in r["windows"] if w["phase"] != "steady"
        }
        pos = [j + (i - 1.5) * 0.19 for j in range(3)]
        bars = axes[2].bar(
            pos,
            [counts[p] for p in phases],
            width=0.17,
            color=colors[ms],
            alpha=1 if r["sustained"] else 0.6,
            label=f"{ms} ms, {'long' if r['sustained'] else 'short'}",
        )
        axes[2].bar_label(bars, padding=1, fontsize=9)
    axes[2].set_xticks(range(3), ["Startup", "Seek +10 s", "Restart track"])
    axes[2].set_ylabel("Incomplete 3 ms steps")
    axes[2].margins(y=0.16)
    axes[2].legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncols=4)
    for ax in axes:
        ax.grid(axis="y", alpha=0.2)
        ax.set_axisbelow(True)
    for ext in (".png", ".svg"):
        fig.savefig(args.prefix.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
