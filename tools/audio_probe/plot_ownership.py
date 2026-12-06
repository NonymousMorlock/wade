#!/usr/bin/env python3
"""Plot the measured ownership screen and complete active app populations."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('root', type=Path)
    a = p.parse_args()
    data = json.loads((a.root / 'assessment.json').read_text())
    dest = a.root / 'plots'
    dest.mkdir(exist_ok=True)
    plt.rcParams.update({'font.size': 9, 'figure.dpi': 130})

    def save(fig, name):
        fig.savefig(dest / f'{name}.png', bbox_inches='tight')
        fig.savefig(dest / f'{name}.svg', bbox_inches='tight')
        plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4), layout='constrained')
    colors = {'isolate': '#1767a6', 'owner-release': '#1c8b60', 'owner-retained': '#b35030'}
    names = list(data['headless'])
    labels, positions = [], []
    x = 0
    for screen in names:
        for row in data['headless'][screen]['cases']:
            labels.append(f"{row['mode'].replace('owner-', 'own ')}\n{33.3 if row['steps'] == 0 else row['steps']*3:g} ms")
            positions.append(x)
            for ax, field in zip(axes, ['capacity_from_work', 'cpu_percent']):
                ax.bar(x, row[field], color=colors[row['mode']])
            x += 1
        x += 1
    for ax in axes:
        ax.set_xticks(positions, labels, rotation=90, fontsize=6)
        ax.grid(axis='y', alpha=.2)
    axes[0].axhline(1.25, color='black', ls='--', lw=1, label='20% work headroom')
    axes[0].set_ylabel('Simulated seconds / measured work second')
    axes[0].legend(fontsize=8)
    axes[1].set_ylabel('Process CPU (% of one logical CPU)')
    fig.suptitle('Headless screen: default spin, migrating callers, spin 10000 (groups in alphabetical order)\n9 simulated seconds each; 935 particles, 3 ms; identical final particle bytes; not an app latency test')
    save(fig, 'ownership-headless')

    profiles = data['profiles']
    if not profiles:
        raise ValueError('No app observations')
    labels = [f"{r['execution']} / {33.3 if r['steps']==0 else r['steps']*3:g} ms\n{r['source']} / {r['steady_wall_s']:.0f} s" for r in profiles]
    fig, axes = plt.subplots(2, 2, figsize=(13, 8), layout='constrained')
    for i, row in enumerate(profiles):
        windows = row['windows']
        for ax, field in [(axes[0, 0], 'worker_headroom'), (axes[0, 1], 'native_delivery_to_scene_p95_ms')]:
            values = [r[field] * (100 if field == 'worker_headroom' else 1) for r in windows]
            ax.plot([i, i], [min(values), max(values)], color='#1767a6', lw=3)
            ax.scatter([i]*len(values), values, color='#1767a6', s=12, alpha=.5)
        axes[1, 0].bar(i, row['worker_rebases'] / (row['steady_wall_s'] / 60), color='#b35030')
        axes[1, 1].bar(i, row['simulation_wall_ratio'], color='#1c8b60')
    axes[0, 0].axhline(20, color='black', ls='--', lw=1)
    axes[0, 0].set_ylabel('Worker headroom (%) / every complete window')
    axes[0, 1].axhline(100, color='black', ls=':', lw=1)
    axes[0, 1].set_ylabel('Hook-receipt to Scene / window p95 (ms)')
    axes[0, 1].set_title('Excludes hardware, envelope rise, fluid and display response')
    axes[1, 0].set_ylabel('Audio-clock rebases per steady wall minute')
    axes[1, 1].set_ylabel('Physical seconds advanced / steady wall second')
    axes[1, 1].set_ylim(.9, 1.02)
    axes[1, 1].axhline(1, color='black', ls='--', lw=1)
    for ax in axes.flat:
        ax.set_xticks(range(len(labels)), labels, rotation=60, ha='right', fontsize=7)
        ax.grid(axis='y', alpha=.2)
    fig.suptitle('Same AOT app, 80 ms lookbehind: sequential ownership/batch comparisons\nWhole active windows after 8 s simulation warmup; host activity and thermal state not controlled')
    save(fig, 'ownership-app')

    fig, axes = plt.subplots(3, 1, figsize=(13, 8), sharex=True, layout='constrained')
    offset = 0
    ticks, labels = [], []
    for row in profiles:
        values = [json.loads(l) for l in (Path(row['path']) / 'process.jsonl').read_text().splitlines()]
        if not values:
            raise ValueError('Empty process trace')
        t = [r['monotonic_s'] - values[0]['monotonic_s'] + offset for r in values]
        axes[0].plot(t, [np.nan if r['cpu_percent'] is None else r['cpu_percent'] for r in values], lw=.7)
        axes[1].plot(t, [r['rss_kib']/1024 for r in values], lw=.7)
        axes[2].plot(t, [r['threads'] for r in values], lw=.7)
        ticks.append((t[0]+t[-1])/2)
        labels.append(f"{row['execution']} / {row['steps']*3 if row['steps'] else 33.3:g} ms\n{row['source']}")
        for ax in axes:
            ax.axvspan(t[0], t[-1], color='#808080', alpha=.05)
        offset = t[-1] + 8
    for ax, label in zip(axes, ['Process CPU (%)', 'Resident memory (MiB)', 'OS threads']):
        ax.set_ylabel(label)
        ax.grid(alpha=.2)
    axes[-1].set_xticks(ticks, labels, rotation=50, ha='right')
    axes[-1].set_xlabel('Trials concatenated with 8 s gaps; each trace includes startup and cleanup')
    fig.suptitle('Regular process observations; no leak-freedom claim\nSummary statistics restrict to reports observed within the last three seconds')
    save(fig, 'ownership-process')


if __name__ == '__main__':
    main()
