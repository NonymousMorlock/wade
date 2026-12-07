#!/usr/bin/env python3
"""Assess sustained 30 Hz worker profiles and bound skipped drive time from PCM bins."""
import argparse
import json
import math
from pathlib import Path

from assess_ownership import sha, summarize
from assess_stalls import read_trace


def physical_step(row):
    # The default cadence completes exactly 100 physical steps per nine batches.
    return row['worker_batch'] * 100 // 9


def clock_shift(left, right):
    """Bound the sum of worker clock rebases between two completed snapshots."""
    events = right['drive_clock_resyncs'] - left['drive_clock_resyncs']
    steps = physical_step(right) - physical_step(left)
    if events < 0 or steps <= 0 or left['session'] != right['session']:
        raise ValueError('Worker clock or source reset between endpoints')
    # A missing final substep has no source-frame metadata. A native epoch
    # change moves the origin of the 48 kHz clock, invalidating a difference.
    if (left['drive_epoch'] <= 0 or left['drive_epoch'] != right['drive_epoch'] or
            min(left['drive_source_frame'], right['drive_source_frame']) <= 0):
        return None
    if any(row['drive_source_frame'] % 144 for row in (left, right)):
        raise ValueError('Source endpoint is not a 3 ms PCM bin')
    bins = (right['drive_source_frame'] - left['drive_source_frame']) // 144
    estimate = (bins - steps) * 3
    if events == 0:
        if estimate != 0:
            raise ValueError('Source progression differs without a recorded clock rebase')
        return [0, 0]
    # The end of the last overlapping bin rounds each endpoint up by less
    # than 3 ms. Subtracting endpoints leaves less than a bin of total error,
    # regardless of the number of rebases. Every rebase exceeds 120 ms.
    lower = max(events * 120, estimate - 3)
    if lower >= estimate + 3:
        raise ValueError('Source progression and recorded rebase count disagree')
    return [lower, estimate + 3]


def audio_reports(folder):
    return [json.loads(line.split('WADE_AUDIO ', 1)[1]) for line in
            (folder / 'profile-final.log').read_text().splitlines() if 'WADE_AUDIO ' in line]


def input_origin(audio, session, epoch):
    # Invert the native callback's clock_error_ms equation. C++ llround on
    # a positive duration rounds a half microsecond up.
    origins = {a['last_native_callback_micros'] - (a['frames'] * 1_000_000 + 24000) // 48000 -
               round(a['clock_error_ms'] * 1000) for a in audio
               if a['session'] == session and a['epoch'] == epoch and a['frames']}
    if len(origins) != 1:
        raise ValueError('Expected one native clock origin throughout the measured epoch')
    return origins.pop()


def deadline_debt(row, origin):
    if not row['drive_source_frame'] or not row['drive_epoch']:
        return None
    bin_end = origin + row['drive_source_frame'] // 144 * 3000
    elapsed = (row['worker_batch'] * 1_000_000 + 15) // 30
    latest_deadline = bin_end + round(row['audio_lookbehind_ms'] * 1000) + elapsed - physical_step(row) * 3000
    # The worker's input endpoint lies within (bin_end - 3000, bin_end].
    delta = row['worker_sample_us'] - latest_deadline
    return [max(0, delta) / 1000, max(0, delta + 2999) / 1000]


def endpoints(root, summary):
    reports = []
    session = None
    for line in (root / 'profile-final.log').read_text().splitlines():
        if 'WADE_AUDIO ' in line:
            session = json.loads(line.split('WADE_AUDIO ', 1)[1])['session']
        elif 'WADE_METRICS ' in line:
            reports.append(dict(json.loads(line.split('WADE_METRICS ', 1)[1]), session=session))
    selected = {row['worker_sample_us'] for row in summary['windows']}
    indices = [i for i, row in enumerate(reports) if row['worker_sample_us'] in selected]
    if (len(indices) != len(summary['windows']) or indices[0] == 0 or
            indices != list(range(indices[0], indices[-1] + 1))):
        raise ValueError('Accepted windows do not form one uninterrupted run')
    return reports[indices[0]-1:indices[-1]+1]


def verify_clock_control(root):
    summary = summarize(root, check_worktree=False)
    reports = endpoints(root, summary)
    trace = read_trace(root / 'batches.csv')
    index = {r['done_us']: i for i, r in enumerate(trace) if r['steps']}
    origin = input_origin(audio_reports(root), reports[0]['session'], reports[0]['drive_epoch'])
    for row in reports:
        if row['drive_epoch'] != reports[0]['drive_epoch']:
            raise ValueError('Clock control spans multiple input epochs')
        batch = trace[index[row['worker_sample_us']]]
        actual_debt = max(0, batch['done_us'] - batch['deadline_us']) / 1000
        bounds = deadline_debt(row, origin)
        if bounds is None or not bounds[0] <= actual_debt <= bounds[1]:
            raise ValueError('PCM-derived debt bounds disagree with the batch deadline')

    def verify(left, right):
        first, last = (index[r['worker_sample_us']] for r in (left, right))
        if (trace[first]['generation'] != trace[last]['generation'] or
                (trace[first]['frame'], trace[last]['frame']) != (left['worker_batch'], right['worker_batch'])):
            raise ValueError('Trace and display endpoints differ')
        events = [r for r in trace[first+1:last+1] if r['steps'] == 0]
        shift = sum(r['before_us'] - r['begin_us'] for r in events) / 1000
        bounds = clock_shift(left, right)
        if (len(events) != right['drive_clock_resyncs'] - left['drive_clock_resyncs'] or
                bounds is None or not bounds[0] <= shift <= bounds[1]):
            raise ValueError('PCM-derived shift bounds disagree with direct worker clocks')
        return dict(events=len(events), measured_ms=shift, bounds_ms=bounds)
    for left, right in zip(reports, reports[1:]):
        verify(left, right)
    return dict(source=summary['source'], trace_sha256=sha(root / 'batches.csv'),
                windows=len(reports)-1, **verify(reports[0], reports[-1]))


