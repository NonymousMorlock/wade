#!/usr/bin/env python3
"""Plot the scheduling screen and sustained app evidence without scoring frames."""
import argparse
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def finite(values):
    result = np.array(values, dtype=float)
    if not result.size or not np.isfinite(result).all():
        raise ValueError('Empty or nonfinite plot population')
    return result


def save(fig, root, name):
    for extension in ['png', 'svg']:
        fig.savefig(root / f'{name}.{extension}', dpi=160)
    plt.close(fig)


def plot(root):
    out = root / 'plots'
    out.mkdir(exist_ok=True)
    plt.style.use('dark_background')
    screen = [json.loads((root / folder / 'summary.json').read_text())
              for folder in ['screen-1', 'screen-2', 'selected-bridge']]
    names = ['default-33ms', 'passive-33ms', 'soft-33ms', 'default-6ms', 'soft-6ms']
    labels = ['33 ms\ndefault', '33 ms\npassive', '33 ms\nsoft release',
              '6 ms\ndefault', '6 ms\nsoft release']
    fig, axes = plt.subplots(1, 2, figsize=(12, 4), constrained_layout=True)
    for number, group in enumerate(screen[:2]):
        for case in group['cases']:
            i = names.index(case['case'])
            axes[0].plot(i + (number - .5) * .12, case['cpu_percent'], 'o',
                         color=['#5bd3ed', '#ffca72'][number])
            axes[1].plot(i + (number - .5) * .12, case['capacity_from_work'], 'o',
                         color=['#5bd3ed', '#ffca72'][number])
    selected = screen[2]['cases'][0]
    axes[0].axhline(selected['cpu_percent'], color='#c89afa', ls=':', label='Final bridge, headless 6 ms')
    axes[1].axhline(selected['capacity_from_work'], color='#c89afa', ls=':')
    for axis in axes:
        axis.set_xticks(range(len(labels)), labels, fontsize=8)
        axis.grid(alpha=.2)
    axes[0].set(ylabel='Process CPU % (100% = one logical CPU)', ylim=(0, 450))
    axes[0].legend(fontsize=8)
    axes[1].set(ylabel='Simulated time / measured batch work', ylim=(0, 2.2))
    fig.suptitle('Headless screen: same 12 s physical experiment and final particle bytes\n'
                 'Cyan: first order; amber: reverse repeat (passive not repeated). Excludes Flutter.')
    save(fig, out, 'scheduling-screen')

    summary = json.loads((root / 'profile/profile-summary.json').read_text())
    fig, axes = plt.subplots(5, 2, figsize=(13, 13), sharex='col', constrained_layout=True)
    for column, (kind, source) in enumerate(summary['sources'].items()):
        rows = source['windows']
        if source['longest_steady_epoch_seconds'] < 300:
            raise ValueError(f'Not a five-minute {kind} population')
        t = np.cumsum(finite([r['seconds'] for r in rows]))
        def values(field):
            return finite([r[field] for r in rows])
        axes[0, column].plot(t, values('scene_fps'), label='Scene ticks/s')
        axes[0, column].plot(t, values('snapshot_hz'), label='Distinct snapshots/s', alpha=.7)
        axes[0, column].set(ylim=(20, 32), ylabel='Hz', title=f'{kind}: {len(rows)} windows / {t[-1]:.2f} s')
        axes[1, column].plot(t, values('input_bin_age_estimate_p95_ms'), label='Estimated source bin → Scene')
        axes[1, column].plot(t, values('native_delivery_to_scene_p95_ms'), label='Native hook receipt → Scene')
        axes[1, column].set(ylabel='Window p95 (ms)', ylim=(0, max(160, values('input_bin_age_estimate_p95_ms').max() * 1.1)))
        headroom = values('worker_headroom') * 100
        axes[2, column].bar(t, headroom, width=7, color=['#5bd3ed' if v >= 20 else '#ffca72' for v in headroom], label='All-batch worker headroom')
        axes[2, column].axhline(20, color='#ff8585', ls='--', label='20% work-budget target')
        axes[2, column].set(ylabel='% of physical-time budget', ylim=(min(0, headroom.min() - 5), max(60, headroom.max() + 5)))
        axes[3, column].plot(t, values('worker_p95_ms'), label='Last-observed 6 ms batch p95')
        axes[3, column].plot(t, values('ui_p95_ms'), label='Flutter UI p95')
        axes[3, column].plot(t, values('raster_p95_ms'), label='Flutter raster p95')
        axes[3, column].plot(t, values('debt_max_ms'), label='Sampled maximum worker debt', alpha=.7)
        axes[3, column].set(ylabel='ms', ylim=(0, max(40, values('debt_max_ms').max() * 1.1)))
        axes[4, column].bar(t - 1.5, values('missing_drive_delta'), width=3, label='New uncovered steps')
        axes[4, column].bar(t + 1.5, values('worker_rebases_delta'), width=3, label='New worker clock rebases')
        axes[4, column].set(ylabel='Count/window', xlabel='Complete steady window time (s)', ylim=(0, max(1, values('missing_drive_delta').max() * 1.2, values('worker_rebases_delta').max() * 1.2)))
        for axis in axes[:, column]:
            axis.grid(alpha=.2)
            axis.legend(fontsize=7, loc='upper left')
    fig.suptitle('6 ms worker batches / 60 ms lookbehind / OpenMP release between calls\n'
                 '1280×720 · 935 particles · unchanged 3 ms physics and 2 Hz envelope · excludes hardware/fluid/display response')
    save(fig, out, 'scheduling-profile')

    process = [json.loads(line) for line in (root / 'profile/process.jsonl').read_text().splitlines()]
    if not process:
        raise ValueError('No process samples')
    t0 = process[0]['monotonic_s']
    fig, axes = plt.subplots(2, 1, figsize=(11, 6), sharex=True, constrained_layout=True)
    for kind, color in [(None, '#999999'), ('music', '#5bd3ed'), ('microphone', '#c89afa')]:
        rows = [r for r in process if r['source'] == kind]
        if not rows:
            continue
        times = finite([r['monotonic_s'] - t0 for r in rows])
        axes[0].plot(times, finite([r['rss_kib'] / 1024 for r in rows]), '.', color=color, markersize=2, label=kind or 'Before audio')
        valid = [r for r in rows if r['cpu_percent'] is not None]
        if valid:
            axes[1].plot([r['monotonic_s'] - t0 for r in valid], finite([r['cpu_percent'] for r in valid]), '.', color=color, markersize=2)
    axes[0].set(ylabel='Process RSS (MiB)')
    axes[0].legend()
    axes[1].set(ylabel='Process CPU % (100% = one CPU)', xlabel='Wall time since monitor start (s)', ylim=(0, max(450, max(r['cpu_percent'] or 0 for r in process) * 1.1)))
    for axis in axes:
        axis.grid(alpha=.2)
    fig.suptitle('One-second whole-app observations, including EOF/paused tails; gaps remain unmeasured\n'
                 'Source labels follow the latest native report. RSS samples alone do not prove leak freedom.')
    save(fig, out, 'scheduling-process')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    plot(p.parse_args().output)
