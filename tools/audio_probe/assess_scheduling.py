#!/usr/bin/env python3
"""Preserve scheduling measurements and evaluate the still-separate timing gates."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assess(root):
    profile = root / 'profile'
    manifest = json.loads((profile / 'manifest.json').read_text())
    decision = json.loads((root / 'final-decision.json').read_text())
    for path, digest in manifest['source_sha256'].items():
        if sha(profile / 'measured-source' / path) != digest:
            raise ValueError(f'Measured source archive differs: {path}')
        if sha(Path(path)) != digest:
            change = decision['runtime_changes'].get(path)
            if not change or change['measured_sha256'] != digest or sha(Path(path)) != change['final_sha256']:
                raise ValueError(f'Unrecorded post-trial runtime change: {path}')
    summary = json.loads((profile / 'profile-summary.json').read_text())
    process = [json.loads(line) for line in (profile / 'process.jsonl').read_text().splitlines()]
    if not process:
        raise ValueError('No process monitoring population')
    fresh_process = []
    last_report, seen_at = None, 0
    for row in process:
        if row['report_micros'] != last_report:
            last_report, seen_at = row['report_micros'], row['monotonic_s']
        if last_report is not None and row['monotonic_s'] - seen_at <= 3:
            fresh_process.append(row)
    sources = {}
    for kind in ['music', 'microphone']:
        source = summary['sources'][kind]
        rows = source['windows']
        if source['longest_steady_epoch_seconds'] < 300:
            raise ValueError(f'Less than five continuous steady minutes: {kind}')
        for row in rows:
            if not row['worker_accounting_complete'] or row['worker_all_batches'] <= 0:
                raise ValueError(f'Incomplete batch accounting: {kind}')
            for key in ['worker_headroom', 'native_delivery_to_scene_p95_ms', 'simulation_advanced_s']:
                if not math.isfinite(row[key]):
                    raise ValueError(f'Missing/nonfinite metric: {kind}/{key}')
        samples = [r for r in fresh_process if r['source'] == kind and
                   r['epoch'] == source['input_reports'][0]['epoch']]
        if len(samples) < 2:
            raise ValueError(f'No {kind} process samples')
        span = samples[-1]['monotonic_s'] - samples[0]['monotonic_s']
        max_gap = max(b['monotonic_s'] - a['monotonic_s'] for a, b in zip(samples, samples[1:]))
        # A time span plus regular samples is evidence of monitored coverage,
        # not a leak detector or a measurement between samples.
        memory = {'samples': len(samples), 'span_s': span, 'max_gap_s': max_gap,
                  'latest_input_report_freshness_limit_s': 3,
                  'at_least_five_minutes_regular_sampling': span >= 300 and max_gap <= 2.5,
                  'rss_mib_min': min(r['rss_kib'] / 1024 for r in samples),
                  'rss_mib_max': max(r['rss_kib'] / 1024 for r in samples),
                  'cpu_percent_median': statistics.median(r['cpu_percent'] for r in samples if r['cpu_percent'] is not None),
                  'threads_min': min(r['threads'] for r in samples),
                  'threads_max': max(r['threads'] for r in samples)}
        def limits(key):
            values = [r[key] for r in rows]
            return [min(values), max(values)]
        sources[kind] = {
            'windows': rows, 'observed_seconds': source['observed_seconds'],
            'longest_steady_epoch_seconds': source['longest_steady_epoch_seconds'],
            'weighted_scene_fps': source['weighted_scene_fps'],
            'input_bin_age_estimate_window_p95_ms': limits('input_bin_age_estimate_p95_ms'),
            'native_delivery_to_scene_window_p95_ms': limits('native_delivery_to_scene_p95_ms'),
            'worker_headroom_range': limits('worker_headroom'),
            'worker_headroom_below_20_percent_windows': sum(r['worker_headroom'] < .2 for r in rows),
            'all_windows_worker_headroom_target_passed': all(r['worker_headroom'] >= .2 for r in rows),
            'worst_flutter_ui_window_p95_ms': max(r['ui_p95_ms'] for r in rows),
            'worst_flutter_raster_window_p95_ms': max(r['raster_p95_ms'] for r in rows),
            'worst_last_observed_worker_window_p95_ms': max(r['worker_p95_ms'] for r in rows),
            'all_batch_worst_work_since_reset_ms': source['max_all_batch_work_ms'],
            'all_batch_worst_debt_since_reset_ms': source['max_all_batch_debt_ms'],
            'all_batch_worst_wake_since_reset_ms': source['max_all_batch_wake_ms'],
            'reported_worker_rebases_at_last_selected_window': source['max_worker_clock_resyncs'],
            'steady_worker_rebases': sum(r['worker_rebases_delta'] for r in rows),
            'steady_missing_drive_steps': source['steady_missing_drive_steps'],
            'native_input_resyncs': source['max_reported_resyncs'],
            'invalid_packets': source['max_invalid_packets'],
            'clipped_samples': source['max_clipped_samples'],
            'native_processing_max_ms': source['max_native_processing_ms'],
            'process_observations': memory,
        }
    tools = ['benchmark_scheduling.py', 'monitor_profile.py', 'assess_scheduling.py',
             'plot_scheduling.py', 'summarize_profile.py', 'check_native.py']
    artifacts = [p for p in root.rglob('*') if p.is_file() and
                 (p.suffix in ['.json', '.jsonl', '.log', '.csv', '.png', '.svg']) and
                 p.name != 'assessment.json']
    result = {
        'date': manifest['date'],
        'decision': '6 ms / 60 ms trial rejected as default; keep original cadence, idle release and accounting',
        'final_default_decision': decision,
        'provenance': manifest,
        'headless_screen': [json.loads((root / d / 'summary.json').read_text())
                            for d in ['screen-1', 'screen-2', 'selected-bridge']],
        'audio_forcing_regression': json.loads((root / 'forcing/native-check.json').read_text()),
        'checks': json.loads((root / 'checks.json').read_text()),
        'final_checks': json.loads((root / 'final-checks.json').read_text()),
        'trial_control_checks': json.loads((root / 'debug-check.json').read_text()),
        'cleanup': json.loads((root / 'cleanup.json').read_text()),
        'profile_sources': sources,
        'full_input_to_visible_response_measured': False,
        'phase_4_latency_gate_passed': False,
        'historical_strict_deadline_compression_guards': 'Still failed; unchanged physical model',
        'limitations': [
            'Headless screen isolates wait policy/grouping; historical full-app runs are not controlled A/B pairs',
            'Input timing starts at native delivery and excludes hardware, filter, liquid response and presentation',
            'Worker headroom covers measured batch work / physical time, excluding UI/raster/device and timer waiting',
            'Worker p95 samples display-observed batches; cumulative maxima cover all batches since world reset including warmup',
            'Regular process RSS samples do not establish leak freedom; source labels follow latest input reports',
            'No faster transducer or smaller plugin input buffer was introduced',
            'Sustained populations measure the archived 6 ms / 60 ms trial, not the restored default cadence',
            'Restored defaults plus idle release have lifecycle/smoke checks, not a new five-minute profile',
        ],
        'analysis_tool_hashes': {f'tools/audio_probe/{name}': sha(Path('tools/audio_probe') / name) for name in tools},
        'raw_artifact_hashes': {str(p): sha(p) for p in sorted(artifacts)},
    }
    (root / 'assessment.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({kind: {k: v for k, v in data.items() if k != 'windows'}
                      for kind, data in sources.items()}, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    assess(p.parse_args().output)
