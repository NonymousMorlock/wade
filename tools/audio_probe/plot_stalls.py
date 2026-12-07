#!/usr/bin/env python3
"""Plot measured stages and the history of the largest steady clock shift."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt

from assess_stalls import stages


def plot(profiles, output):
    traced = [r for r in profiles if r.get('batch_samples')]
    stages_to_show = [('solver', 'Solver + guards'), ('release', 'OpenMP release'),
                      ('additional_wake_delay', 'Additional wake delay'), ('copy_and_stats', 'Snapshot + stats'),
                      ('input', 'Input preparation'), ('previous_trace_write', 'Trace recording')]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8), constrained_layout=True)
    for profile in traced:
        label = Path(profile['path']).name
        x = range(len(stages_to_show))
        axes[0].plot(x, [profile['stages_ms'][key]['p95'] for key, _ in stages_to_show], 'o-', label=label)
        axes[1].plot(x, [profile['stages_ms'][key]['max'] for key, _ in stages_to_show], 'o-', label=label)
    for ax, title in zip(axes, ['95th percentile', 'Largest observation']):
        ax.set_yscale('log')
        ax.set_ylabel('Milliseconds (log scale)')
        ax.set_title(title)
        ax.set_xticks(range(len(stages_to_show)), [v for _, v in stages_to_show], rotation=30, ha='right')
        ax.grid(axis='y', alpha=.3)
        ax.legend()
    fig.suptitle('Every completed worker batch in the accepted audio windows')
    for ext in ['png', 'svg']:
        fig.savefig(output / f'worker-stages.{ext}', dpi=160)
    plt.close(fig)
    items = [(p, e) for p in traced for e in p['episodes']]
    if not items:
        return
    profile, episode = max(items, key=lambda pair: pair[1]['clock_shift_ms'])
    rows = episode['batches']
    start = rows[0]['begin_us']
    fig, ax = plt.subplots(figsize=(10, max(3.2, .28 * len(rows) + 1.8)), constrained_layout=True)
    for i, row in enumerate(rows):
        timing = stages(row)
        base = (row['advance_us'] - start) / 1000
        if row['steps']:
            ax.barh(i, timing['solver'], left=base, color='#296da3', label='Solver + guards' if i == 0 else None)
            ax.barh(i, timing['release'], left=base + timing['solver'], color='#e8922d',
                    label='OpenMP release' if i == 0 else None)
        ax.scatter((row['begin_us'] - start) / 1000, i, marker='|', color='black', s=130,
                   label='Scheduled start' if i == 0 else None)
        ax.scatter((row['woke_us'] - start) / 1000, i, marker='x', color='#9e364c', s=32,
                   label='Actual wake' if i == 0 else None)
    ax.set_yticks(range(len(rows)), [str(r['frame']) if r['steps'] else 'Rebase' for r in rows])
    ax.invert_yaxis()
    ax.set_xlabel('Milliseconds since first scheduled start')
    ax.set_ylabel('Worker batch')
    ax.grid(axis='x', alpha=.25)
    ax.legend(loc='upper center', bbox_to_anchor=(.5, -.17), ncol=4)
    ax.set_title(f"Largest steady clock shift · {Path(profile['path']).name} · {episode['clock_shift_ms']:.1f} ms")
    for ext in ['png', 'svg']:
        fig.savefig(output / f'worst-rebase.{ext}', dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('assessment', type=Path)
    p.add_argument('output', type=Path)
    a = p.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    plot(json.loads(a.assessment.read_text()), a.output)
