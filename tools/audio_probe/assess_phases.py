#!/usr/bin/env python3
"""Join native substeps to measured worker batches and their clock-rebase episodes."""
import argparse
import csv
import hashlib
import itertools
import json
import math
import struct
from pathlib import Path

from assess_stalls import assess, distribution, read_trace

PHASES = ('p', 'd', 'v', 'other')
INTERVALS = ('barrier', 'peer', 'tail')
COUNTS = ('p_iter', 'd_iter', 'v_iter')


def native_batches(path, last_frame):
    # A terminated app may be partway through a later batch. Require the
    # complete prefix through the last requested endpoint, starting at creation.
    previous_end = step = 0
    with path.open() as stream:
        rows = csv.DictReader(stream)
        for frame in range(1, last_frame + 1):
            first = next(rows, None)
            if first is None:
                raise ValueError(f'Native trace ends before frame {frame}')
            count = int(first['count'])
            if not 1 <= count <= 12:
                raise ValueError('Invalid native step count')
            block = [first, *itertools.islice(rows, count - 1)]
            if len(block) != count:
                raise ValueError('Incomplete native batch')
            iterations = hashlib.sha256()
            forcing = hashlib.sha256()
            totals = {}
            begin = int(first['start_ns'])
            for i, raw in enumerate(block):
                r = {k: int(v) for k, v in raw.items() if k != 'applied'}
                applied = float(raw['applied'])
                step += 1
                forcing.update(struct.pack('<d', applied))
                if not math.isfinite(applied) or abs(applied) > 6 or (step <= 500 and applied != 0):
                    raise ValueError(f'Invalid drive at step {step}')
                if (r['step'], r['offset'], r['count']) != (step, i, count):
                    raise ValueError('Native step sequence differs')
                if not previous_end <= r['start_ns'] < r['end_ns']:
                    raise ValueError('Overlapping or reversed native step clocks')
                previous_end = r['end_ns']
                if any(not 0 <= r[k] < 200 for k in COUNTS):
                    raise ValueError('Iteration guard failed')
                iterations.update(bytes(r[k] for k in COUNTS))
                r['other_ns'] = r['end_ns'] - r['start_ns'] - sum(r[f'{p}_ns'] for p in PHASES[:3])
                for p in PHASES:
                    wall = r[f'{p}_ns']
                    intervals = [r[f'{p}_{k}_ns'] for k in INTERVALS]
                    if (wall < 0 or r[f'{p}_regions'] < 0 or min(intervals) < 0 or
                            sum(intervals) > wall + 2000):
                        raise ValueError(f'Overlapping or invalid {p} phase accounting at {step}')
                for k, v in r.items():
                    if k.endswith(('_iter', '_regions', '_ns')) and k not in ('start_ns', 'end_ns'):
                        totals[k] = totals.get(k, 0) + v
            yield dict(frame=frame, step=step, count=count, start_ns=begin, end_ns=previous_end,
                       iteration_signature=iterations.hexdigest(), forcing_sha256=forcing.hexdigest(), **totals)


def timed(native, solver_ns):
    row = dict(native, solver_ns=solver_ns)
    row['tracing_and_entry_ns'] = solver_ns - sum(row[f'{p}_ns'] for p in PHASES)
    if row['tracing_and_entry_ns'] < 0:
        raise ValueError('Step phases exceed the measured advance')
    row['observed_wait_ns'] = sum(row[f'{p}_{k}_ns'] for p in PHASES for k in ('barrier', 'peer'))
    return row


