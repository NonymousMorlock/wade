#!/usr/bin/env python3
"""Compare sustained catch-up windows with the archived 120 ms control."""

import argparse
from itertools import accumulate
import json
from pathlib import Path

import matplotlib.pyplot as plt

from assess_ownership import sha


def plot(result, control, output):
    fig, grid = plt.subplots(4, 2, sharex=True, sharey='row', figsize=(11, 9), layout='constrained')
    for col, (name, title) in enumerate((('music', 'File playback'), ('microphone', 'Loopback capture'))):
        data = result['profiles'][name]
        rows = data['windows']
        ref = control['profiles'][name]
        times = list(accumulate(r['seconds'] for r in rows))
        headroom, age, debt, events = grid[:, col]
        headroom.set_title(title)
        headroom.axhspan(*(100 * x for x in ref['headroom_range']), color='#b6cadd', alpha=.6,
                         label='Control window range')
        headroom.plot(times, [100 * r['headroom'] for r in rows], '.-', color='#155b84', label='Catch-up')
        headroom.axhline(20, color='#444444', ls=':', label='20% target')

        age.axhspan(*ref['delivery_age_p95_range_ms'], color='#b6cadd', alpha=.6, label='Control p95 range')
        age.plot(times, [r['delivery_max_ms'] for r in rows], '.-', color='#b45c23', label='Catch-up maximum')
        age.plot(times, [r['delivery_p95_ms'] for r in rows], '.-', color='#155b84', label='Catch-up p95')

        debt.step([0, *times], [data['debt_before_ms'], *[r['cumulative_peak_debt_ms'] for r in rows]],
                  where='post', color='#155b84', label='Catch-up peak since reset')
        debt.axhline(ref['debt_through_end_ms'], color='#444444', ls=':', label='Control peak through end')
        events.scatter(times, [r['retained_late_batches'] for r in rows], color='#155b84',
                       label='Retained batches', s=18)
        events.scatter(times, [r['rebases'] for r in rows], color='#b45c23', marker='x', label='Rebases', s=22)
        events.set_xlabel('Steady wall time (s)')
        events.yaxis.get_major_locator().set_params(integer=True)
        for ax in grid[:, col]:
            ax.grid(axis='y', alpha=.2)
            ax.spines[['right', 'top']].set_visible(False)
    for ax, label in zip(grid[:, 0], ('Worker headroom (%)', 'Callback to Scene (ms)',
                                      'Deadline debt (ms)', 'Count per window'), strict=True):
        ax.set_ylabel(label)
    for ax in grid[:, 1]:
        ax.legend(loc='center left', bbox_to_anchor=(1, .5), frameon=False, fontsize=8)
    fig.suptitle('Sustained worker catch-up under natural scheduling')
    for ext in ('.png', '.svg'):
        fig.savefig(output.with_suffix(ext), dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('assessment', type=Path)
    parser.add_argument('output_prefix', type=Path)
    args = parser.parse_args()
    control_path = Path(__file__).with_name('default_profile_reference.json')
    result = json.loads(args.assessment.read_text())
    if result['control_reference_sha256'] != sha(control_path):
        raise ValueError('Control reference differs from the assessed comparison')
    plot(result, json.loads(control_path.read_text()), args.output_prefix)
