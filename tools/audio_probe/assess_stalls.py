#!/usr/bin/env python3
"""Join per-attempt timings to exact worker snapshots in accepted audio windows."""
import argparse
from bisect import bisect_left, bisect_right
import csv
import json
import math
from pathlib import Path
from statistics import median

from assess_ownership import sha, summarize


def stages(row):
    solver = row['solver_ns'] / 1e6
    cpu = row['solver_cpu_ns'] / 1e6
    released = row['release_ns'] / 1e6
    return {
        'solver': solver, 'solver_thread_cpu': cpu, 'solver_wall_minus_cpu': solver - cpu,
        'release': released, 'release_thread_cpu': row['release_cpu_ns'] / 1e6,
        'advance_remainder': (row['copy_us'] - row['advance_us']) / 1000 - solver - released,
        'input': (row['advance_us'] - row['before_us']) / 1000,
        'copy_and_stats': (row['done_us'] - row['copy_us']) / 1000,
        'transfer_preparation_since_previous': row['transfer_us'] / 1000,
        'previous_trace_write': row['previous_trace_us'] / 1000,
        'late_at_arm': max(0, row['armed_us'] - row['begin_us']) / 1000,
        'additional_wake_delay': max(0, row['woke_us'] - max(row['armed_us'], row['begin_us'])) / 1000,
    }


def distribution(values):
    seq = sorted(values)
    return {'median': median(seq), 'p95': seq[math.ceil(.95 * len(seq)) - 1], 'max': seq[-1]}


def read_trace(path):
    with path.open() as stream:
        rows = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    if not rows:
        raise ValueError('Empty batch trace')
    for i, row in enumerate(rows):
        frame, steps = row['frame'], row['steps']
        order = [row[k] for k in ('armed_us', 'woke_us', 'before_us', 'advance_us', 'copy_us', 'done_us')]
        if order != sorted(order) or row['deadline_us'] <= row['begin_us']:
            raise ValueError(f'Invalid clocks at trace row {i}')
        if steps < 0 or steps > 12 or min(row[k] for k in ('solver_ns', 'solver_cpu_ns', 'release_ns',
                                                        'release_cpu_ns', 'transfer_us', 'previous_trace_us')) < 0:
            raise ValueError(f'Invalid phase measurements at trace row {i}')
        if steps:
            if row['solver_ns'] <= 0 or stages(row)['advance_remainder'] < -.002:
                raise ValueError(f'Native stages exceed FFI duration at trace row {i}')
        elif (row['woke_us'] - row['begin_us'] <= 120000 or len(set(order[2:])) != 1 or
              any(row[k] for k in ('solver_ns', 'solver_cpu_ns', 'release_ns', 'release_cpu_ns'))):
            raise ValueError(f'Invalid rebase at trace row {i}')
        prev = rows[i-1] if i else None
        same = prev and prev['generation'] == row['generation']
        expected = (prev['frame'] if same else 0) + bool(steps)
        if frame != expected or (prev and row['armed_us'] < prev['done_us']):
            raise ValueError(f'Missing/reordered batch at trace row {i}')
    return rows


