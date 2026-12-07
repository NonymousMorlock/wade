#!/usr/bin/env python3
"""Plot paired ordinary-bridge replay timings for each experimental block."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def plot(result, output):
    trials = result['trials']
    fig, axes = plt.subplots(1, 2, sharey=True, figsize=(9, 5))
    colors = ('#166082', '#a34d1c')
    for ax, metric, title in zip(axes, ('median_ms', 'p95_ms'), ('Median batch', '95th percentile batch')):
        for busy, color in zip((False, True), colors):
            for block in (1, 2, 3, 4):
                pair = sorted((r for r in trials if r['busy'] == busy and r['block'] == block),
                              key=lambda r: r['threads'])
                if [r['threads'] for r in pair] != [2, 4]:
                    raise ValueError(f'Incomplete pair for block {block}, busy={busy}')
                ax.plot([2, 4], [r[metric] for r in pair], 'o-', color=color, alpha=.72)
        ax.axhline(1000/30, ls=':', color='#555555')
        ax.axhline(800/30, ls='--', color='#555555')
        ax.set(xticks=[2, 4], xlim=(1.6, 4.4), xlabel='Solver threads', title=title)
        ax.spines[['right', 'top']].set_visible(False)
    axes[0].set_ylabel('Solve + release + snapshot (ms)')
    axes[0].set_ylim(bottom=0)
    fig.suptitle('Solver team size on identical recorded forcing')
    handles = [Line2D([], [], color=c, marker='o') for c in colors]
    handles += [Line2D([], [], color='#555555', ls=s) for s in (':', '--')]
    fig.legend(handles, ['Idle', f'Helper on CPU {result["contender_cpu"]}', '30 Hz frame', '20% headroom'],
               loc='lower center', ncol=4, frameon=False)
    fig.tight_layout(rect=(0, .08, 1, .95))
    for ext in ('.png', '.svg'):
        fig.savefig(output.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('comparison', type=Path)
    p.add_argument('output_prefix', type=Path)
    args = p.parse_args()
    plot(json.loads(args.comparison.read_text()), args.output_prefix)
