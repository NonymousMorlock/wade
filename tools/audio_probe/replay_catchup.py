#!/usr/bin/env python3
"""Replay measured worker costs against the native PCM ring on a virtual clock."""

import argparse
import csv
import ctypes as C
from dataclasses import dataclass
from functools import partial
import json
from pathlib import Path
from statistics import median
import wave

import numpy as np

from assess_default_profile import audio_reports, endpoints, input_origin
from assess_ownership import sha, summarize
from assess_stalls import read_trace
from check_native_audio import load, Stats

HERE = Path(__file__).parent
LOOKBEHIND = 80000
LATE = 120000
BIN = 3000


def elapsed(frame):
    return (frame * 1_000_000 + 15) // 30


def steps(frame):
    return frame * 100 // 9


@dataclass
class Batch:
    frame: int
    arm_gap: int
    timer_error: int
    pre_read: int
    work: int
    decision: int = 0


def decode_trace(root, reference):
    summary = summarize(root, check_worktree=False)
    reports = endpoints(root, summary)
    origin = input_origin(audio_reports(root), reports[0]['session'], reports[0]['drive_epoch'])
    path = root / 'batches.csv'
    if (
        sha(path) != reference['raw_trace_sha256']
        or sha(root / 'profile-final.log') != reference['profile_log_sha256']
    ):
        raise ValueError('Archived trace or window log differs from the stall study')
    rows = read_trace(path)
    indices = {r['done_us']: i for i, r in enumerate(rows) if r['steps']}
    start, end = (indices[r['worker_sample_us']] for r in (reports[0], reports[-1]))
    prev = rows[start]
    initial = (prev['deadline_us'] - elapsed(prev['frame']), prev['done_us'])
    batches, expected = [], []
    pending = None
    for row in rows[start + 1 : end + 1]:
        if row['generation'] != prev['generation']:
            raise ValueError('Worker generation changed during the steady trace')
        if not row['steps']:
            if pending is not None:
                raise ValueError('Consecutive clock resets without a physical batch')
            pending = row
            continue
        first = pending or row
        frame = row['frame']
        if frame != prev['frame'] + 1 or row['steps'] != steps(frame) - steps(frame - 1):
            raise ValueError('Missing physical batch')
        batches.append(
            Batch(
                frame,
                first['armed_us'] - prev['done_us'],
                first['woke_us'] - max(first['armed_us'], first['begin_us']),
                row['before_us'] - first['woke_us'],
                row['done_us'] - row['before_us'],
                first['before_us'] - first['woke_us'] if pending else 0,
            )
        )
        expected.append(
            (
                first['woke_us'],
                row['before_us'],
                row['done_us'],
                row['deadline_us'],
                first['before_us'] - first['begin_us'] if pending else 0,
            )
        )
        prev, pending = row, None
    if (
        pending
        or len(batches) != reference['batch_samples']
        or sum(x[-1] > 0 for x in expected) != reference['worker_rebases']
    ):
        raise ValueError('Unexpected steady trace population')
    return batches, initial, origin, expected


class InputHistory:
    """Feed complete fixture packets with ideal delivery times into the shipped C ABI."""

    def __init__(self, library, pcm, packet, origin):
        self.lib = library
        self.pcm = pcm
        self.packet = packet
        self.origin = origin
        self.frames = 0
        self.info = Stats()
        self.values = (C.c_double * 12)()
        self.meta = (C.c_int64 * 4)()
        self.lib.wade_audio_stop()
        if self.lib.wade_audio_reset(4, 1):
            raise RuntimeError('Native audio reset failed')

    def deliver(self, now):
        while True:
            end = self.frames + self.packet
            arrival = self.origin + (end * 1_000_000 + 24000) // 48000
            if arrival > now:
                break
            if end > len(self.pcm):
                raise ValueError('Fixture exhausted')
            ptr = self.pcm[self.frames : end].ctypes.data_as(C.POINTER(C.c_float))
            if self.lib.wade_audio_probe(ptr, self.packet, self.pcm.shape[1], arrival):
                raise RuntimeError('PCM injection failed')
            self.frames = end
        self.lib.wade_audio_stats(C.byref(self.info))
        if (
            self.info.frames != self.frames
            or self.info.origin_us != self.origin
            or self.info.resyncs
            or self.info.invalid
        ):
            raise ValueError('Unexpected native audio timeline')
        return self.origin + self.info.overwritten * BIN

    def sample(self, start, count):
        missing = self.lib.wade_audio_sample(start, count, self.values, self.meta)
        if not 0 <= missing <= count:
            raise RuntimeError('Native sampling failed')
        return missing, bytes(self.values)[: count * 8]


