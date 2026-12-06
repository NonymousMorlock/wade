#!/usr/bin/env python3
"""Plot complete ten-second integration windows; reject missing measurements."""
import argparse
import csv
import json
from pathlib import Path


def windows(path):
    result = []
    for line in path.read_text().splitlines():
        if 'WADE_METRICS ' in line:
            row = json.loads(line.split('WADE_METRICS ', 1)[1])
            if row['frame_count'] <= 0 or any(row[key] is None for key in (
                'ui_p95_ms', 'raster_p95_ms', 'snapshot_age_p95_ms', 'transfer_p95_ms',
                'apply_p95_ms', 'worker_p95_ms', 'native_copy_p95_ms', 'debt_max_ms')):
                raise ValueError('Incomplete integration measurement window')
            result.append(row)
    if not result:
        raise ValueError('No integration measurements')
    return result


def plot(log, output, memory):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    rows = windows(log)
    times, elapsed = [], 0
    for row in rows:
        elapsed += row['seconds']
        times.append(elapsed)
    fig, axes = plt.subplots(4, 1, figsize=(11, 12), layout='constrained')
    for key, label in [('scene_fps', 'SceneView ticks'), ('snapshot_hz', 'Distinct snapshots')]:
        axes[0].plot(times, [r[key] for r in rows], marker='.', label=label)
    axes[0].axhline(30, color='black', linestyle='--', linewidth=.8, label='30 Hz target')
    axes[0].set_ylabel('Hz'); axes[0].set_ylim(25, 32)
    for key, label in [('snapshot_age_p95_ms', 'Snapshot age p95'), ('worker_p95_ms', 'Worker work p95'),
                       ('debt_max_ms', 'Observed debt max')]:
        axes[1].plot(times, [r[key] for r in rows], marker='.', label=label)
    axes[1].axhline(1000/30, color='black', linestyle='--', linewidth=.8, label='One 30 Hz period')
    axes[1].set_ylabel('ms')
    for key, label in [('ui_p95_ms', 'Flutter UI p95'), ('raster_p95_ms', 'Flutter raster p95'),
                       ('transfer_p95_ms', 'Packet transfer p95'), ('apply_p95_ms', 'Instance update p95')]:
        axes[2].plot(times, [r[key] for r in rows], marker='.', label=label)
    axes[2].set_ylabel('ms')
    if memory:
        with memory.open() as stream:
            samples = list(csv.DictReader(stream))
        if not samples:
            raise ValueError('Empty memory samples')
        axes[3].plot([float(r['elapsed_s']) for r in samples],
                     [float(r['resident_mib']) for r in samples], label='App resident memory')
        axes[3].set_ylabel('MiB')
        axes[3].set_xlabel('Seconds since memory sampling began (after warmup)')
    else:
        for key, label in [('native_copy_p95_ms', 'Native copy p95'), ('apply_p95_ms', 'Instance update p95')]:
            axes[3].plot(times, [r[key] for r in rows], label=label)
        axes[3].set_ylabel('ms')
    for axis in axes:
        axis.legend(loc='upper left', ncol=2)
        axis.grid(alpha=.2)
    for axis in axes[:3]:
        axis.set_xlabel('Seconds since first rendered frame')
    fig.suptitle('Linux fluid integration · 935 particles · profile mode · 1280 × 720\n'
                 'Ten-second windows; debt spikes retained, no audio latency claim')
    output.mkdir(parents=True, exist_ok=True)
    for extension in ('png', 'svg'):
        fig.savefig(output / f'integration.{extension}', dpi=160)
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--memory', type=Path)
    args = parser.parse_args()
    plot(args.log, args.output, args.memory)
