#!/usr/bin/env python3
"""Compare coded source PCM with actual mixer and loopback recorder streams.

Requires NumPy. This measures a controlled Linux loopback, not acoustic or
ADC/DAC latency and not a universal guarantee for other hardware/backends.
"""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np


def alignment(reference, measured):
    # The broadband pilot makes alignment unambiguous even in silent segments.
    a, b = np.diff(measured), np.diff(reference)
    n = 1 << (len(a)+len(b)-1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(a, n)*np.conj(np.fft.rfft(b, n)), n)
    at = int(np.argmax(corr))
    lag = at if at < len(a) else at-n
    first, end = max(0, -lag), min(len(reference), len(measured)-lag)
    x, y = reference[first:end], measured[first+lag:end+lag]
    if len(x) < len(reference)*.99 or not np.isfinite(y).all():
        raise ValueError('Missing capture coverage or nonfinite PCM')
    gain = float(np.dot(x, y)/np.dot(x, x))
    residual = y-gain*x
    normalized_rms = float(np.linalg.norm(residual)/np.linalg.norm(y))
    max_error = float(np.max(np.abs(residual)))
    return {'lag_frames': lag, 'compared_frames': len(x), 'gain': gain,
        'normalized_rms_error': normalized_rms,
        'max_sample_error': max_error,
        'passed': normalized_rms < .001 and max_error < .001 and .1 < gain < 2}


def assess(root):
    ref = np.fromfile(root/'fixture.f32le', dtype='<f4').reshape(-1, 2).astype(float)
    mixer = np.fromfile(root/'mixer.f32le', dtype='<f4').reshape(-1, 2).astype(float)
    mic = np.fromfile(root/'microphone.f32le', dtype='<f4').astype(float)
    if not len(mixer) or not len(mic) or not np.isfinite(ref).all():
        raise ValueError('Empty or invalid measurements')
    results = {'mixer_left': alignment(ref[:, 0], mixer[:, 0]),
        'mixer_right': alignment(ref[:, 1], mixer[:, 1]),
        'microphone_mono': alignment(ref.mean(axis=1), mic)}
    data = json.loads((root/'capture.json').read_text())
    arrivals = {}
    for source, channels in [(1, 1), (2, 2)]:
        rows = [r for r in data['arrivals'] if r['source'] == source]
        if len(rows) < 10:
            raise ValueError('Insufficient callback population')
        times = np.array([r['micros'] for r in rows])
        sizes = np.array([r['bytes']//(4*channels) for r in rows])
        arrivals[str(source)] = {'callbacks': len(rows), 'frames': int(sizes.sum()),
            'chunk_frames_min': int(sizes.min()), 'chunk_frames_max': int(sizes.max()),
            'interval_p95_ms': float(np.percentile(np.diff(times)/1000, 95)),
            'interval_max_ms': float(np.max(np.diff(times)/1000))}
    summary = {'passed': all(r['passed'] for r in results.values()),
        'method': __doc__, 'comparisons': results, 'delivery': arrivals,
        'sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (root/'fixture.f32le', root/'mixer.f32le', root/'microphone.f32le')}}
    (root/'assessment.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary, indent=2))
    if not summary['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    assess(p.parse_args().output)
