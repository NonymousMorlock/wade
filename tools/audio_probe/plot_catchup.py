#!/usr/bin/env python3
"""Compare skipped input with deadline debt around the largest expiry cluster."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib.pyplot as plt


def plot(root):
    profiles = json.loads((root / 'comparison.json').read_text())['profiles']
    fig, grid = plt.subplots(2, 2, figsize=(10, 7), constrained_layout=True)
    colors = ['#73567d', '#17716b', '#c15d24']
    labels = ['120 ms reset', 'Retain', '250 ms cap']
    for col, (name, title) in enumerate(
        (('music', 'File playback trace'), ('microphone', 'Loopback trace'))
    ):
        data = profiles[name]
        upper, lower = grid[:, col]
        upper.set_title(title)
        worst = max(data['retain']['episodes'], key=lambda e: e['skipped_us'])
        for i, policy in enumerate(('reset', 'retain', 'cap250')):
            skipped = data[policy]['skipped_us'] / 1e6
            upper.bar(i, skipped, color=colors[i], width=0.63)
            upper.annotate(
                f'{skipped:.3f}', (i, skipped), xytext=(0, 3), textcoords='offset points', ha='center'
            )
            with (root / name / policy / 'batches.csv').open() as stream:
                rows = [
                    r
                    for r in csv.DictReader(stream)
                    if worst['first_frame'] - 3 <= int(r['frame']) <= worst['last_frame'] + 10
                ]
            lower.plot(
                [int(r['frame']) for r in rows],
                [int(r['finish_debt_us']) / 1000 for r in rows],
                color=colors[i],
                ls=('-', '--', ':')[i],
                lw=1.6,
                label=labels[i],
            )
        upper.set_xticks(range(len(labels)), labels)
        upper.set_ylim(0, 6.25)
        lower.set_xlabel('Physical batch in expiry cluster')
        lower.set_ylim(bottom=0)
        lower.legend(frameon=False, fontsize=8)
        for ax in (upper, lower):
            ax.grid(axis='y', alpha=0.2)
            ax.spines[['top', 'right']].set_visible(False)
    grid[0, 0].set_ylabel('Input skipped in full replay (s)')
    grid[1, 0].set_ylabel('Batch finish debt (ms)')
    fig.suptitle('Catch-up with recorded batch costs and the native audio history')
    for ext in ('.png', '.svg'):
        fig.savefig(root / ('policy-comparison' + ext), dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('replay', type=Path)
    plot(p.parse_args().replay)
