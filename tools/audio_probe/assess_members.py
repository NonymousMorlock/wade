#!/usr/bin/env python3
"""Measure member scheduling inside logged four-thread regions of at least 1 ms."""
import argparse
import csv
import hashlib
import itertools
import json
from pathlib import Path

from assess_phases import PHASES, profile

# Allow for clock/accounting granularity at each counter delta. Counter reads
# themselves have measured before/after bounds, including any preemption.
COUNTER_SLACK_NS = 10000
THRESHOLD_NS = 1000000


def body_times(row):
    a0, a1, b0, b1 = [row[k] for k in ('begin_before_ns', 'begin_after_ns', 'end_before_ns', 'end_after_ns')]
    if not row['dispatch_ns'] <= a0 <= a1 <= b0 <= b1 <= row['return_ns']:
        raise ValueError('Member timestamps outside region or reversed')
    cpu, queue = row['thread_cpu_ns'], row['runqueue_ns']
    if min(cpu, queue, row['voluntary'], row['involuntary'], row['barrier_ns'],
           row['cpu_begin'], row['cpu_end']) < 0 or row['tid'] <= 0 or row['barrier_ns'] > b0 - a1:
        raise ValueError('Invalid member counters')
    body = b0 - a1
    bracket = (a1 - a0) + (b1 - b0)
    # Deltas sample somewhere inside their two brackets. Intervals outside
    # the body can contribute at most the combined bracket width.
    inconsistent = cpu + queue > body + bracket + 2 * COUNTER_SLACK_NS
    running = runnable = residual = 0
    if not inconsistent:
        running = max(0, cpu - bracket - COUNTER_SLACK_NS)
        runnable = max(0, queue - bracket - COUNTER_SLACK_NS)
        residual = max(0, body - cpu - queue - 2 * COUNTER_SLACK_NS)
    unknown = body - running - runnable - residual
    if unknown < 0:
        raise ValueError('Counter ranges exceed callback body')
    return dict(cpu_lower_ns=running, queue_lower_ns=runnable, residual_lower_ns=residual,
                uncertain_ns=unknown, body_ns=body, bracket_ns=bracket, inconsistent=int(inconsistent))


def regions(path, last_step):
    previous = (0, 0)
    previous_end = 0
    with path.open() as stream:
        groups = itertools.groupby(csv.DictReader(stream), lambda r: (int(r['step']), int(r['region'])))
        for key, group in groups:
            if key[0] > last_step:
                break  # Only the requested completed prefix is assessed.
            rows = [{k: int(v) for k, v in raw.items()} for raw in group]
            if (key <= previous or min(key) <= 0 or [r['member'] for r in rows] != [0, 1, 2, 3] or
                    len({r['tid'] for r in rows}) != 4):
                raise ValueError('Missing, duplicate or reordered region/member')
            first = rows[0]
            start, end, phase = (first[k] for k in ('dispatch_ns', 'return_ns', 'phase'))
            if (not 0 <= phase < 4 or start < previous_end or end - start < THRESHOLD_NS or
                    any((r['dispatch_ns'], r['return_ns'], r['phase']) != (start, end, phase) for r in rows)):
                raise ValueError('Invalid or overlapping parallel regions')
            for r in rows:
                r.update(body_times(r))
            yield rows
            previous, previous_end = key, end


def ledger(groups):
    by_phase = {p: dict(regions=0, region_ns=0, any_runnable_lower_ns=0) for p in PHASES}
    by_member = [dict(queue_lower_ns=0, cpu_lower_ns=0, residual_lower_ns=0, barrier_ns=0,
                      involuntary=0, voluntary=0, inconsistent=0) for _ in range(4)]
    latest = dict(enter_ns=0, cpu_lower_ns=0, queue_lower_ns=0, residual_lower_ns=0,
                  uncertain_ns=0, tail_ns=0)
    peak = None
    for group in groups:
        r = max(group, key=lambda x: x['end_before_ns'])
        duration = r['return_ns'] - r['dispatch_ns']
        # Any-runnable is a lower estimate of the union over four overlapping
        # bodies. Summing all four runnable deltas would overcharge wall time.
        phase = by_phase[PHASES[r['phase']]]
        phase['regions'] += 1
        phase['region_ns'] += duration
        phase['any_runnable_lower_ns'] += max(x['queue_lower_ns'] for x in group)
        for counter, x in zip(by_member, group, strict=True):
            for k in counter:
                counter[k] += x[k]
        latest['enter_ns'] += r['begin_after_ns'] - r['dispatch_ns']
        latest['tail_ns'] += r['return_ns'] - r['end_before_ns']
        for k in ('cpu_lower_ns', 'queue_lower_ns', 'residual_lower_ns', 'uncertain_ns'):
            latest[k] += r[k]
        if peak is None or duration > peak['duration_ns']:
            peak = dict(duration_ns=duration, members=group)
    total = sum(v['region_ns'] for v in by_phase.values())
    if sum(latest.values()) != total:
        raise ValueError('Latest body timeline does not close')
    return dict(region_ns=total, regions=sum(v['regions'] for v in by_phase.values()),
                any_runnable_lower_ns=sum(v['any_runnable_lower_ns'] for v in by_phase.values()),
                by_phase=by_phase, by_member=by_member, latest_body=latest, longest=peak)