def rebase_episode(rows, index):
    # Walk back to the last deadline reached without debt from the previous
    # batch. Include the rebase itself, even when it follows an idle worker.
    start = index
    while start > 0:
        curr, prev = rows[start], rows[start - 1]
        if (prev['generation'] != curr['generation'] or not prev['steps'] or
                prev['done_us'] <= curr['begin_us'] or curr['begin_us'] != prev['deadline_us']):
            break
        start -= 1
    episode = rows[start:index + 1]
    measured = [stages(row) for row in episode]
    batches = episode[:-1]
    shift = (episode[-1]['before_us'] - episode[-1]['begin_us']) / 1000
    # Telescoping wall-time ledger from the first scheduled start to rebase.
    # Charge each batch's entire time budget against its solver stage. Negative
    # values are legitimate (early wake, or solving faster than the budget).
    balance = {
        'initial_wake_lateness': (episode[0]['woke_us'] - episode[0]['begin_us']) / 1000,
        'solver_minus_batch_budget': sum(r['solver_ns'] / 1e6 -
                                         (r['deadline_us'] - r['begin_us']) / 1000 for r in batches),
        'release': sum(r['release_ns'] / 1e6 for r in batches),
        'advance_remainder': sum(r['advance_remainder'] for r in measured[:-1]),
        'wake_to_advance': sum((r['advance_us'] - r['woke_us']) / 1000 for r in batches),
        'copy_and_stats': sum(r['copy_and_stats'] for r in measured[:-1]),
        'between_batches': sum((b['woke_us'] - a['done_us']) / 1000 for a, b in zip(episode, episode[1:])),
        'rebase_decision': (episode[-1]['before_us'] - episode[-1]['woke_us']) / 1000,
    }
    if abs(sum(balance.values()) - shift) > .002:
        raise ValueError('Phase accounting does not reconstruct the clock shift')
    return {
        'frame': rows[index]['frame'], 'woke_us': rows[index]['woke_us'],
        'clock_shift_ms': shift, 'balance_ms': balance,
        'preceding_batches': index - start,
        'peak_ms': {key: max(r[key] for r in measured) for key in measured[0]},
        'batches': episode,
    }


def add_scheduler_observations(root, episodes):
    # These are samples from outside the solver. Report the full bracketing
    # interval, including its extra time, and never apportion per-team CPU.
    path = root / 'scheduler.csv'
    if not path.exists():
        return
    with path.open() as stream:
        samples = list(csv.DictReader(stream))
    clock = [int(s['monotonic_us']) for s in samples]
    if any(b <= a for a, b in zip(clock, clock[1:])):
        raise ValueError('Non-monotonic observer timestamps')
    for event in episodes:
        start = event['batches'][0]['woke_us']
        end = event['batches'][-1]['before_us']
        left = bisect_right(clock, start) - 1
        right = bisect_left(clock, end)
        if left < 0 or right >= len(samples):
            continue
        block = samples[left:right + 1]
        a, b = block[0], block[-1]
        if (not all(row['runqueue_ns'] and row['tid'] == a['tid'] for row in block)
                or max((int(y['monotonic_us']) - int(x['monotonic_us']) for x, y in zip(block, block[1:])),
                       default=0) > 250000):
            continue
        event['observer'] = {
            'tid': int(a['tid']), 'interval_ms': (clock[right] - clock[left]) / 1000,
            'extra_before_ms': (start - clock[left]) / 1000, 'extra_after_ms': (clock[right] - end) / 1000,
            'execution_thread_cpu_ms': (int(b['cpu_ns']) - int(a['cpu_ns'])) / 1e6,
            'execution_thread_runqueue_ms': (int(b['runqueue_ns']) - int(a['runqueue_ns'])) / 1e6,
        }


