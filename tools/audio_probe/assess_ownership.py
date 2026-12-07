#!/usr/bin/env python3
"""Assess archived ownership trials; incomplete and nonfinite populations fail.

Only whole ten-second windows bracketed by continuous active reports in one
source/session/epoch are included. Startup, controls, EOF and failed trials stay
in raw artifacts. Delivery age is not hardware-to-visible response latency.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

MODES = ['isolate', 'nativeThread', 'nativeThreadRetained']


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize(root, *, check_worktree=True):
    manifest = json.loads((root / 'manifest.json').read_text())
    if not manifest.get('completed'):
        raise ValueError(f'Incomplete trial: {root}')
    if not manifest.get('owned_processes_stopped') or manifest['monitor_exit_code'] != 0:
        raise ValueError(f'Unverified process cleanup: {root}')
    for name, digest in manifest['source_sha256'].items():
        if sha(root / 'measured-source' / name) != digest:
            raise ValueError(f'Changed measured source: {name}')
        if check_worktree and sha(Path(name)) != digest:
            raise ValueError(f'Runtime changed since measurement: {name}')
    audio, metrics = [], []
    source = session = None
    for number, line in enumerate((root / 'profile-final.log').read_text().splitlines()):
        if 'WADE_AUDIO ' in line:
            row = json.loads(line.split('WADE_AUDIO ', 1)[1])
            row['line'] = number
            audio.append(row)
            source, session = row['source'], row['session']
        elif 'WADE_METRICS ' in line:
            row = json.loads(line.split('WADE_METRICS ', 1)[1])
            row.update(line=number, source=source, session=session)
            metrics.append(row)
    audio = [r for r in audio if r['source'] == manifest['source']]
    if not audio:
        raise ValueError(f'No input: {root}')
    epochs = []
    for row in audio:
        if not epochs or any(row[k] != epochs[-1][-1][k] for k in ['source', 'session', 'epoch']) or (
                row['frames'] < epochs[-1][-1]['frames'] or row['micros'] - epochs[-1][-1]['micros'] > 3000000):
            epochs.append([])
        epochs[-1].append(row)
    windows, durations = [], []
    for epoch in epochs:
        candidates = [r for r in metrics if epoch[0]['line'] < r['line'] < epoch[-1]['line'] and
                      r['source'] == epoch[0]['source'] and r['session'] == epoch[0]['session']]
        duration = 0
        for previous, row in zip(candidates, candidates[1:]):
            if previous['simulation_s'] < 8:
                continue
            for key in ['seconds', 'scene_fps', 'worker_headroom', 'worker_p95_ms',
                        'worker_worst_work_ms', 'worker_worst_debt_ms', 'worker_worst_wake_ms',
                        'input_bin_age_estimate_p95_ms', 'native_delivery_to_scene_p95_ms',
                        'ui_p95_ms', 'raster_p95_ms']:
                if row.get(key) is None or not math.isfinite(row[key]):
                    raise ValueError(f'{root}: Empty/nonfinite {key}')
            if not row['worker_accounting_complete'] or row['worker_all_batches'] <= 0:
                raise ValueError('Incomplete batch accounting')
            if row['worker_execution'] != MODES[manifest['execution']] or row['worker_execution_tid'] <= 0:
                raise ValueError('Wrong execution mode or absent identity')
            if row['audio_lookbehind_ms'] != manifest['lookbehind_us'] / 1000:
                raise ValueError('Wrong lookbehind')
            expected_quantum = manifest['steps'] * 3 if manifest['steps'] else 33.333
            if abs(row['worker_quantum_ms'] - expected_quantum) > 1e-8:
                raise ValueError('Wrong batch size')
            if manifest['execution'] and row['worker_execution_changes'] != 0:
                raise ValueError('Native owner changed execution threads')
            window = dict(row)
            for key, name in [('missing_drive_steps', 'new_missing_steps'),
                              ('drive_clock_resyncs', 'new_worker_rebases'),
                              ('worker_caller_changes', 'new_caller_changes')]:
                delta = row[key] - previous[key]
                if delta < 0:
                    raise ValueError('Counter reset in active population')
                window[name] = delta
            window['simulation_advanced_s'] = row['simulation_s'] - previous['simulation_s']
            windows.append(window)
            duration += row['seconds']
        durations.append(duration)
    if not windows:
        raise ValueError(f'No complete active windows: {root}')
    minimum = 300 if manifest['duration_requested_s'] >= 300 else 50
    if max(durations) < minimum:
        raise ValueError(f'{root}: need {minimum}s uninterrupted steady windows')
    seconds = sum(r['seconds'] for r in windows)
    process = [json.loads(l) for l in (root / 'process.jsonl').read_text().splitlines()]
    fresh, last_report, changed = [], None, None
    for row in process:
        if row.get('report_micros') != last_report:
            last_report, changed = row.get('report_micros'), row['monotonic_s']
        if row['source'] == manifest['source'] and row['cpu_percent'] is not None and changed is not None and (
                row['monotonic_s'] - changed <= 3):
            fresh.append(row)
    if len(fresh) < 2:
        raise ValueError('No fresh process observations')
    gaps = [b['monotonic_s'] - a['monotonic_s'] for a, b in zip(fresh, fresh[1:])]
    simulation = sum(r['simulation_advanced_s'] for r in windows)
    rebases = sum(r['new_worker_rebases'] for r in windows)
    return {'path': str(root), 'source': manifest['source'], 'steps': manifest['steps'],
            'execution': MODES[manifest['execution']], 'lookbehind_us': manifest['lookbehind_us'],
            'steady_wall_s': seconds, 'longest_steady_epoch_s': max(durations),
            'minimum_steady_seconds': minimum,
            'steady_simulated_s': simulation, 'simulation_wall_ratio': simulation / seconds,
            'weighted_scene_fps': sum(r['seconds'] * r['scene_fps'] for r in windows) / seconds,
            'headroom_range': [min(r['worker_headroom'] for r in windows), max(r['worker_headroom'] for r in windows)],
            'windows_below_20_percent': sum(r['worker_headroom'] < .2 for r in windows),
            'headroom_target_passed': all(r['worker_headroom'] >= .2 for r in windows),
            'worker_rebases': rebases, 'steady_missing_steps': sum(r['new_missing_steps'] for r in windows),
            'caller_changes': sum(r['new_caller_changes'] for r in windows),
            'max_execution_changes': max(r['worker_execution_changes'] for r in windows),
            'max_all_batch_work_ms': max(r['worker_worst_work_ms'] for r in windows),
            'max_all_batch_debt_ms': max(r['worker_worst_debt_ms'] for r in windows),
            'max_all_batch_wake_ms': max(r['worker_worst_wake_ms'] for r in windows),
            'max_sampled_worker_p95_ms': max(r['worker_p95_ms'] for r in windows),
            'bin_age_p95_range_ms': [min(r['input_bin_age_estimate_p95_ms'] for r in windows), max(r['input_bin_age_estimate_p95_ms'] for r in windows)],
            'delivery_age_p95_range_ms': [min(r['native_delivery_to_scene_p95_ms'] for r in windows), max(r['native_delivery_to_scene_p95_ms'] for r in windows)],
            'max_ui_p95_ms': max(r['ui_p95_ms'] for r in windows),
            'max_raster_p95_ms': max(r['raster_p95_ms'] for r in windows),
            'max_native_processing_ms': max(r['native_processing_max_ms'] for r in audio),
            'max_native_resyncs': max(r['resyncs'] for r in audio),
            'max_invalid_packets': max(r['invalid_packets'] for r in audio),
            'max_clipped_samples': max(r['clipped_samples'] for r in audio),
            'process': {'samples': len(fresh), 'span_s': fresh[-1]['monotonic_s'] - fresh[0]['monotonic_s'],
                        'max_gap_s': max(gaps), 'rss_mib_range': [min(r['rss_kib'] for r in fresh) / 1024, max(r['rss_kib'] for r in fresh) / 1024],
                        'median_cpu_percent': sorted(r['cpu_percent'] for r in fresh)[len(fresh)//2],
                        'threads_range': [min(r['threads'] for r in fresh), max(r['threads'] for r in fresh)]},
            'windows': windows, 'manifest_sha256': sha(root / 'manifest.json')}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('root', type=Path)
    a = p.parse_args()
    profiles, excluded = [], []
    for path in sorted((a.root / 'profiles').glob('*/manifest.json')):
        manifest = json.loads(path.read_text())
        if not manifest.get('completed'):
            excluded.append({'path': str(path.parent), 'reason': 'Incomplete trial; no timing claim'})
            continue
        profiles.append(summarize(path.parent))
    if not profiles:
        raise ValueError('No completed app trials')
    screens = {path.parent.name: json.loads(path.read_text()) for path in sorted(a.root.glob('screen-*/summary.json'))}
    if not screens:
        raise ValueError('No headless screen')
    cases = [row for screen in screens.values() for row in screen['cases']]
    forcing = json.loads((a.root / 'forcing/native-check.json').read_text())
    if {r['library_sha256'] for r in cases} != {forcing['library_sha256']}:
        raise ValueError('Different native libraries in screen and forcing checks')
    for screen in screens.values():
        if screen['script_sha256'] != sha(Path('tools/audio_probe/benchmark_ownership.py')):
            raise ValueError('Headless screen tool changed after measurement')
    for row in profiles:
        manifest = json.loads((Path(row['path']) / 'manifest.json').read_text())
        if manifest['native_build_manifest']['bridge']['library_sha256'] != forcing['library_sha256']:
            raise ValueError('App native library differs from the screen')
        bundled = [value for name, value in manifest['binary_sha256'].items()
                   if name.endswith('/libwade_fluid.so')]
        if bundled != [forcing['library_sha256']]:
            raise ValueError('Bundled native library differs from the screen')
    exact = len({r['final_particles_sha256'] for r in cases}) == 1
    if not exact:
        raise ValueError('Headless particle output differs')
    result = {'method': __doc__, 'profiles': profiles, 'excluded_profiles': excluded,
              'headless': screens, 'all_headless_particles_identical': exact,
              'native_forcing': forcing,
              'verification': json.loads((a.root / 'verification.json').read_text()),
              'live_check': json.loads((a.root / 'live-check.json').read_text()),
              'cleanup': json.loads((a.root / 'cleanup.json').read_text()),
              'latency_target_passed': False,
              'decision': {'promoted_native_ownership': False, 'execution': 'isolate',
                           'steps_per_batch': None, 'audio_lookbehind_us': 80000,
                           'reason': 'No consistent integrated advantage; direct app callers stayed on one thread'},
              'limitations': ['Sequential trials, not randomized thermal/host-load control',
                             'Owner dispatch is synchronous; Dart still schedules batches',
                             'CPU includes all process threads; no leak-freedom claim',
                             'All-batch maxima include startup since reset; p95 samples visible batches',
                             'No ADC/DAC timestamps or full input-to-visible threshold measurement',
                             'Legacy strict compression and deadline failures remain open'],
              'tool_sha256': {str(x): sha(x) for x in [Path(__file__), Path('tools/audio_probe/benchmark_ownership.py'), Path('tools/fluid_probe/test_ownership.py'), Path('tools/audio_probe/check_native.py'), Path('tools/audio_probe/plot_ownership.py'), Path('tools/fluid_probe/test_owner.cpp'), Path('tools/fluid_probe/check_worker.dart')]}}
    sustained = [row for row in profiles if row['minimum_steady_seconds'] == 300]
    result['retained_default_work_headroom_passed'] = (
        {row['source'] for row in sustained} == {'music', 'microphone'} and
        all(row['headroom_target_passed'] for row in sustained))
    result['raw_sha256'] = {str(x.relative_to(a.root)): sha(x) for x in sorted(a.root.rglob('*'))
                            if x.is_file() and x.name != 'assessment.json' and 'measured-source' not in x.parts
                            and x.suffix in ['.json', '.jsonl', '.log', '.csv', '.png', '.svg', '.py', '.cpp', '.h', '.txt']}
    (a.root / 'assessment.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps([{k: v for k, v in r.items() if k != 'windows'} for r in profiles], indent=2))


if __name__ == '__main__':
    main()
