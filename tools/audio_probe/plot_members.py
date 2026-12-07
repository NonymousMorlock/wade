#!/usr/bin/env python3
"""Plot measured callback scheduling and the matched, four-thread placement trials."""
import argparse
import json
from pathlib import Path
import matplotlib.pyplot as plt


def plot(profiles, controls, output):
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 5))
    colors = ['#496c87', '#47925f', '#b24d32', '#7b6598', '#c4aa7a', '#8e969c', '#d2d6d9']
    labels = ['Before callback measurement', 'On CPU', 'Runnable, waiting for CPU',
              'Other off-CPU estimate', 'Counter uncertainty', 'After callback body', 'Other solver time']
    for i, p in enumerate(profiles):
        worst = p['worst']
        peak = p['peaks'][str(worst['frame'])]
        latest = peak['latest_body']
        ns = [latest[k] for k in ('enter_ns', 'cpu_lower_ns', 'queue_lower_ns', 'residual_lower_ns',
                                  'uncertain_ns', 'tail_ns')] + [worst['solver_ns'] - peak['region_ns']]
        bottom = 0
        for label, color, value in zip(labels, colors, ns, strict=True):
            left.bar(i, value/1e6, bottom=bottom, color=color, label=label if i == 0 else None, width=.52)
            bottom += value/1e6
        left.text(i, bottom, f'{bottom:.1f} ms', ha='center', va='bottom')
    left.set_xticks(range(len(profiles)), [p['source'].capitalize() for p in profiles])
    left.set_ylabel('Elapsed time (ms)')
    left.set_title('Slowest live batch\nLast-finishing worker in each slow region', fontsize=11)
    left.set_ylim(0, max(p['worst']['solver_ns']/1e6 for p in profiles)*1.17)
    for probe, marker, offset in [('member', 'o', -.10), ('phase', 's', .10)]:
        for repeat in (1, 2):
            subset = [r for r in controls if r['repeat'] == repeat and r['probe']==probe]
            points = [next(r['median_solver_ns']/1e6 for r in subset if r['place']==placement and
                           (r['contender_cpu'] is not None)==busy)
                      for busy in (False, True) for placement in ('shared', 'sibling')]
            right.scatter([i+offset+(repeat-1.5)*.045 for i in range(4)], points,
                          color='#245b79' if probe=='phase' else '#b54728', marker=marker,
                          label=('Phase timers' if probe=='phase' else 'Member counters') if repeat==1 else None)
    right.axhline(100/3, ls=':', c='#333333', label='Batch budget')
    right.set_ylim(bottom=0)
    shared = next(r['placement'][-1] for r in controls if r['place'] == 'shared')
    sibling = next(r['placement'][-1] for r in controls if r['place'] == 'sibling')
    right.set_xticks(range(4), [f'CPU {cpu}\n{load}' for load in ('no helper', f'helper on {shared}')
                                for cpu in (shared, sibling)])
    right.set_title('Matched placement trials')
    right.set_ylabel('Median solver time (ms)')
    right.legend(loc='lower center', bbox_to_anchor=(.5,-.35), ncol=2, fontsize=9, frameon=False)
    left.legend(loc='upper center', bbox_to_anchor=(.5,-.12), ncol=2, fontsize=8, frameon=False)
    for ax in (left,right):
        ax.spines[['top','right']].set_visible(False)
    fig.subplots_adjust(left=.085,right=.98,bottom=.32,top=.9,wspace=.31)
    for ext in ('.png','.svg'):
        fig.savefig(output.with_suffix(ext), dpi=155)
    plt.close(fig)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('music', type=Path)
    p.add_argument('microphone', type=Path)
    p.add_argument('controls', type=Path)
    p.add_argument('output', type=Path)
    a = p.parse_args()
    plot([json.loads(f.read_text()) for f in (a.music, a.microphone)], json.loads(a.controls.read_text()), a.output)
