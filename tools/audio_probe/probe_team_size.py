#!/usr/bin/env python3
"""Compare two and four solver threads on identical archived audio forcing."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys

from probe_member_placement import competing_load, signatures
from probe_solver_contention import physical_cpus
from check_build import check
from replay_phase_trace import replay, sha


def affinity_records(log, size, cpus):
    expected = {(i, size, cpu) for i, cpu in enumerate(cpus[:size])}
    records = [tuple(map(int, line.split()[1:])) for line in log.splitlines() if line.startswith('WADE_TEAM ')]
    if set(records) != expected:
        raise ValueError(f'Unexpected libgomp team or placement: {set(records)}')
    return len(records)


def physics(path, source, steps, size):
    signature = signatures(path, steps)
    if signature != signatures(source.with_name(source.stem + '-steps.csv'), steps):
        raise ValueError('Per-step iteration counts or applied forces changed')
    regions = 0
    peak = [0, 0, 0]
    with path.open() as stream:
        for index, row in enumerate(csv.DictReader(stream), 1):
            count = sum(int(row[p + '_regions']) for p in ('p', 'd', 'v', 'other'))
            if int(row['team_size']) != size or count <= 0 or int(row['step']) != index:
                raise ValueError(f'Missing expected team at step {index}')
            regions += count
            for i, key in enumerate(('p_iter', 'd_iter', 'v_iter')):
                peak[i] = max(peak[i], int(row[key]))
        if index != steps or max(peak) >= 200:
            raise ValueError('Physical step count or iteration guard failed')
    return dict(regions=regions, max_iterations=peak, force_and_iterations_sha256=signature)


def batch_costs(root, frames, warmup):
    with (root / 'replay.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != frames:
        raise ValueError('Incomplete timing population')
    costs = []
    for frame, row in enumerate(rows, 1):
        times = [int(row[k]) for k in ('solver_ns', 'release_ns', 'snapshot_ns')]
        if int(row['frame']) != frame or int(row['step']) != frame * 100 // 9 or min(times) < 0:
            raise ValueError(f'Invalid cadence or timing at frame {frame}')
        if frame > warmup:
            costs.append(sum(times))
    ordered = sorted(costs)
    windows = []
    for end in range(30, len(costs) + 1, 30):
        frame = end + warmup
        steps = frame * 100 // 9 - (frame - 30) * 100 // 9
        windows.append(1 - sum(costs[end-30:end]) / (steps * 3_000_000))
    return dict(measured_batches=len(costs), median_ms=median(costs)/1e6,
                p95_ms=ordered[math.ceil(.95 * len(costs))-1]/1e6, max_ms=ordered[-1]/1e6,
                over_frame_budget=sum(work * 30 > 1e9 for work in costs),
                one_second_headroom=windows)


def environment(cpus, size, diagnostic):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('OMP_', 'GOMP_'))}
    env.update(OMP_THREAD_LIMIT=str(size), OMP_PROC_BIND='close',
               OMP_PLACES=','.join('{' + str(cpu) + '}' for cpu in cpus))
    if diagnostic:
        env.update(OMP_DISPLAY_AFFINITY='true', OMP_AFFINITY_FORMAT='WADE_TEAM %n %N %A')
    return env


def compare(args):
    build = args.build.resolve()
    check(build / 'libwade_fluid.so')
    libraries = {path: sha(path.read_bytes()) for path in
                 (build / 'libwade_fluid.so', build / 'libwade_phase_probe.so')}
    cpus = physical_cpus()
    args.output.mkdir(parents=True, exist_ok=False)
    result = dict(places=cpus, contender_cpu=cpus[1], kernel=platform.release(),
                  warmup_frames=args.warmup, verified_frames=args.frames,
                  settings=str(args.settings), diagnostics=[], trials=[])
    # Each condition occurs in each ordinal position once. Each ordered pair of
    # distinct conditions occurs once as adjacent trials within a four-run block.
    conditions = [(2, False), (4, False), (2, True), (4, True)]
    schedule = [(0, 2, False), (0, 4, False)]
    for block, order in enumerate(((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1)), 1):
        schedule.extend((block, *conditions[i]) for i in order)
    for block, size, busy in schedule:
        diagnostic = block == 0
        env = environment(cpus, size, diagnostic)
        root = args.output / f'{block}-{size}-{"busy" if busy else "idle"}'
        library = build / ('libwade_phase_probe.so' if diagnostic else 'libwade_fluid.so')
        cmd = [sys.executable, __file__, str(args.settings), str(root), '--frames', str(args.frames),
               '--trial-library', str(library), '--trial-cpus', *map(str, cpus[:size])]
        if busy:
            cmd += ['--contender', str(cpus[1])]
        if diagnostic:
            cmd += ['--phases']
        log_path = root.with_suffix('.log')
        with log_path.open('x') as log:
            subprocess.run(cmd, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
        raw = json.loads((root / 'result.json').read_text())
        if raw['library_sha256'] != libraries[library]:
            raise ValueError('Measured binary changed')
        if result.setdefault('source_sha256', raw['source_sha256']) != raw['source_sha256']:
            raise ValueError('Replay inputs changed between trials')
        record = dict(threads=size, steps=raw['steps'], library_sha256=raw['library_sha256'],
                      replay_sha256=raw['replay_sha256'])
        if diagnostic:
            record.update(physics(root / 'world-1-steps.csv', args.settings, raw['steps'], size),
                          affinity_records=affinity_records(log_path.read_text(), size, cpus),
                          trace_sha256=raw['phase_sha256'])
            result['diagnostics'].append(record)
            print(f'{size} threads verified across {record["regions"]} regions', flush=True)
        else:
            record.update(batch_costs(root, args.frames, args.warmup), block=block, busy=busy,
                          helper=json.loads((root / 'helper.json').read_text()))
            result['trials'].append(record)
            print(root.name, round(record['median_ms'], 2), 'ms median', flush=True)
    (args.output / 'comparison.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('settings', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--build', type=Path, default=Path('.local/fluid_probe/flutter/lib'))
    p.add_argument('--frames', type=int, default=240)
    p.add_argument('--warmup', type=int, default=90)
    p.add_argument('--trial-library', type=Path, help=argparse.SUPPRESS)
    p.add_argument('--trial-cpus', type=int, nargs='+', help=argparse.SUPPRESS)
    p.add_argument('--contender', type=int, help=argparse.SUPPRESS)
    p.add_argument('--phases', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.trial_library:
        with competing_load(a.contender, a.trial_cpus) as helper:
            replay(a.settings, a.trial_library, a.output, a.frames, a.phases)
        (a.output / 'helper.json').write_text(json.dumps(helper) + '\n')
    else:
        if not 0 <= a.warmup <= a.frames - 30:
            p.error('Provide a nonnegative warmup followed by at least 30 measured frames')
        compare(a)