def replay(batches, initial, history, policy, output, expected=None):
    baseline, done = initial
    first_baseline = baseline
    stats = dict(
        batches=0,
        steps=0,
        resets=0,
        late_reads=0,
        expired_reads=0,
        incomplete_late_reads=0,
        missing_steps=0,
        skipped_us=0,
        peak_finish_debt_us=0,
        peak_wake_debt_us=0,
        episodes=[],
    )
    episode = None
    requests = []
    output.mkdir()
    with (output / 'batches.csv').open('x') as out, (output / 'drive.f64le').open('xb') as forces:
        writer = csv.writer(out)
        writer.writerow(
            [
                'frame',
                'woke_us',
                'read_us',
                'done_us',
                'deadline_us',
                'request_us',
                'steps',
                'oldest_us',
                'shift_us',
                'finish_debt_us',
                'missing',
            ]
        )
        for i, b in enumerate(batches):
            prev = b.frame - 1
            begin = baseline + elapsed(prev)
            armed = done + b.arm_gap
            wake = max(armed, max(begin, armed) + b.timer_error)
            read = wake + b.pre_read
            oldest = history.deliver(read)
            start = baseline + steps(prev) * BIN - LOOKBEHIND
            count = steps(b.frame) - steps(prev)
            late = wake - begin
            shift = 0
            missing, values = history.sample(start, count)
            stats['peak_wake_debt_us'] = max(stats['peak_wake_debt_us'], late)
            if late > LATE:
                stats['late_reads'] += 1
                expired = start < oldest
                stats['expired_reads'] += expired
                stats['incomplete_late_reads'] += bool(missing)
                if expired and not missing:
                    raise ValueError('Native ring reported coverage before its oldest bin')
                if episode is None:
                    episode = dict(
                        first_frame=b.frame, start_us=wake, peak_lateness_us=late, skipped_us=0
                    )
                episode['peak_lateness_us'] = max(episode['peak_lateness_us'], late)
                if policy == 'reset' or missing or (policy == 'cap250' and late > 250000):
                    shift = late + b.decision
                    baseline += shift
                    start += shift
                    stats['resets'] += 1
                    stats['skipped_us'] += shift
                    episode['skipped_us'] += shift
                    missing, values = history.sample(start, count)
            deadline = baseline + elapsed(b.frame)
            done = read + b.work
            debt = max(0, done - deadline)
            if expected is not None and (wake, read, done, deadline, shift) != expected[i]:
                raise ValueError(f'Control does not reproduce recorded clocks at batch {b.frame}')
            if episode is not None and debt == 0:
                episode.update(last_frame=b.frame, recovery_us=done - episode['start_us'])
                stats['episodes'].append(episode)
                episode = None
            requests.append((start, count))
            forces.write(values)
            writer.writerow(
                [b.frame, wake, read, done, deadline, start, count, oldest, shift, debt, missing]
            )
            stats['batches'] += 1
            stats['steps'] += count
            stats['missing_steps'] += missing
            stats['peak_finish_debt_us'] = max(stats['peak_finish_debt_us'], debt)
    if episode is not None:
        stats['episodes'].append(dict(episode, recovery_us=None, last_frame=None))
    stats.update(final_debt_us=debt, forcing_sha256=sha(output / 'drive.f64le'))
    if baseline - first_baseline != stats['skipped_us']:
        raise ValueError('Clock-shift ledger differs from baseline change')
    return stats, requests


def oracle(history, requests, path):
    # Fetch each identical interval after its last bin is delivered and well
    # before eviction, independently of any worker wake or fallback decision.
    with path.open('xb') as out:
        for start, count in requests:
            history.deliver(start + count * BIN + 50000)
            missing, value = history.sample(start, count)
            if missing:
                raise ValueError('On-time oracle has incomplete PCM coverage')
            out.write(value)
    return sha(path)


def bounded_stalls(work, shifts):
    # Both stalls happen after settling, in nonsilent parts of the fixture.
    # Run a normal batch late enough to make the NEXT wake late by the bound.
    baseline = 1_500_000
    batches = []
    for frame in range(1, 241):
        duration = work
        if frame in (100, 175):
            duration = elapsed(frame) - elapsed(frame - 1) + shifts[int(frame == 175)] * 1000
        batches.append(Batch(frame, 0, 0, 0, duration))
    return batches, (baseline, baseline), 1_000_000


