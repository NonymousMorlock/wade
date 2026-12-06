#!/usr/bin/env python3
"""Summarize logged profile windows bracketed by live audio reports."""
import argparse
import json
from pathlib import Path


def summarize(root):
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
            if not epochs or sample['frames'] < epochs[-1][-1]['frames'] or (
                    sample['micros']-epochs[-1][-1]['micros'] > 3000000):
                epochs.append([])
            epochs[-1].append(sample)
        windows = []
        for epoch in epochs:
            first, last = epoch[0]['line'], epoch[-1]['line']
            candidates = [r for r in metrics if first < r['line'] < last and
                r['source'] == kind]
            # Skip the first metric end after source delivery begins. Later
            # windows start after that end and are completely inside the epoch.
            windows.extend(r for r in candidates[1:] if r['simulation_s'] > 8)
        if not windows:
            raise ValueError(f'No bracketed steady {kind} metric windows')
        seconds = sum(r['seconds'] for r in windows)
        results[kind] = {'observed_seconds': seconds, 'windows': windows,
            'weighted_scene_fps': sum(r['seconds']*r['scene_fps'] for r in windows)/seconds,
            'input_reports': samples,
            'max_processing_p95_ms': max(r['processing_p95_ms'] for r in samples),
            'max_reported_resyncs': max(r['resyncs'] for r in samples),
            'max_reported_dropped_steps': max(r['dropped_drive_steps'] for r in samples),
            'max_clipped_samples': max(r['clipped_samples'] for r in samples)}
    summary = {'method': __doc__, 'sources': results,
        'limitations': ['Short prototype runs, not a five-minute audio soak',
            'Input-bin age is arrival-anchored and excludes DSP/device/fluid response',
            'Logs include controls and startup; all raw windows are preserved'],
        'all_metrics': metrics}
    (root/'profile-summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps({kind: {k:v for k,v in row.items() if k not in ['windows','input_reports']}
        for kind, row in results.items()}, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    summarize(p.parse_args().output)