def verified_runtime(root, source, expected_bridge, fixture_hash, *, catch_up=False):
    folder = root / source
    manifest = json.loads((folder / 'manifest.json').read_text())
    args = ['--steps=0', '--execution=0', '--lookbehind-us=80000']
    if catch_up:
        args.append('--covered-catch-up')
    if sorted(manifest['command'][1:]) != sorted(args):
        raise ValueError('Unexpected scheduling policy, injected stall or batch configuration')
    env = manifest['environment']
    overrides = ('WADE_WORKER_TRACE', 'WADE_PHASE_DIR', 'OMP_THREAD_LIMIT', 'OMP_NUM_THREADS',
                 'OMP_PROC_BIND', 'OMP_PLACES', 'GOMP_CPU_AFFINITY', 'OMP_WAIT_POLICY', 'GOMP_SPINCOUNT')
    if (any(env[k] is not None for k in overrides) or (folder / 'batches.csv').exists() or
            list(folder.glob('world-*-steps.csv')) or manifest['source'] != source or
            (manifest['steps'], manifest['execution'], manifest['lookbehind_us']) != (0, 0, 80000)):
        raise ValueError('Expected an untraced 30 Hz worker with 80 ms lookbehind')
    binaries = {Path(p).name: digest for p, digest in manifest['binary_sha256'].items()}
    if (binaries['libwade_fluid.so'] != expected_bridge or manifest['fixture_sha256'] != fixture_hash or
            manifest['binary_sha256'][manifest['mapped_solver']] != expected_bridge or
            manifest['native_build_manifest']['bridge']['library_sha256'] != expected_bridge):
        raise ValueError('Fixture or loaded solver differs from the controlled experiment')
    for name, digest in binaries.items():
        path = root / 'bundle' / (name if name == 'wade' else 'lib/' + name)
        if sha(path) != digest:
            raise ValueError(f'Archived profile binary differs: {name}')
    routes = json.loads((root / (source + '-routes.json')).read_text())
    route = json.loads((folder / 'route.json').read_text())
    links = route['links']
    actual = any(r['source_pid'] == manifest['pid'] and r['target'] == 'wade_probe' for r in links)
    if source == 'microphone':
        actual = (any(r['target_pid'] == manifest['pid'] and r['source'] == 'wade_capture' for r in links) and
                  any(r['source'] == 'paplay' and r['target'] == 'wade_probe' for r in links))
    if not actual or route['pid'] != manifest['pid'] or not routes['closed']:
        raise ValueError('Expected a verified and closed loopback route')
    return manifest, binaries


def catchup_window(left, right):
    if any(row.get('covered_audio_catch_up') is not True for row in (left, right)):
        raise ValueError('The running worker did not report the candidate policy')
    before, after = (row['retained_late_batches'] for row in (left, right))
    retained = after - before
    if not (0 <= before <= left['worker_batch'] and 0 <= retained <= right['worker_batch'] - left['worker_batch']):
        raise ValueError('Retained-batch counter disagrees with physical batches')
    peak = right['native_delivery_to_scene_max_ms']
    p95 = right['native_delivery_to_scene_p95_ms']
    if not math.isfinite(peak) or not 0 <= p95 <= peak:
        raise ValueError('Invalid callback age distribution')
    return dict(retained_late_batches=retained, delivery_p95_ms=p95, delivery_max_ms=peak)


