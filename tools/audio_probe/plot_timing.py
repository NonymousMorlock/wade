#!/usr/bin/env python3
"""Plot complete native audio timing windows and raw memory observations."""
import argparse
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def plot(root):
    summary = json.loads((root/'profile-summary.json').read_text())
    out = root/'plots'
    out.mkdir(exist_ok=True)
    plt.style.use('dark_background')
    fig, axes = plt.subplots(4, 2, figsize=(13, 11), sharex='col', constrained_layout=True)
    for column, (kind, source) in enumerate(summary['sources'].items()):
        rows = source['windows']
        if not rows or source['observed_seconds'] < 300:
            raise ValueError(f'Not a five-minute {kind} population')
        t = np.cumsum([r['seconds'] for r in rows])
        def values(field):
            result = np.array([r[field] for r in rows], dtype=float)
            if not np.isfinite(result).all():
                raise ValueError(f'Empty/nonfinite {kind} {field}')
            return result
        axes[0, column].plot(t, values('scene_fps'), label='Scene ticks/s')
        axes[0, column].plot(t, values('snapshot_hz'), label='Distinct snapshots/s', alpha=.7)
        axes[0, column].set(ylim=(20, 32), ylabel='Hz', title=f'{kind}: {len(rows)} complete windows / {t[-1]:.2f} s')
        axes[1, column].plot(t, values('input_bin_age_estimate_p95_ms'), label='Estimated source-bin midpoint → Scene')
        axes[1, column].plot(t, values('native_delivery_to_scene_p95_ms'), label='Native hook receipt → Scene')
        axes[1, column].set(ylabel='Window p95 (ms)', ylim=(0, max(160, values('native_delivery_to_scene_p95_ms').max()*1.1)))
        axes[2, column].plot(t, values('worker_p95_ms'), label='Worker p95')
        axes[2, column].plot(t, values('ui_p95_ms'), label='Flutter UI p95')
        axes[2, column].plot(t, values('raster_p95_ms'), label='Flutter raster p95')
        axes[2, column].plot(t, values('debt_max_ms'), label='Maximum recovered worker debt', alpha=.7)
        axes[2, column].set(ylabel='ms', ylim=(0, max(40, values('debt_max_ms').max()*1.1)))
        axes[3, column].bar(t, values('missing_drive_delta'), width=7, label='New uncovered physics steps')
        axes[3, column].set(ylabel='3 ms steps/window', xlabel='Complete steady window time (s)', ylim=(0, max(1, values('missing_drive_delta').max()*1.2)))
        for axis in axes[:, column]:
            axis.grid(alpha=.2)
            axis.legend(fontsize=7, loc='upper left')
    fig.suptitle('Native audio → fluid → Flutter Scene, 1280×720 / 935 particles / 3 ms\n'
                 'Timing excludes device latency, the 2 Hz envelope response, fluid response and display presentation')
    for extension in ['png', 'svg']:
        fig.savefig(out/f'native-timing.{extension}', dpi=160)
    plt.close(fig)
    memory = [json.loads(l) for l in (root/'memory.jsonl').read_text().splitlines()]
    if not memory:
        raise ValueError('No memory observations')
    start = memory[0]['monotonic_s']
    fig, axis = plt.subplots(figsize=(11, 4), constrained_layout=True)
    for kind in [None, 'music', 'microphone']:
        rows = [r for r in memory if r['source'] == kind]
        if rows:
            axis.plot([r['monotonic_s']-start for r in rows], [r['rss_kib']/1024 for r in rows],
                      '.', label=kind or 'Before audio')
    axis.set(title='Partial process RSS samples, every 5 s; monitoring gap is unmeasured\n'
                   'Includes Flutter/driver/audio/solver; not a continuous five-minute memory test',
             xlabel='Wall time since monitor start (s)', ylabel='MiB', ylim=(0, max(r['rss_kib']/1024 for r in memory)*1.15))
    axis.grid(alpha=.2)
    axis.legend()
    for extension in ['png', 'svg']:
        fig.savefig(out/f'native-memory.{extension}', dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    plot(p.parse_args().output)