def assess(root, *, archived=False):
    population = summarize(root, check_worktree=not archived)
    manifest = json.loads((root / 'manifest.json').read_text())
    result = {k: v for k, v in population.items() if k != 'windows'}
    result['windows'] = len(population['windows'])
    result['spin_count'] = manifest['environment'].get('GOMP_SPINCOUNT')
    result['window_endpoints'] = [{k: row[k] for k in ('worker_sample_us', 'worker_batch', 'worker_headroom',
                                                      'new_worker_rebases', 'new_missing_steps')}
                                  for row in population['windows']]
    if (manifest['steps'], manifest['execution'], manifest['lookbehind_us']) != (0, 0, 80000):
        raise ValueError('The stall comparison requires the retained worker settings')
    result['fixture_sha256'] = manifest['fixture_sha256']
    result['measured_source_sha256'] = manifest['source_sha256']
    result['binary_sha256'] = {Path(name).name: digest for name, digest in manifest['binary_sha256'].items()}
    if result['binary_sha256']['libwade_fluid.so'] != manifest['native_build_manifest']['bridge']['library_sha256']:
        raise ValueError('Bundled bridge differs from build manifest')
    if not manifest['environment'].get('WADE_WORKER_TRACE'):
        if (root / 'batches.csv').exists():
            raise ValueError('Unexpected tracing in control trial')
        return result
    rows = read_trace(root / 'batches.csv')
    for row in rows:
        frame = row['frame']
        if row['steps'] and row['steps'] != frame * 100 // 9 - (frame - 1) * 100 // 9:
            raise ValueError('Trace deviates from the recorded physical cadence')
    by_sample = {r['done_us']: i for i, r in enumerate(rows) if r['steps']}
    metrics = [json.loads(line.split('WADE_METRICS ', 1)[1])
               for line in (root / 'profile-final.log').read_text().splitlines() if 'WADE_METRICS ' in line]
    preceding = {b['worker_sample_us']: a for a, b in zip(metrics, metrics[1:])}
    batch_indices, rebases = [], []
    for window in population['windows']:
        previous = preceding[window['worker_sample_us']]
        left, right = (by_sample[r['worker_sample_us']] for r in (previous, window))
        if (rows[left]['generation'] != rows[right]['generation'] or
                rows[left]['frame'] != previous['worker_batch'] or rows[right]['frame'] != window['worker_batch']):
            raise ValueError('Snapshot and batch identity differ')
        active = range(left + 1, right + 1)
        batches = [i for i in active if rows[i]['steps']]
        events = [i for i in active if not rows[i]['steps']]
        if (len(batches) != window['worker_batch'] - previous['worker_batch'] or
                abs(sum(rows[i]['steps'] for i in batches) * .003 - window['simulation_advanced_s']) > 1e-8 or
                len(events) != window['new_worker_rebases']):
            raise ValueError('Trace coverage differs from physical steps or rebase counters')
        batch_indices.extend(batches)
        rebases.extend(events)
    if len(set(batch_indices)) != len(batch_indices):
        raise ValueError('Overlapping trace populations')
    data = [stages(rows[i]) for i in batch_indices]
    result.update(
        batch_samples=len(data), windows=len(population['windows']), raw_trace_sha256=sha(root / 'batches.csv'),
        profile_log_sha256=sha(root / 'profile-final.log'),
        stages_ms={key: distribution([r[key] for r in data]) for key in data[0]},
        episodes=[rebase_episode(rows, i) for i in rebases],
    )
    if (root / 'scheduler.csv').exists():
        add_scheduler_observations(root, result['episodes'])
        result['scheduler_sha256'] = sha(root / 'scheduler.csv')
    return result


def compact_reference(profiles):
    common = ('binary_sha256', 'fixture_sha256', 'measured_source_sha256')
    runs = []
    for profile in profiles:
        run = {k: v for k, v in profile.items() if k not in (*common, 'episodes', 'window_endpoints')}
        if 'episodes' in profile:
            run['clock_shifts'] = [{
                'frame': event['frame'], 'shift_ms': event['clock_shift_ms'],
                'preceding_batches': event['preceding_batches'], 'balance_ms': event['balance_ms'],
            } for event in profile['episodes']]
        runs.append(run)
    return {**{k: profiles[0][k] for k in common}, 'profiles': runs}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directories', nargs='+', type=Path)
    p.add_argument('--reference', type=Path, help='Also write compact results and common provenance')
    p.add_argument('--archived', action='store_true', help='Verify measured source archives independently of the current checkout')
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    result = [assess(root, archived=a.archived) for root in a.directories]
    for profile in result[1:]:
        if any(profile[k] != result[0][k] for k in ('binary_sha256', 'fixture_sha256', 'measured_source_sha256')):
            raise ValueError('Different binary, fixture or runtime source in stall comparison')
    a.output.write_text(json.dumps(result, indent=2) + '\n')
    if a.reference:
        a.reference.write_text(json.dumps(compact_reference(result), indent=2) + '\n')
    for profile in result:
        print(profile['path'], profile.get('batch_samples'), profile['worker_rebases'], profile['headroom_range'])
