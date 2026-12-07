#!/usr/bin/env python3
"""Pair wait policies on identical physics with one deliberately contended CPU.

Only child processes change their affinity. Select four distinct physical cores
and bind the OpenMP team to four logical CPUs. One CPU-bound helper shares the
last CPU during batches 61..90. This is a sensitivity test, separate from the
unbound Flutter profiles. Each case starts a fresh process and native world.
"""
import argparse
import csv
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fluid_probe'))
from test_bridge import Particle, Snapshot


def physical_cpus():
    cores = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        topology = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
        key = tuple((topology / k).read_text().strip() for k in ('physical_package_id', 'core_id'))
        cores.setdefault(key, cpu)
    if len(cores) < 4:
        raise RuntimeError('This four-core control needs four available physical cores')
    return list(cores.values())[:4]


def contender(cpu, parent):
    os.sched_setaffinity(0, {cpu})
    active = True

    def stop(*_):
        nonlocal active
        active = False

    signal.signal(signal.SIGUSR1, stop)
    print('ready', flush=True)
    if sys.stdin.readline().strip() != 'start':
        return
    print('active', flush=True)
    start = time.thread_time()
    masks = set()
    while active:
        # Sample the solver team while the helper occupies its assigned CPU.
        for path in Path(f'/proc/{parent}/task').glob('*/status'):
            try:
                status = path.read_text()
                masks.update(line.split()[-1] for line in status.splitlines() if line.startswith('Cpus_allowed_list:'))
            except (FileNotFoundError, ProcessLookupError):
                pass
        until = time.thread_time() + .015
        while active and time.thread_time() < until:
            pass
    print(json.dumps({'cpu_s': time.thread_time() - start, 'observed_affinity_masks': sorted(masks)}), flush=True)


def trial(root, cpus, library):
    os.sched_setaffinity(0, cpus)
    helper = subprocess.Popen([sys.executable, __file__, '--contender', str(cpus[-1]), str(os.getpid())],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        if helper.stdout.readline().strip() != 'ready':
            raise RuntimeError('Contention helper failed')
        lib = C.CDLL(str(library.resolve()))
        lib.wade_create.argtypes = [C.c_double] * 3
        lib.wade_create.restype = C.c_void_p
        lib.wade_advance_timed.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_double),
                                          C.POINTER(C.c_int64), C.c_uint32]
        lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
        lib.wade_destroy.argtypes = [C.c_void_p]
        world = lib.wade_create(1e-6, 6, 6)
        assert world
        times, info, particles = (C.c_int64 * 4)(), Snapshot(), (Particle * 935)()
        digest = hashlib.sha256()
        try:
            for i in range(0, 500, 12):
                assert lib.wade_advance_timed(world, min(12, 500 - i), None, times, 4) == 0
            start = time.monotonic()
            with (root / 'batches.csv').open('x') as out:
                rows = csv.writer(out)
                rows.writerow(['batch', 'contended', 'solver_ms', 'solver_cpu_ms', 'release_ms', 'debt_ms'])
                for batch in range(150):
                    scheduled = start + batch / 30
                    if scheduled > time.monotonic():
                        time.sleep(max(0, scheduled - time.monotonic()))
                    if batch == 60:
                        helper.stdin.write('start\n')
                        helper.stdin.flush()
                        assert helper.stdout.readline().strip() == 'active'
                    if batch == 90:
                        helper.send_signal(signal.SIGUSR1)
                        control = json.loads(helper.stdout.readline())
                        assert helper.wait(timeout=5) == 0
                    steps = (batch + 1) * 100 // 9 - batch * 100 // 9
                    assert lib.wade_advance_timed(world, steps, None, times, 4) == 0
                    assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0
                    assert info.escaped == 0
                    rows.writerow([batch + 1, int(60 <= batch < 90), times[0] / 1e6, times[1] / 1e6,
                                   times[2] / 1e6, 1000 * max(0, time.monotonic() - scheduled - 1 / 30)])
                    digest.update(bytes(particles))
                    digest.update(bytes(info))
        finally:
            lib.wade_destroy(world)
    finally:
        if helper.poll() is None:
            helper.terminate()
            helper.wait(timeout=5)
    if str(cpus[-1]) not in control['observed_affinity_masks'] or control['cpu_s'] <= 0:
        raise ValueError('Contender did not observe a solver thread on the shared CPU')
    result = {'cpus': cpus, 'contender': control, 'spin': os.environ.get('GOMP_SPINCOUNT'),
              'snapshot_sha256': digest.hexdigest(), 'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest()}
    (root / 'result.json').write_text(json.dumps(result, indent=2) + '\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path, nargs='?')
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    p.add_argument('--contender', type=int, nargs=2)
    p.add_argument('--trial', type=int, nargs=4)
    a = p.parse_args()
    if a.contender:
        contender(*a.contender)
        return
    if a.output is None:
        p.error('Output directory required')
    a.output.mkdir(parents=True, exist_ok=False)
    if a.trial:
        trial(a.output, a.trial, a.library)
        return
    cpus = physical_cpus()
    digests = set()
    for i, spin in enumerate([None, 10000, 10000, None]):
        env = dict(os.environ, GOMP_CPU_AFFINITY=' '.join(map(str, cpus)), OMP_PROC_BIND='true')
        for k in ('GOMP_SPINCOUNT', 'OMP_WAIT_POLICY', 'OMP_PLACES'):
            env.pop(k, None)
        if spin is not None:
            env['GOMP_SPINCOUNT'] = str(spin)
        root = a.output / f'{i + 1}-{spin or "default"}'
        subprocess.run([sys.executable, __file__, str(root), '--library', str(a.library), '--trial', *map(str, cpus)],
                       env=env, check=True)
        digests.add(json.loads((root / 'result.json').read_text())['snapshot_sha256'])
    if len(digests) != 1:
        raise ValueError('Contention or wait policy changed physical output')


if __name__ == '__main__':
    main()