def profile(root, replay=None):
    steady = assess(root, archived=True)
    trace = read_trace(root / 'batches.csv')
    by_sample = {r['done_us']: i for i, r in enumerate(trace) if r['steps']}
    metrics = [json.loads(line.split('WADE_METRICS ', 1)[1]) for line in
               (root / 'profile-final.log').read_text().splitlines() if 'WADE_METRICS ' in line]
    previous = {b['worker_sample_us']: a['worker_sample_us'] for a, b in zip(metrics, metrics[1:])}
    windows = steady['window_endpoints']
    worker = {}
    for window in windows:
        sample = window['worker_sample_us']
        for r in trace[by_sample[previous[sample]] + 1:by_sample[sample] + 1]:
            if r['steps']:
                worker[r['generation'], r['frame']] = r
    if len(worker) != steady['batch_samples']:
        raise ValueError('Native join population differs from audited worker population')
    generations = {g for g, _ in worker}
    if len(generations) != 1:
        raise ValueError('Expected one uninterrupted active world')
    generation, = generations
    last = max(f for _, f in worker)
    # The app can create empty worlds. Identify the world by its physical
    # first step within the worker FFI call, independently of numbering.
    first, = [r for r in trace if r['generation'] == generation and r['frame'] == 1 and r['steps']]
    matches = []
    for path in root.glob('world-*-steps.csv'):
        with path.open() as stream:
            row = next(csv.DictReader(stream), None)
        if row and first['advance_us'] * 1000 - 2000 <= int(row['start_ns']) <= (first['copy_us'] + 2) * 1000:
            matches.append(path)
    if len(matches) != 1:
        raise ValueError('Cannot identify the active physical world')
    path, = matches
    data = {}
    for native in native_batches(path, last):
        frame = native['frame']
        r = worker.get((generation, frame))
        if r is None:
            continue
        if (native['count'] != r['steps'] or native['step'] != frame * 100 // 9 or
                native['start_ns'] < (r['advance_us'] - 2) * 1000 or
                native['end_ns'] > (r['copy_us'] + 2) * 1000):
            raise ValueError(f'Native batch does not fit FFI call {frame}')
        data[frame] = timed(native, r['solver_ns'])
    worst = max(data.values(), key=lambda r: r['solver_ns'])
    same_size = [r for r in data.values() if r['count'] == worst['count']]
    episodes = []
    for e in steady['episodes']:
        # A rebase episode can inherit debt from before the first active window.
        frames = [r['frame'] for r in e['batches'] if r['steps']]
        covered = [data[f] for f in frames if f in data]
        episodes.append(dict(rebase_frame=e['frame'], shift_ms=e['clock_shift_ms'], preceding_frames=frames,
                             covered_frames=len(covered), worst=max(covered, key=lambda r: r['solver_ns'], default=None)))
    keys = ('solver_ns', 'observed_wait_ns', 'tracing_and_entry_ns', *COUNTS, *(f'{p}_ns' for p in PHASES))
    result = dict(source=steady['source'], settings=path.name.replace('-steps.csv', '.json'),
                batches=len(data), first_frame=min(data), last_frame=last, steps=sum(r['count'] for r in data.values()), windows=steady['windows'],
                headroom_range=steady['headroom_range'], windows_below_20_percent=steady['windows_below_20_percent'],
                seconds=steady['steady_wall_s'], missing_steps=steady['steady_missing_steps'],
                worker_rebases=steady['worker_rebases'], episodes=episodes, worst=worst,
                same_size_batches=len(same_size), same_size_distributions={k: distribution([r[k] for r in same_size])
                for k in keys}, steady_distributions={k: distribution([r[k] for r in data.values()]) for k in keys},
                fixture_sha256=steady['fixture_sha256'], binary_sha256=steady['binary_sha256'],
                phase_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), worker_sha256=steady['raw_trace_sha256'])
    if replay:
        result['matched_replay'] = compare_replay(result, path, replay, data)
    return result


def compare_replay(live, path, replay, data):
    last = live['last_frame']
    result = json.loads((replay / 'result.json').read_text())
    replay_steps = replay / 'world-1-steps.csv'
    snapshot_path = path.with_name(path.name.replace('-steps.csv', '-snapshots.csv'))
    if (result['phase_sha256'] != hashlib.sha256(replay_steps.read_bytes()).hexdigest() or
            result['source_sha256'][snapshot_path.name] != hashlib.sha256(snapshot_path.read_bytes()).hexdigest() or
            result['frames'] < last or result['source_sha256'][path.name] != live['phase_sha256'] or
            result['library_sha256'] != live['binary_sha256']['libwade_fluid.so'] or
            result['replay_sha256'] != hashlib.sha256((replay / 'replay.csv').read_bytes()).hexdigest()):
        raise ValueError('Replay provenance differs from the measured world or diagnostic library')
    pairs = {}
    with (replay / 'replay.csv').open() as stream:
        times = csv.DictReader(stream)
        a = native_batches(path, last)
        b = native_batches(replay_steps, last)
        for left, right, r in zip(a, b, itertools.islice(times, last), strict=True):
            if (left['step'] != right['step'] or left['iteration_signature'] != right['iteration_signature'] or
                    left['forcing_sha256'] != right['forcing_sha256'] or
                    (right['frame'], right['step']) != (int(r['frame']), int(r['step']))):
                raise ValueError('Replay forcing, iteration counts or endpoints differ')
            if right['frame'] in data:
                pairs[right['frame']] = timed(right, int(r['solver_ns']))
    # Select solely on the integrated measurement. Keep signed pairwise
    # differences and include all selected pairs, even when replay was slower.
    slow = sorted(data, key=lambda f: data[f]['solver_ns'], reverse=True)[:math.ceil(.01 * len(data))]
    totals = {k: sum(data[f][k] - pairs[f][k] for f in slow) for k in
              ('solver_ns', 'observed_wait_ns', 'tracing_and_entry_ns', *(f'{p}_ns' for p in PHASES))}
    peaks = sorted({e['worst']['frame'] for e in live['episodes'] if e['worst']})
    return dict(verified_frames=last, verified_steps=right['step'], batch=pairs[live['worst']['frame']],
                slowest_percent_pairs=len(slow), slowest_percent_delta=totals,
                episode_peak_replays=[pairs[f] for f in peaks],
                steady_distributions={k: distribution([row[k] for row in pairs.values()])
                                      for k in ('solver_ns', 'observed_wait_ns')})


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('profile', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--replay', type=Path, help='Compare the diagnostic replay through the last steady frame')
    a = p.parse_args()
    summary = profile(a.profile, a.replay)
    a.output.write_text(json.dumps(summary, indent=2) + '\n')
    print(summary['source'], summary['batches'], 'worst frame', summary['worst']['frame'],
          'solver ms', summary['worst']['solver_ns'] / 1e6)
