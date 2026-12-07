#!/usr/bin/env python3
"""Replay fixed forcing with one worker on a competing logical CPU or its SMT sibling."""
import argparse
from contextlib import contextmanager
import csv
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fluid_probe'))
from assess_members import ledger, measured_regions
from probe_solver_contention import physical_cpus
from replay_phase_trace import replay


def placements():
    cpus = physical_cpus()
    shared = cpus[-1]
    core = Path(f'/sys/devices/system/cpu/cpu{shared}/topology')
    siblings = []
    for cpu in sorted(os.sched_getaffinity(0) - set(cpus)):
        topology = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
        if all((core / k).read_text() == (topology / k).read_text() for k in ('core_id', 'physical_package_id')):
            siblings.append(cpu)
    if not siblings:
        raise ValueError('The fourth core needs a second available hardware thread')
    return cpus, cpus[:-1] + [siblings[0]]


def signatures(path, steps):
    digest = hashlib.sha256()
    with path.open() as stream:
        count = 0
        for row in itertools.islice(csv.DictReader(stream), steps):
            count += 1
            if int(row['step']) != count:
                raise ValueError('Missing physical replay step')
            digest.update(bytes(int(row[k]) for k in ('p_iter', 'd_iter', 'v_iter')))
            digest.update(float(row['applied']).hex().encode() + b'\n')
    if count != steps:
        raise ValueError('Truncated replay')
    return digest.hexdigest()


@contextmanager
def competing_load(contender_cpu, cpus):
    if contender_cpu is None:
        yield None
        return
    helper = None
    load = {}
    try:
        helper = subprocess.Popen([sys.executable, str(Path(__file__).with_name('probe_solver_contention.py')),
                                   '--contender', str(contender_cpu), str(os.getpid())],
                                  text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        if helper.stdout.readline().strip() != 'ready':
            raise RuntimeError('Contention helper failed')
        helper.stdin.write('start\n')
        helper.stdin.flush()
        if helper.stdout.readline().strip() != 'active':
            raise RuntimeError('Contention helper did not start')
        yield load
        helper.send_signal(signal.SIGUSR1)
        load.update(json.loads(helper.stdout.readline()))
        if helper.wait(timeout=5) or load['cpu_s'] <= 0 or not set(map(str, cpus)) <= set(load['observed_affinity_masks']):
            raise ValueError('Helper failed to observe the bound team during contention')
    finally:
        if helper and helper.poll() is None:
            helper.terminate()
            helper.wait(timeout=5)


def trial(settings, root, library, cpus, contender_cpu, frames, warmup, member):
    with competing_load(contender_cpu, cpus) as load:
        replay(settings, library, root, frames, True)
    native = root / 'world-1-steps.csv'
    steps = frames * 100 // 9
    signature = signatures(native, steps)
    if signature != signatures(settings.with_name(settings.stem + '-steps.csv'), steps):
        raise ValueError('Applied forces or ordered iteration counts changed')
    with (root / 'replay.csv').open() as stream:
        solver = sorted(int(r['solver_ns']) for r in csv.DictReader(stream) if int(r['frame']) > warmup)
    if len(solver) != frames - warmup:
        raise ValueError('Replay timing population differs')
    replay_result = json.loads((root / 'result.json').read_text())
    result = dict(placement=cpus, contender_cpu=contender_cpu, helper=load,
                  library_sha256=replay_result['library_sha256'], source_sha256=replay_result['source_sha256'],
                  signature=signature, warmup_frames=warmup, verified_frames=frames, verified_steps=steps,
                  median_solver_ns=median(solver), p95_solver_ns=solver[math.ceil(.95 * len(solver))-1],
                  max_solver_ns=solver[-1], exceeded_budget=sum(n > 1e9/30 for n in solver))
    if member:
        def steady():
            for frame, rows in measured_regions(native, root / 'world-1-members.csv', frames):
                if any(r['cpu_begin'] != cpus[r['member']] or r['cpu_end'] != cpus[r['member']] for r in rows):
                    raise ValueError('Member CPU observations differ from requested placement')
                if frame > warmup:
                    yield rows
        result['members'] = ledger(steady())
    (root / 'placement.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def compare(args):
    direct, sibling = placements()
    args.output.mkdir(parents=True, exist_ok=False)
    # Reverse the order of probe types on the second pass. Both passes include
    # every load/placement combination, with the same warmup and input prefix.
    sequence = [('shared', False), ('sibling', True), ('shared', True), ('sibling', False)]
    results = []
    for repeat in range(2):
        for kind in (('phase', 'member') if repeat == 0 else ('member', 'phase')):
            for place, load in (sequence if repeat == 0 else reversed(sequence)):
                cpus = direct if place == 'shared' else sibling
                library = args.build / ('libwade_' + kind + '_probe.so')
                root = args.output / f'{repeat+1}-{kind}-{place}-{"busy" if load else "idle"}'
                env = os.environ.copy()
                for key in ('OMP_PLACES', 'OMP_WAIT_POLICY', 'GOMP_SPINCOUNT', 'OMP_THREAD_LIMIT'):
                    env.pop(key, None)
                env.update(OMP_PROC_BIND='true', GOMP_CPU_AFFINITY=' '.join(map(str, cpus)))
                cmd = [sys.executable, __file__, str(args.settings), str(root), '--trial', *map(str, cpus),
                       '--library', str(library), '--frames', str(args.frames), '--warmup', str(args.warmup)]
                if load:
                    cmd += ['--contender-cpu', str(direct[-1])]
                if kind == 'member':
                    cmd += ['--members']
                subprocess.run(cmd, check=True, env=env)
                result = json.loads((root / 'placement.json').read_text())
                result.update(probe=kind, place=place, repeat=repeat+1)
                results.append(result)
                print(root.name, round(result['median_solver_ns']/1e6, 2), 'ms', flush=True)
    if (len({r['signature'] for r in results}) != 1 or
            any(r['source_sha256'] != results[0]['source_sha256'] for r in results) or
            any(len({r['library_sha256'] for r in results if r['probe'] == probe}) != 1 for probe in ('phase', 'member'))):
        raise ValueError('Trial inputs, iterations or library identities differ')
    (args.output / 'comparison.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('settings', type=Path)
    p.add_argument('output', type=Path, help='Fresh directory for all per-trial traces')
    p.add_argument('--build', type=Path, default=Path('.local/fluid_probe/flutter/lib'))
    p.add_argument('--frames', type=int, default=240)
    p.add_argument('--warmup', type=int, default=90)
    p.add_argument('--trial', nargs=4, type=int, help=argparse.SUPPRESS)
    p.add_argument('--library', type=Path, help=argparse.SUPPRESS)
    p.add_argument('--contender-cpu', type=int, help=argparse.SUPPRESS)
    p.add_argument('--members', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    if not 0 <= a.warmup < a.frames:
        p.error('Expected 0 <= warmup < frames')
    if a.trial:
        trial(a.settings, a.output, a.library, a.trial, a.contender_cpu, a.frames, a.warmup, a.members)
    else:
        compare(a)
