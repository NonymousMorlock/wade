#!/usr/bin/env python3
"""Compare the slowest integrated batch and its exact physical replay."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch


def plot(results, output):
    colors = ['#b54728', '#245b79', '#367456', '#82765c', '#9d9b96']
    phases = ('p', 'd', 'v', 'other', 'tracing_and_entry')
    labels = ('Pressure', 'Divergence', 'Viscosity CG', 'Other step work', 'Between step timers')
    fig, axes = plt.subplots(1, len(results), figsize=(5 * len(results), 4.8), squeeze=False, sharey=True)
    for ax, result in zip(axes[0], results, strict=True):
        ax.set_title(f"{result['source'].capitalize()} · batch {result['worst']['frame']:,}", fontsize=11)
        for x, row in enumerate((result['worst'], result['matched_replay']['batch'])):
            base = 0
            for phase, color in zip(phases, colors, strict=True):
                amount = row[phase + '_ns'] / 1e6
                wait = (row.get(phase + '_barrier_ns', 0) + row.get(phase + '_peer_ns', 0)) / 1e6
                ax.bar(x, amount - wait, bottom=base, color=color, width=.49)
                ax.bar(x, wait, bottom=base + amount - wait, color=color, edgecolor='white',
                       linewidth=.2, hatch='////', width=.49)
                base += amount
            ax.annotate(f'{base:.1f} ms', (x, max(base, 100 / 3)), xytext=(0, 4), textcoords='offset points',
                        ha='center', fontsize=10)
        ax.set_xticks([0, 1], ['Integrated', 'Native replay'])
        ax.set_xlim(-.58, 1.58)
        ax.spines[['right', 'top']].set_visible(False)
        ax.axhline(100 / 3, color='#262626', linestyle=':', linewidth=1)
    axes[0, 0].set_ylabel('Elapsed solver time (ms)')
    peak_ns = max(max(r['worst']['solver_ns'], r['matched_replay']['batch']['solver_ns']) for r in results)
    axes[0, 0].set_ylim(0, max(peak_ns / 1e6, 100 / 3) * 1.16)
    handles = [Patch(color=color, label=label) for color, label in zip(colors, labels, strict=True)]
    handles.append(Patch(facecolor='#555555', edgecolor='white', hatch='////', label='Barrier or unfinished peer'))
    fig.legend(handles=handles, loc='lower center', ncol=3, frameon=False, fontsize=9)
    fig.suptitle('Same applied forcing, physical state and iteration counts', fontsize=13)
    fig.text(.5, .15, 'Dotted line marks the 33.33 ms worker batch budget.', ha='center', fontsize=9)
    fig.tight_layout(rect=(0, .20, 1, .95))
    for ext in ('svg', 'png'):
        fig.savefig(output.with_suffix('.' + ext), dpi=165)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('results', nargs='+', type=Path)
    p.add_argument('--output', type=Path, required=True, help='Output path without extension')
    a = p.parse_args()
    plot([json.loads(r.read_text()) for r in a.results], a.output)
