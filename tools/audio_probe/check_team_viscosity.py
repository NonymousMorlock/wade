#!/usr/bin/env python3
"""Replay the three PCM viscosity controls at two threads against four-thread traces."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

from probe_team_size import environment, physical_cpus, physics, sha


def run(reference, output, library):
    output.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(reference / 'drive.csv', output / 'drive.csv')
    cpus = physical_cpus()
    env = environment(cpus, 2, False)
    env['WADE_PHASE_DIR'] = str(output.resolve())
    script = Path(__file__).with_name('check_native.py')
    with (output / 'run.log').open('x') as log:
        subprocess.run([sys.executable, str(script), str(output), '--library', str(library),
                        '--reference', str(script.with_name('reference_results.json'))],
                       check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    result = json.loads((output / 'native-check.json').read_text())
    for i, case in enumerate(result['cases'], 1):
        name = f'world-{i}'
        settings = name + '.json'
        if (reference / settings).read_bytes() != (output / settings).read_bytes():
            raise ValueError(f'World settings changed for {name}')
        snapshots = name + '-snapshots.csv'
        expected = (reference / snapshots).read_bytes()
        if (output / snapshots).read_bytes() != expected:
            raise ValueError(f'Snapshot sequence changed for {name}')
        with (output / snapshots).open() as stream:
            endpoints = [int(row['step']) for row in csv.DictReader(stream) if int(row['step']) > 0]
        if len(endpoints) != 1000 or endpoints[-1] != 12500:
            raise ValueError('Expected 36 seconds of forcing after 500 settle steps')
        case.update(physics(output / (name + '-steps.csv'), reference / settings, endpoints[-1], 2),
                    driven_snapshots=len(endpoints), snapshot_trace_sha256=sha(expected))
    (output / 'comparison.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('reference', type=Path, help='Archived four-thread three-material phase controls')
    p.add_argument('output', type=Path)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_phase_probe.so'))
    args = p.parse_args()
    run(args.reference, args.output, args.library)