def profile(root, source, expected_bridge, fixture_hash, *, catch_up=False):
    folder = root / source
    manifest, binaries = verified_runtime(root, source, expected_bridge, fixture_hash, catch_up=catch_up)
    summary = summarize(folder, check_worktree=False)
    reports = endpoints(folder, summary)
    first, last = reports[0], reports[-1]
    audio = audio_reports(folder)
    if (summary['longest_steady_epoch_s'] < 300 or len({r['session'] for r in reports}) != 1 or
            any(r['source'] != source or r['transport'] != 'native' for r in audio) or
            len({(r['session'], r['epoch']) for r in audio}) != 1 or
            first['session'] != audio[0]['session']):
        raise ValueError('Expected five continuous minutes from a single native source')
    epoch = audio[0]['epoch']
    if any(r['drive_epoch'] not in (0, epoch) for r in reports):
        raise ValueError('Solver read outside the measured native epoch')
    origin = input_origin(audio, first['session'], epoch)
    windows = []
    for left, right, row in zip(reports[:-1], reports[1:], summary['windows'], strict=True):
        steps = physical_step(right) - physical_step(left)
        if abs(row['simulation_advanced_s'] - steps * .003) > 1e-8:
            raise ValueError('Snapshot does not follow the default physical cadence')
        window = dict(seconds=row['seconds'], headroom=row['worker_headroom'],
            rebases=row['new_worker_rebases'], missing_steps=row['new_missing_steps'], physical_steps=steps,
            sampled_peak_debt_ms=row['debt_max_ms'], cumulative_peak_debt_ms=row['worker_worst_debt_ms'],
            clock_shift_bounds_ms=clock_shift(left, right), end_debt_bounds_ms=deadline_debt(right, origin))
        if catch_up:
            window.update(catchup_window(left, right))
        windows.append(window)
    metrics = {k: summary[k] for k in ('steady_wall_s', 'steady_simulated_s', 'weighted_scene_fps',
        'headroom_range', 'windows_below_20_percent', 'worker_rebases', 'steady_missing_steps',
        'caller_changes', 'delivery_age_p95_range_ms', 'max_native_resyncs', 'max_invalid_packets',
        'max_clipped_samples', 'process')}
    if catch_up:
        metrics.update(retained_late_batches=sum(w['retained_late_batches'] for w in windows),
                       windows_with_retention=sum(w['retained_late_batches'] > 0 for w in windows),
                       retained_before_steady=first['retained_late_batches'],
                       wake_before_ms=first['worker_worst_wake_ms'],
                       wake_through_end_ms=last['worker_worst_wake_ms'],
                       bin_age_p95_range_ms=summary['bin_age_p95_range_ms'],
                       delivery_max_ms=max(w['delivery_max_ms'] for w in windows))
    return dict(**metrics, windows=windows, batches=last['worker_batch'] - first['worker_batch'],
        physical_steps=physical_step(last) - physical_step(first), clock_shift_bounds_ms=clock_shift(first, last),
        missing_at_start=first['missing_drive_steps'], debt_before_ms=first['worker_worst_debt_ms'],
        debt_through_end_ms=last['worker_worst_debt_ms'], end_debt_bounds_ms=deadline_debt(last, origin),
        available_cpus=manifest['available_cpus'],
        peak_abs_drive_m_s2=max(r['peak_acceleration_m_s2'] for r in audio),
        manifest_sha256=sha(folder / 'manifest.json'), log_sha256=sha(folder / 'profile-final.log'),
        screenshot_sha256=sha(folder / 'sustained.png'), route_sha256=sha(folder / 'route.json'),
        cleanup_sha256=sha(root / (source + '-routes.json'))), binaries, manifest


def assess(root, controls, *, catch_up=False):
    here = Path(__file__).parent
    bridge = json.loads((here / 'team_size_reference.json').read_text())['music']['trials'][0]['library_sha256']
    fixture = json.loads((here / 'member_scheduling_reference.json').read_text())['fixture_sha256']
    sources = {}
    common = None
    for source in ('music', 'microphone'):
        sources[source], binaries, manifest = profile(root, source, bridge, fixture, catch_up=catch_up)
        identity = dict(binary_sha256=binaries, source_sha256=manifest['source_sha256'], commit=manifest['base_commit'],
                        cpu=manifest['cpu'], platform=manifest['platform'], fixture_sha256=fixture,
                        available_cpus=manifest['available_cpus'])
        if common and common != identity:
            raise ValueError('Different runtime, input or CPU affinity between sources')
        common = identity
    if catch_up:
        control_path = here / 'default_profile_reference.json'
        control = json.loads(control_path.read_text())
        for key in ('cpu', 'platform', 'available_cpus', 'fixture_sha256'):
            if common[key] != control[key]:
                raise ValueError(f'Candidate and archived control differ in {key}')
        candidate_libs = common['binary_sha256']
        control_libs = control['binary_sha256']
        if candidate_libs.keys() != control_libs.keys() or any(
                candidate_libs[k] != control_libs[k] for k in control_libs if k != 'libapp.so'):
            raise ValueError('Candidate and archived control use different native binaries')
        common.update(policy='covered_250ms', control_reference_sha256=sha(control_path))
    return dict(**common, profiles=sources, trace_controls=[verify_clock_control(p) for p in controls],
                all_windows_headroom_passed=all(p['windows_below_20_percent'] == 0 for p in sources.values()),
                steady_clock_continuity_passed=all(p['worker_rebases'] == 0 for p in sources.values()),
                steady_drive_coverage_passed=all(p['steady_missing_steps'] == 0 for p in sources.values()))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('root', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--trace-controls', type=Path, nargs='+', default=[])
    p.add_argument('--covered-catch-up', action='store_true',
                   help='Require the opt-in policy and assess its counters against the archived control')
    a = p.parse_args()
    a.output.write_text(json.dumps(assess(a.root, a.trace_controls, catch_up=a.covered_catch_up), indent=2) + '\n')