def measured_regions(steps_path, members_path, last_frame):
    # Join to actual per-step clocks, ordinal range, phase counts and batch
    # geometry independently of the member ordinal and OS thread identity.
    end_step = last_frame * 100 // 9
    groups = iter(regions(members_path, end_step))
    current = next(groups, None)
    index = 0
    with steps_path.open() as stream:
        for index, row in enumerate(csv.DictReader(stream), 1):
            if index > end_step:
                break
            if int(row['step']) != index:
                raise ValueError('Missing native step')
            counts = [int(row[f'{p}_regions']) for p in PHASES]
            seen = [0] * 4
            elapsed = [0] * 4
            frame = (index * 9 + 99) // 100
            if (int(row['offset']) != index - 1 - (frame - 1) * 100 // 9 or
                    int(row['count']) != frame * 100 // 9 - (frame - 1) * 100 // 9):
                raise ValueError('Member study requires 30 Hz physical batches')
            while current and current[0]['step'] == index:
                r = current[0]
                seen[r['phase']] += 1
                elapsed[r['phase']] += r['return_ns'] - r['dispatch_ns']
                if (r['region'] > sum(counts) or not int(row['start_ns']) <= r['dispatch_ns']
                        < r['return_ns'] <= int(row['end_ns'])):
                    raise ValueError('Member region does not fit physical step')
                yield frame, current
                current = next(groups, None)
            named = [int(row[f'{p}_ns']) for p in PHASES[:3]]
            times = named + [int(row['end_ns']) - int(row['start_ns']) - sum(named)]
            if any(n > count or t > wall + 2000 for n, count, t, wall in zip(seen, counts, elapsed, times)):
                raise ValueError('Logged regions exceed native phase')
    if current or index < end_step:
        raise ValueError('Missing physical endpoint')


def integrated(root):
    p = profile(root)
    settings = Path(p['settings'])
    prefix = root / settings.stem
    path = prefix.with_name(prefix.name + '-members.csv')
    steps = prefix.with_name(prefix.name + '-steps.csv')
    # Use the exact endpoints of the validated worker population.
    last = p['last_frame']
    first = p['first_frame']
    if last - first + 1 != p['batches'] or last * 100 // 9 - (first - 1) * 100 // 9 != p['steps']:
        raise ValueError('Noncontiguous accepted windows')
    frames = {p['worst']['frame'], *(e['worst']['frame'] for e in p['episodes'] if e['worst'])}
    selected = {f: [] for f in frames}

    def active_groups():
        for frame, group in measured_regions(steps, path, last):
            if frame >= first:
                if frame in selected:
                    selected[frame].append(group)
                yield group
    overall = ledger(active_groups())
    episodes = {f: ledger(groups) for f, groups in selected.items()}
    worst = p['worst']
    if episodes[worst['frame']]['region_ns'] > worst['solver_ns']:
        raise ValueError('Selected regions exceed native solver time')
    return dict(source=p['source'], seconds=p['seconds'], windows=p['windows'], batches=p['batches'], steps=p['steps'],
                headroom_range=p['headroom_range'], windows_below_20_percent=p['windows_below_20_percent'],
                missing_steps=p['missing_steps'], rebases=p['worker_rebases'], worst=worst,
                overall=overall, peaks=episodes, phase_sha256=p['phase_sha256'], worker_sha256=p['worker_sha256'],
                members_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), binary_sha256=p['binary_sha256'])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('profile', type=Path)
    p.add_argument('output', type=Path)
    a = p.parse_args()
    result = integrated(a.profile)
    a.output.write_text(json.dumps(result, indent=2) + '\n')
    print(result['source'], result['overall']['regions'], 'slow regions;', result['rebases'], 'steady rebases')
