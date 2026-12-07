#!/usr/bin/env python3
"""Plot capture cadence, tap cost and worker-read coverage from the measured runs."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt


def plot(result, prefix):
    fig, axes = plt.subplots(2, 2, figsize=(9.2, 5.6), layout="constrained")
    rows = sorted(
        result["runs"].values(), key=lambda r: (-r["duration_s"], -r["packet_frames"])
    )
    labels = [f"{r['packet_frames']:,} frames\n{r['duration_s']} s" for r in rows]
    metrics = [
        (
            "Packet interval, p95 (ms)",
            [r["packets"]["interval_us"]["p95"] / 1000 for r in rows],
        ),
        ("Tap time per second (ms)", [r["packets"]["tap_ms_per_second"] for r in rows]),
        (
            "Lookbehind required for full coverage (ms)",
            [
                r["all_post_warmup_reads"]["full_coverage_range_us"][0] / 1000
                for r in rows
            ],
        ),
        (
            "Receipt to fresh Scene update, p95 (ms)",
            [r["fresh_callback_age_us"]["p95"] / 1000 for r in rows],
        ),
    ]
    for ax, (title, values) in zip(axes.flat, metrics):
        bars = ax.bar(
            labels,
            values,
            width=0.48,
            color=[
                "#526976" if r["packet_frames"] == 2048 else "#14795d" for r in rows
            ],
        )
        ax.bar_label(bars, fmt="%.2f", padding=3)
        ax.set_ylim(0, max(values) * 1.23)
        ax.set_title(title, fontsize=11)
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=0.2)
    for ext in (".png", ".svg"):
        fig.savefig(prefix.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assessment", type=Path)
    p.add_argument("prefix", type=Path)
    args = p.parse_args()
    plot(json.loads(args.assessment.read_text()), args.prefix)