def compare(name, batches, initial, make_history, output, expected=None):
    root = output / name
    root.mkdir()
    contiguous = [
        (initial[0] + steps(b.frame - 1) * BIN - LOOKBEHIND, steps(b.frame) - steps(b.frame - 1))
        for b in batches
    ]
    original = oracle(make_history(), contiguous, root / 'uninterrupted.f64le')
    result = {}
    for policy in ('reset', 'retain', 'cap250'):
        dest = root / policy
        stats, requests = replay(
            batches, initial, make_history(), policy, dest, expected if policy == 'reset' else None
        )
        matched = oracle(make_history(), requests, dest / 'oracle.f64le')
        stats.update(
            request_oracle_sha256=matched,
            uninterrupted_sha256=original,
            matches_requested=matched == stats['forcing_sha256'],
            matches_uninterrupted=original == stats['forcing_sha256'],
        )
        if not stats['missing_steps'] and not stats['matches_requested']:
            raise ValueError(f'{name}/{policy}: retained forces differ from the requested intervals')
        if not stats['skipped_us'] and not stats['missing_steps'] and not stats['matches_uninterrupted']:
            raise ValueError('Continuous forcing differs from the uninterrupted timeline')
        result[policy] = stats
        print(
            name,
            policy,
            stats['resets'],
            'resets;',
            stats['skipped_us'] / 1000,
            'ms skipped;',
            stats['missing_steps'],
            'missing',
            flush=True,
        )
    return result


def run(args):
    timing = json.loads((HERE / 'default_profile_reference.json').read_text())
    reference = json.loads((HERE / 'stall_reference.json').read_text())
    audio = args.bundle / 'lib/libwade_audio.so'
    fluid = args.bundle / 'lib/libwade_fluid.so'
    if (
        sha(args.fixture) != timing['fixture_sha256']
        or sha(audio) != timing['binary_sha256'][audio.name]
        or sha(fluid) != timing['binary_sha256'][fluid.name]
    ):
        raise ValueError('Use the measured ordinary libraries and the sustained WAV fixture')
    with wave.open(str(args.fixture)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (48000, 2, 2):
            raise ValueError('Expected the stereo 48 kHz PCM fixture')
        stereo = (
            np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype('float32')
            / 32768
        )
    args.output.mkdir(parents=True, exist_ok=False)
    library = load(audio)
    result = dict(
        fixture_sha256=sha(args.fixture),
        audio_sha256=sha(audio),
        fluid_sha256=sha(fluid),
        trace_sha256={},
        profiles={},
    )
    for source in ('music', 'microphone'):
        pcm, packet = (stereo, 512) if source == 'music' else (stereo.mean(axis=1, keepdims=True), 2048)
        (ref,) = [r for r in reference['profiles'] if Path(r['path']).name == source]
        batches, initial, origin, expected = decode_trace(args.traces / source, ref)
        result['trace_sha256'][source] = ref['raw_trace_sha256']
        history = partial(InputHistory, library, pcm, packet)
        result['profiles'][source] = compare(
            source, batches, initial, partial(history, origin), args.output, expected
        )
        if source == 'microphone':
            work = round(median(b.work for b in batches))
            windows = [
                w['clock_shift_bounds_ms'] for w in timing['profiles'][source]['windows'] if w['rebases']
            ]
            if len(windows) != 2:
                raise ValueError('Expected the two bounded capture stalls')
            result['injected_service_us'] = work
            midpoint = [sum(w) // 2 for w in windows]
            lo, hi = timing['profiles'][source]['clock_shift_bounds_ms']
            if not lo <= sum(midpoint) <= hi:
                raise ValueError('Midpoint scenario disagrees with the whole-run shift bounds')
            # The outer pairs stress the individual bounds. Only the middle
            # pair also represents a possible total for the untraced run.
            for name, shifts in (
                ('lower', [w[0] for w in windows]),
                ('midpoint', midpoint),
                ('upper', [w[1] for w in windows]),
            ):
                batches, initial, origin = bounded_stalls(work, shifts)
                trial = compare(name, batches, initial, partial(history, origin), args.output)
                if (
                    trial['reset']['skipped_us'] != sum(shifts) * 1000
                    or trial['reset']['matches_uninterrupted']
                    or any(
                        trial[p]['resets'] or not trial[p]['matches_uninterrupted']
                        for p in ('retain', 'cap250')
                    )
                ):
                    raise ValueError(
                        'Injected stalls failed to distinguish reset from continuous forcing'
                    )
                trial['injected_lateness_ms'] = shifts
                result['profiles'][name] = trial
    library.wade_audio_stop()
    (args.output / 'comparison.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--traces', type=Path, default=Path('.local/stalls'))
    p.add_argument('--bundle', type=Path, default=Path('.local/sustained-default/bundle'))
    p.add_argument('--fixture', type=Path, default=Path('.local/audio_timing/sustained/fixture.wav'))
    run(p.parse_args())
