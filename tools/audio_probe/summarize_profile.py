#!/usr/bin/env python3
"""Summarize logged profile windows bracketed by live audio reports."""
import argparse
import json
import math
from pathlib import Path


def summarize(root, minimum_seconds=0):
    lines = (root/'profile-final.log').read_text().splitlines()
    audio, metrics = [], []
    source = None
    session = None
    for number, line in enumerate(lines):
        if 'WADE_AUDIO ' in line:
            row = json.loads(line.split('WADE_AUDIO ', 1)[1])
            row['line'] = number
            audio.append(row)
            source, session = row['source'], row['session']
        elif 'WADE_METRICS ' in line:
            row = json.loads(line.split('WADE_METRICS ', 1)[1])
            row.update(line=number, source=source, session=session)
            metrics.append(row)
    results = {}
    for kind in ['music', 'microphone']:
        samples = [r for r in audio if r['source'] == kind]
        if not samples:
            raise ValueError(f'No {kind} input observations')
        # Whole metric windows must be bracketed by active reports from the
        # same session, and exclude common settling/first-window warmup. This
        # also excludes EOF windows after the final active input report.
        epochs = []
        for sample in samples:
            if not epochs or sample.get('epoch') != epochs[-1][-1].get('epoch') or sample['frames'] < epochs[-1][-1]['frames'] or (
                    sample['micros']-epochs[-1][-1]['micros'] > 3000000):
                epochs.append([])
            epochs[-1].append(sample)
        windows = []
        epoch_seconds = []
        for epoch in epochs:
            first, last = epoch[0]['line'], epoch[-1]['line']
            candidates = [r for r in metrics if first < r['line'] < last and
                r['source'] == kind]
            # Skip the first metric end after source delivery begins. Later
            # windows start after that end and are completely inside the epoch.
            duration = 0
            for previous, row in zip(candidates, candidates[1:]):
                if row['simulation_s'] > 8:
                    window = dict(row)
                    window['missing_drive_delta'] = max(0,
                        row['missing_drive_steps'] - previous['missing_drive_steps'])
                    window['simulation_advanced_s'] = row['simulation_s'] - previous['simulation_s']
                    window['worker_rebases_delta'] = row['drive_clock_resyncs'] - previous['drive_clock_resyncs']
                    windows.append(window)
                    duration += row['seconds']
            epoch_seconds.append(duration)
        if not windows:
            raise ValueError(f'No bracketed steady {kind} metric windows')
        seconds = sum(r['seconds'] for r in windows)
        longest = max(epoch_seconds)
        if longest < minimum_seconds:
            raise ValueError(f'{kind}: longest uninterrupted steady population is {longest:.3f}s; need {minimum_seconds}s')
        for row in windows:
            for field in ['seconds', 'scene_fps', 'worker_p95_ms', 'raster_p95_ms',
                          'input_bin_age_estimate_p95_ms']:
                if row.get(field) is None or not math.isfinite(row[field]):
                    raise ValueError(f'Empty/non-finite {kind} timing: {field}')
        results[kind] = {'observed_seconds': seconds, 'longest_steady_epoch_seconds': longest,
            'windows': windows,
            'weighted_scene_fps': sum(r['seconds']*r['scene_fps'] for r in windows)/seconds,
            'input_reports': samples,
            'max_reported_resyncs': max(r['resyncs'] for r in samples),
            'max_clipped_samples': max(r['clipped_samples'] for r in samples),
            'steady_missing_drive_steps': sum(r['missing_drive_delta'] for r in windows),
            'max_worker_clock_resyncs': max(r['drive_clock_resyncs'] for r in windows)}
        if all(r.get('transport') == 'native' for r in samples):
            results[kind].update(
                transport='native',
                max_native_processing_ms=max(r['native_processing_max_ms'] for r in samples),
                max_invalid_packets=max(r['invalid_packets'] for r in samples),
                max_history_evictions=max(r['history_evictions'] for r in samples))
            if any('worker_accounting_complete' in r for r in windows):
                for row in windows:
                    if not row.get('worker_accounting_complete') or row.get('worker_all_batches', 0) <= 0:
                        raise ValueError(f'Incomplete {kind} worker accounting')
                    if not math.isfinite(row['worker_headroom']):
                        raise ValueError(f'Nonfinite {kind} worker headroom')
                results[kind].update(
                    min_worker_headroom=min(r['worker_headroom'] for r in windows),
                    max_all_batch_debt_ms=max(r['worker_worst_debt_ms'] for r in windows),
                    max_all_batch_work_ms=max(r['worker_worst_work_ms'] for r in windows),
                    max_all_batch_wake_ms=max(r['worker_worst_wake_ms'] for r in windows))
        else:
            results[kind].update(
                max_processing_p95_ms=max(r['processing_p95_ms'] for r in samples),
                max_reported_dropped_steps=max(r['dropped_drive_steps'] for r in samples))
    summary = {'method': __doc__, 'sources': results, 'minimum_steady_seconds': minimum_seconds,
        'limitations': [
            'Input-bin age is arrival-anchored and excludes DSP/device/fluid response',
            'Native delivery time/frame sequence starts at the plugin hook, not ADC/DAC',
            'History evictions count old bins, not dropped device frames',
            'Logs include controls and startup; all raw windows are preserved'],
        'all_metrics': metrics}
    (root/'profile-summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps({kind: {k:v for k,v in row.items() if k not in ['windows','input_reports']}
        for kind, row in results.items()}, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--minimum-seconds', type=float, default=0)
    a = p.parse_args()
    summarize(a.output, a.minimum_seconds)
