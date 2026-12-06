#!/usr/bin/env python3
"""Save scientific plots for the audio transducer, fluid response and profiling."""
import argparse
import csv
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def plot(root):
    out = root/'plots'
    out.mkdir(exist_ok=True)
    plt.style.use('dark_background')
    rows = list(csv.DictReader((root/'drive.csv').open()))
    t = np.array([float(r['time_s']) for r in rows])
    a = np.array([float(r['acceleration_m_s2']) for r in rows])
    if not len(t) or not np.isfinite(a).all():
        raise ValueError('Missing or nonfinite drive measurements')
    spectrum = np.abs(np.fft.rfft(a*np.hanning(len(a))))**2
    frequencies = np.fft.rfftfreq(len(a), .003)
    outside = float(spectrum[(frequencies < 4) | (frequencies > 8)].sum()/spectrum.sum())
    (root/'drive-spectrum.json').write_text(json.dumps({
        'window': 'Hann, complete 36 s fixture',
        'outside_4_8_hz_power_fraction': outside,
        'envelope_half_rise_ms': 1000*np.log(2)/(2*np.pi*2),
        'note': 'Finite-window engineering measurement, not a brick-wall band guarantee'}, indent=2)+'\n')
    fig, axes = plt.subplots(3, 1, figsize=(11, 9), sharex=True)
    axes[0].plot(t, a, lw=.7, color='#5bd3ed')
    axes[0].set_ylabel('Acceleration (m/s²)')
    axes[0].set_ylim(-6.3, 6.3)
    for nu, label, color in [(1e-6,'ν = 10⁻⁶ m²/s','#5bd3ed'),
            (1e-4,'ν = 10⁻⁴ m²/s','#ffca72'), (.01,'ν = 10⁻² m²/s','#c89afa')]:
        data = list(csv.DictReader((root/f'native-{nu:g}.csv').open()))
        times = [float(r['time_s']) for r in data]
        axes[1].plot(times, [float(r['kinetic_energy_j']) for r in data],
            label=label, color=color, lw=1)
        axes[2].plot(times, [100*float(r['mean_compression']) for r in data], color=color, lw=.8)
    axes[1].set_yscale('log')
    axes[1].set_ylabel('Kinetic energy (J)')
    axes[1].legend(ncol=3, fontsize=9)
    axes[2].axhline(.1, color='#ff8585', ls='--', label='Historical strict limit (0.1%)')
    axes[2].set_ylabel('Mean compression (%)')
    axes[2].set_xlabel('Simulation time after common settling (s)')
    axes[2].legend(fontsize=9)
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle('PCM level → 6 Hz virtual shaker → viscous fluid\n'
        '36 s generated stereo fixture · default gain 4 · 935 particles · 3 ms')
    fig.tight_layout()
    for ext in ['png','svg']:
        fig.savefig(out/f'fluid-response.{ext}', dpi=160)
    plt.close(fig)

    report = json.loads((root/'continuity/assessment.json').read_text())
    capture = json.loads((root/'continuity/capture.json').read_text())
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    labels = ['Mixer L', 'Mixer R', 'Capture mono']
    values = [report['comparisons'][k]['max_sample_error']
        for k in ['mixer_left','mixer_right','microphone_mono']]
    axes[0].bar(labels, values, color=['#5bd3ed','#ffca72','#c89afa'])
    axes[0].set_ylabel('Maximum sample residual after alignment/gain')
    axes[0].set_title('All 576,000 source frames compared')
    for source, label, color in [(1,'Recorder (2,048-frame chunks)','#c89afa'),
            (2,'Mixer (512-frame chunks)','#5bd3ed')]:
        times = np.array([r['micros'] for r in capture['arrivals'] if r['source']==source])
        axes[1].plot((times[1:]-times[0])/1e6, np.diff(times)/1000,
            '.', markersize=2, label=label, color=color)
    axes[1].set_ylabel('Callback interval (ms)')
    axes[1].set_xlabel('Time from first callback (s)')
    axes[1].legend(fontsize=8)
    axes[1].set_title('Delivery jitter is retained, including startup')
    fig.suptitle('Controlled Linux PCM continuity · coded stereo fixture\n'
        'This is sample continuity, not an ADC/DAC latency measurement')
    fig.tight_layout()
    for ext in ['png','svg']:
        fig.savefig(out/f'continuity.{ext}', dpi=160)
    plt.close(fig)

    summary_path = root/'profile-summary.json'
    if summary_path.exists():
        summary = json.loads(summary_path.read_text())
        fig, axes = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
        seconds = 0
        for source, color in [('music','#5bd3ed'), ('microphone','#c89afa')]:
            windows = summary['sources'][source]['windows']
            times = []
            for row in windows:
                seconds += row['seconds']
                times.append(seconds)
            axes[0].plot(times, [r['scene_fps'] for r in windows], 'o-', color=color, label=source)
            axes[1].plot(times, [r['input_bin_age_estimate_p95_ms'] for r in windows],
                'o-', color=color, label=source)
            axes[2].plot(times, [r['ui_p95_ms'] for r in windows], 'o-', color=color, label=f'{source} UI')
            axes[2].plot(times, [r['raster_p95_ms'] for r in windows], 'x--', color=color,
                label=f'{source} raster')
        axes[0].axhline(30, color='white', ls=':', alpha=.4)
        axes[0].set_ylim(25, 32)
        axes[0].set_ylabel('Scene frames/s')
        axes[0].legend()
        axes[1].set_ylabel('Estimated input-bin age p95 (ms)')
        axes[1].set_title('Excludes envelope, device and physical liquid response delay')
        axes[2].set_ylabel('Flutter time p95 (ms)')
        axes[2].set_xlabel('Accumulated accepted profile windows (s; sources are separate runs)')
        axes[2].legend(ncol=2)
        for ax in axes:
            ax.grid(alpha=.15)
        fig.suptitle('Linux audio-driven fluid prototype · final profile mode · 1280 × 720')
        fig.tight_layout()
        for ext in ['png','svg']:
            fig.savefig(out/f'profile.{ext}', dpi=160)
        plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    plot(p.parse_args().output)
