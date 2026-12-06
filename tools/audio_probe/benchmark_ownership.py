#!/usr/bin/env python3
"""Compare native ownership at unchanged physics; not an app latency test.

Each case is a fresh process. --migrate alternates two persistent caller threads
(one synchronous advance+snapshot per caller), exposing execution identity without
per-batch thread creation. Both dispatch overheads are included in measured work.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fluid_probe'))
from test_bridge import Particle, Snapshot

MODES = {'isolate': 0, 'owner-release': 1, 'owner-retained': 2}


def percentile(values, q):
    if not values or not all(math.isfinite(v) for v in values):
        raise ValueError('Empty or nonfinite measurements')
    return sorted(values)[round((len(values) - 1) * q)]


def run(a):
    lib = C.CDLL(str(a.library.resolve()))
    lib.wade_create_execution.argtypes = [C.c_double] * 3 + [C.c_uint32]
    lib.wade_create_execution.restype = C.c_void_p
    lib.wade_advance.argtypes = [C.c_void_p, C.c_uint32]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_thread_stats.argtypes = [C.c_void_p, C.POINTER(C.c_uint64), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    assert lib.wade_abi_version() == 2
    world = lib.wade_create_execution(1e-6, 6, 6, MODES[a.case_mode])
    assert world
    info, particles, stats = Snapshot(), (Particle * 935)(), (C.c_uint64 * 6)()
    callers = [ThreadPoolExecutor(max_workers=1) for _ in range(2)] if a.migrate else []
    rows = []

    def advance(steps):
        assert lib.wade_advance(world, steps) == 0
        assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0

    try:
        for i in range(0, 500, 12):
            advance(min(12, 500 - i))
        start, cpu = time.monotonic(), time.process_time()
        total_steps, previous, tick = round(a.duration / .003), 0, 0
        while previous < total_steps:
            tick += 1
            target = min(total_steps, tick * a.case_steps if a.case_steps else tick * 100 // 9)
            begin = previous * .003 if a.case_steps else (tick - 1) / 30
            deadline = target * .003 if a.case_steps else tick / 30
            delay = start + begin - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            before = time.monotonic()
            if callers:
                callers[tick % 2].submit(advance, target - previous).result()
            else:
                advance(target - previous)
            after = time.monotonic()
            rows.append([target * .003, (after - before) * 1000,
                         max(0, after - start - deadline) * 1000,
                         max(0, before - start - begin) * 1000,
                         info.energy, info.compression])
            previous = target
        elapsed, used_cpu = time.monotonic() - start, time.process_time() - cpu
        assert info.step == total_steps + 500 and info.escaped == 0
        assert all(math.isfinite(v) for p in particles for v in (p.x, p.y, p.z, p.speed))
        assert lib.wade_thread_stats(world, stats, 6) == 0
        if a.case_mode != 'isolate':
            assert stats[2] == 0 and stats[3] == stats[4] and stats[4] != stats[5]
        if a.migrate:
            assert stats[1] >= tick - 1, 'Caller migration was not exercised'
            if a.case_mode == 'isolate':
                assert stats[2] == stats[1]
        return {'mode': a.case_mode, 'steps': a.case_steps, 'migrating_callers': a.migrate,
                'simulated_s': total_steps * .003, 'wall_s': elapsed, 'batches': tick,
                'cpu_percent': 100 * used_cpu / elapsed,
                'capacity_from_work': total_steps * .003 / sum(r[1] / 1000 for r in rows),
                'work_p95_ms': percentile([r[1] for r in rows], .95),
                'debt_max_ms': max(r[2] for r in rows), 'wake_max_ms': max(r[3] for r in rows),
                'sampled_max_compression': max(r[5] for r in rows),
                'final_energy_j': info.energy,
                'final_particles_sha256': hashlib.sha256(bytes(particles)).hexdigest(),
                'thread_stats': dict(zip(['calls', 'caller_changes', 'execution_changes',
                                         'first_execution_tid', 'last_execution_tid', 'last_caller_tid'], stats)),
                'library_sha256': hashlib.sha256(a.library.read_bytes()).hexdigest(),
                'environment': {k: os.environ.get(k) for k in ['OMP_WAIT_POLICY', 'GOMP_SPINCOUNT']},
                'escaped': info.escaped}, rows
    finally:
        for caller in callers:
            caller.shutdown()
        lib.wade_destroy(world)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    p.add_argument('--duration', type=float, default=9)
    p.add_argument('--modes', nargs='+', choices=MODES, default=list(MODES))
    p.add_argument('--steps', nargs='+', type=int, default=[0, 2, 4, 6])
    p.add_argument('--migrate', action='store_true')
    p.add_argument('--spin-count', type=int, help='Unset by default; fresh-process GOMP_SPINCOUNT override')
    p.add_argument('--case-mode', choices=MODES)
    p.add_argument('--case-steps', type=int, default=0)
    a = p.parse_args()
    if not math.isfinite(a.duration) or a.duration < 3:
        p.error('duration must be at least three seconds')
    if any(n < 0 or n > 12 for n in a.steps + [a.case_steps]):
        p.error('steps must be 0 (exact 30 Hz cadence) or 1..12')
    if a.spin_count is not None and a.spin_count < 0:
        p.error('spin-count must be nonnegative')
    a.output.mkdir(parents=True, exist_ok=True)
    if a.case_mode:
        row, samples = run(a)
        name = f'{a.case_mode}-{a.case_steps}'
        with (a.output / f'{name}.csv').open('x') as stream:
            writer = csv.writer(stream)
            writer.writerow(['simulation_s', 'work_ms', 'debt_ms', 'wake_ms', 'energy_j', 'compression'])
            writer.writerows(samples)
        with (a.output / f'{name}.json').open('x') as stream:
            stream.write(json.dumps(row, indent=2) + '\n')
        return
    results = []
    for steps in a.steps:
        for mode in a.modes:
            name = f'{mode}-{steps}'
            if any((a.output / f'{name}.{ext}').exists() for ext in ['json', 'csv', 'log']):
                raise FileExistsError(name)
            env = dict(os.environ)
            for k in ['OMP_WAIT_POLICY', 'GOMP_SPINCOUNT']:
                env.pop(k, None)
            if a.spin_count is not None:
                env['GOMP_SPINCOUNT'] = str(a.spin_count)
            command = [sys.executable, __file__, str(a.output), '--library', str(a.library),
                       '--duration', str(a.duration), '--case-mode', mode, '--case-steps', str(steps)]
            if a.migrate:
                command.append('--migrate')
            with (a.output / f'{name}.log').open('x') as stream:
                subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)
            row = json.loads((a.output / f'{name}.json').read_text())
            results.append(row)
            print(json.dumps(row), flush=True)
    assert max(r['final_energy_j'] for r in results) - min(r['final_energy_j'] for r in results) < 1e-6
    with (a.output / 'summary.json').open('x') as stream:
        stream.write(json.dumps({'method': __doc__, 'platform': platform.platform(), 'cases': results,
                                 'commands': sys.argv,
                                 'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                 'energy_tolerance_j': 1e-6}, indent=2) + '\n')


if __name__ == '__main__':
    main()
