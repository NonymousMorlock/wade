#!/usr/bin/env python3
"""Compare measured lookbehind bounds, incomplete substeps and fresh Scene ages."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assessment", type=Path)
    parser.add_argument("prefix", type=Path)
    args = parser.parse_args()
    report = json.loads(args.assessment.read_text())
    fig, axes = plt.subplots(
        2, 2, figsize=(10, 5.2), sharex="col", layout="constrained"
    )
    for row, (source, title) in enumerate(
        [("music", "Playback"), ("microphone", "Loopback")]
    ):
        runs = sorted(
            ((name, r) for name, r in report["runs"].items() if r["source"] == source),
            key=lambda pair: (pair[1]["setting_us"], pair[0]),
        )
        left, right = axes[row]
        labels = []
        for y, (name, run) in enumerate(runs):
            label = f"{run['setting_us'] / 1000:g} ms · {run['duration_s']} s"
            if sum(r["setting_us"] == run["setting_us"] for _, r in runs) > 1:
                label += f" · run {name.rsplit('-', 1)[-1]}"
            labels.append(label)
            minimum = run["observed_full_coverage_range_us"][0] / 1000
            setting = run["setting_us"] / 1000
            age = run["fresh_callback_age_us"]["p95"] / 1000
            misses = run["partial_steps"] + run["empty_steps"]
            left.plot([minimum, setting], [y, y], color=".7")
            left.plot(
                minimum,
                y,
                "D",
                color="#1f6785",
                label="Observed minimum" if y == 0 else None,
            )
            left.plot(
                setting,
                y,
                "|",
                color="black",
                ms=14,
                label="Applied setting" if y == 0 else None,
            )
            right.barh(y, age, height=0.45, color="#316d85")
            right.text(age + 1, y, f"{age:.1f}", va="center")
            left.text(
                1.015, y, str(misses), transform=left.get_yaxis_transform(), va="center"
            )
        left.set_yticks(range(len(labels)), labels)
        right.set_yticks(range(len(labels)), [])
        for ax in (left, right):
            ax.set_ylim(len(labels) - 0.5, -0.5)
            ax.grid(axis="x", alpha=0.2)
            ax.set_axisbelow(True)
        left.set_ylabel(title)
        ideal = report["ideal_native_check"][source]["minimum_for_all_phases_us"] / 1000
        left.axvline(ideal, color="#a34a15", ls="--", label="Ideal all-phase minimum")
    axes[0, 0].set_title("Lookbehind for complete substeps")
    axes[0, 0].text(1.015, 1.01, "Missed", transform=axes[0, 0].transAxes, fontsize=9)
    axes[0, 1].set_title("Callback age at fresh Scene updates (p95)")
    axes[1, 0].set_xlabel("Lookbehind (ms)")
    axes[1, 1].set_xlabel("Native receipt to Scene (ms)")
    axes[0, 1].set_xlim(
        0,
        max(r["fresh_callback_age_us"]["p95"] for r in report["runs"].values()) / 1000
        + 14,
    )
    fig.legend(
        *axes[0, 0].get_legend_handles_labels(), loc="outside lower center", ncols=3
    )
    for ext in (".png", ".svg"):
        fig.savefig(args.prefix.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
