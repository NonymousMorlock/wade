#!/usr/bin/env python3
"""Isolate OpenMP idle waiting and batch size without changing fluid substeps.

Each case runs in a fresh process (OpenMP reads its environment at load time).
This headless screen is not a Flutter or end-to-end latency measurement.
"""
import argparse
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


def percentile(values, q):
    if not values or not all(math.isfinite(v) for v in values):
        raise ValueError('Empty or nonfinite measurements')
    return sorted(values)[round((len(values) - 1) * q)]


def case(root, library, name, duration):
    soft = name.startswith('soft')
    small = name.endswith('-6ms')
    lib = C.CDLL(str(library.resolve()))
    lib.wade_create.argtypes = [C.c_double] * 3
    lib.wade_create.restype = C.c_void_p
    lib.wade_advance.argtypes = [C.c_void_p, C.c_uint32]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    gomp = C.CDLL('libgomp.so.1')
    gomp.omp_pause_resource.argtypes = [C.c_int, C.c_int]
    assert lib.wade_abi_version() == 2
    world = lib.wade_create(1e-6, 6, 6)
    assert world
    info, particles = Snapshot(), (Particle * 935)()
    rows = []
    windows = []
    total_steps = round(duration / .003)
    try:
        # Identical settling before every timed experiment; no external drive.
        for i in range(0, 500, 12):
            assert lib.wade_advance(world, min(12, 500 - i)) == 0
        if soft:
            assert gomp.omp_pause_resource(1, gomp.omp_get_initial_device()) == 0
        start = time.monotonic()
        cpu = time.process_time()
        previous = 0
        tick = 0
        window_start, window_cpu, window_work = start, cpu, 0
        while previous < total_steps:
            tick += 1
            target = min(total_steps, tick * 2 if small else tick * 100 // 9)
            begin = previous * .003 if small else (tick - 1) / 30
            deadline = target * .003 if small else tick / 30
            delay = start + begin - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            before = time.monotonic()
            assert lib.wade_advance(world, target - previous) == 0
            if soft:
                assert gomp.omp_pause_resource(1, gomp.omp_get_initial_device()) == 0
            assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0
            after = time.monotonic()
            work = after - before
            rows.append([target * .003, work * 1000,
                         max(0, after - start - deadline) * 1000,
                         max(0, before - start - begin) * 1000,
                         info.energy, info.compression])
            window_work += work
            if after - window_start >= 1:
                current_cpu = time.process_time()
                windows.append({'wall_s': after - window_start,
                                'cpu_percent': 100 * (current_cpu - window_cpu) / (after - window_start),
                                'work_fraction': window_work / (after - window_start)})
                window_start, window_cpu, window_work = after, current_cpu, 0
            previous = target
        elapsed = time.monotonic() - start
        used_cpu = time.process_time() - cpu
        assert info.step == total_steps + 500 and info.escaped == 0
        assert all(math.isfinite(p.speed) for p in particles)
        result = {'case': name, 'simulated_s': total_steps * .003, 'wall_s': elapsed,
                  'cpu_percent': used_cpu / elapsed * 100,
                  'capacity_from_work': total_steps * .003 / sum(r[1] / 1000 for r in rows),
                  'work_p95_ms': percentile([r[1] for r in rows], .95),
                  'debt_max_ms': max(r[2] for r in rows),
                  'late_wake_max_ms': max(r[3] for r in rows),
                  'sampled_max_compression': max(r[5] for r in rows),
                  'final_energy_j': info.energy,
                  'final_particles_sha256': hashlib.sha256(bytes(particles)).hexdigest(),
                  'windows': windows,
                  'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest(),
                  'environment': {k: os.environ.get(k) for k in ['OMP_WAIT_POLICY', 'GOMP_SPINCOUNT']},
                  'batch_ms': 6 if small else 1000 / 30,
                  'soft_pause_call_after_ffi': soft, 'escaped': info.escaped}
        with (root / f'{name}.csv').open('w') as stream:
            writer = csv.writer(stream)
            writer.writerow(['simulation_s', 'work_ms', 'debt_ms', 'late_wake_ms', 'energy_j', 'compression'])
            writer.writerows(rows)
        (root / f'{name}.json').write_text(json.dumps(result, indent=2) + '\n')
    finally:
        lib.wade_destroy(world)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    p.add_argument('--duration', type=float, default=12)
    p.add_argument('--case', choices=['default-33ms', 'passive-33ms', 'soft-33ms', 'default-6ms', 'soft-6ms'])
    p.add_argument('--cases', nargs='+', default=['default-33ms', 'passive-33ms', 'soft-33ms', 'default-6ms', 'soft-6ms'],
                   choices=['default-33ms', 'passive-33ms', 'soft-33ms', 'default-6ms', 'soft-6ms'])
    a = p.parse_args()
    if not math.isfinite(a.duration) or a.duration < 3:
        p.error('duration must be at least three seconds')
    a.output.mkdir(parents=True, exist_ok=True)
    if a.case:
        case(a.output, a.library, a.case, a.duration)
        return
    results = []
    for name in a.cases:
        if (a.output / f'{name}.json').exists():
            raise FileExistsError(f'Refusing to overwrite {name}')
        env = dict(os.environ)
        env.pop('OMP_WAIT_POLICY', None)
        env.pop('GOMP_SPINCOUNT', None)
        if name.startswith('passive'):
            env['OMP_WAIT_POLICY'] = 'PASSIVE'
        command = [sys.executable, __file__, str(a.output), '--library', str(a.library),
                   '--duration', str(a.duration), '--case', name]
        with (a.output / f'{name}.log').open('w') as stream:
            subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)
        row = json.loads((a.output / f'{name}.json').read_text())
        results.append(row)
        print(json.dumps({k: v for k, v in row.items() if k != 'windows'}), flush=True)
    # Grouping/wait policy must preserve the same physical experiment.
    # OpenMP reductions may change rounding; compare energy with existing ABI tolerance.
    assert max(r['final_energy_j'] for r in results) - min(r['final_energy_j'] for r in results) < 1e-6
    (a.output / 'summary.json').write_text(json.dumps({
        'method': __doc__, 'platform': platform.platform(), 'cases': results,
        'physics_energy_tolerance_j': 1e-6, 'same_physical_steps': True,
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
