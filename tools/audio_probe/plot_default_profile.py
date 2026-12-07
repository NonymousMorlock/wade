#!/usr/bin/env python3
"""Plot worker headroom, deadline debt and clock shifts in steady Flutter windows."""
import argparse
from itertools import accumulate
import json
from pathlib import Path

import matplotlib.pyplot as plt


def plot(result, output):
    fig, grid = plt.subplots(3, 2, sharex=True, sharey='row', figsize=(10, 7),
                             constrained_layout=True)
    for col, (name, title) in enumerate((('music', 'File playback'), ('microphone', 'Loopback capture'))):
        data = result['profiles'][name]
        rows = data['windows']
        times = list(accumulate(r['seconds'] for r in rows))
        top, middle, bottom = grid[:, col]
        top.set_title(title)
        top.step([0, *times], [100 * rows[0]['headroom'], *[100*r['headroom'] for r in rows]],
                 where='pre', color='#25698c')
        top.axhline(20, label='20% target', color='#555555', ls='--', lw=1)
        middle.step([0, *times], [data['debt_before_ms'], *[r['cumulative_peak_debt_ms'] for r in rows]],
                    where='post', label='Maximum since reset', color='#aa521e')
        middle.plot(times, [r['sampled_peak_debt_ms'] for r in rows], '.-', color='#25698c',
                    label='Window maximum seen by Scene')
        middle.axhline(1000/30, ls=':', color='#555555', lw=1, label='One frame')
        for t, r in zip(times, rows):
            bounds = r['clock_shift_bounds_ms']
            if bounds is None:
                bottom.plot(t, 0, 'x', color='#777777')
            elif r['rebases']:
                mid = sum(bounds)/2
                bottom.vlines(t, 0, mid, color='#aa521e')
                bottom.errorbar(t, mid, yerr=[[mid-bounds[0]], [bounds[1]-mid]], fmt='o', ms=4,
                                capsize=3, color='#aa521e')
            else:
                bottom.plot(t, 0, '.', ms=3, color='#25698c')
        bottom.set_xlabel('Steady wall time (s)')
        for ax in (top, middle, bottom):
            ax.grid(axis='y', alpha=.2)
            ax.spines[['right', 'top']].set_visible(False)
    grid[0, 0].set_ylabel('Worker headroom (%)')
    grid[1, 0].set_ylabel('Deadline debt (ms)')
    grid[2, 0].set_ylabel('Clock shift per window (ms)')
    grid[0, 0].legend(frameon=False, loc='best', fontsize=8)
    grid[1, 0].legend(frameon=False, loc='best', fontsize=8)
    fig.suptitle('Ordinary four-thread solver in Flutter · 30 Hz, 80 ms lookbehind')
    for ext in ('.png', '.svg'):
        fig.savefig(output.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('assessment', type=Path)
    p.add_argument('output_prefix', type=Path)
    a = p.parse_args()
    plot(json.loads(a.assessment.read_text()), a.output_prefix)
