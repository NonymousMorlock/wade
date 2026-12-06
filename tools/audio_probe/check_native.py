#!/usr/bin/env python3
"""Check externally driven ABI guards and actual fluid response to PCM forcing."""
import argparse
import csv
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'fluid_probe'))
from test_bridge import Particle, Snapshot


def run(root, library, batch_steps=12, reference=None, execution=0):
    lib = C.CDLL(str(library.resolve()))
    lib.wade_create.argtypes = [C.c_double]*3
    lib.wade_create.restype = C.c_void_p
    lib.wade_create_execution.argtypes = [C.c_double]*3 + [C.c_uint32]
    lib.wade_create_execution.restype = C.c_void_p
    lib.wade_destroy.argtypes = [C.c_void_p]
    lib.wade_advance.argtypes = [C.c_void_p, C.c_uint32]
    lib.wade_advance_driven.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_double)]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    assert lib.wade_abi_version() == 2
    drive = [float(row['acceleration_m_s2']) for row in csv.DictReader((root/'drive.csv').open())]
    assert drive and all(math.isfinite(a) and abs(a) <= 6 for a in drive)
    results = []
    for nu in [1e-6, 1e-4, .01]:
        handle = lib.wade_create_execution(nu, 6, 6, execution)
        assert handle
        info, particles = Snapshot(), (Particle*935)()
        rows = []
        maximum_compression = 0
        before = time.monotonic()
        try:
            # Reject the WHOLE block before taking any step.
            for invalid in [float('nan'), float('inf'), -6.001, 6.001]:
                values = (C.c_double*2)(0, invalid)
                assert lib.wade_advance_driven(handle, 2, values) == -1
                assert lib.wade_snapshot(handle, C.byref(info), particles, 935) == 0
                assert info.step == 0
            assert lib.wade_advance_driven(handle, 1, None) == -1
            for i in range(0, 500, 12):
                # Even a full external drive must be ignored in settling.
                count = min(12, 500-i)
                assert lib.wade_advance_driven(handle, count, (C.c_double*count)(*[6]*count)) == 0
            for i in range(0, len(drive), batch_steps):
                values = drive[i:i+batch_steps]
                assert lib.wade_advance_driven(handle, len(values), (C.c_double*len(values))(*values)) == 0
                assert lib.wade_snapshot(handle, C.byref(info), particles, 935) == 0
                assert info.count == 935 and info.escaped == 0
                assert math.isfinite(info.energy) and math.isfinite(info.compression)
                maximum_compression = max(maximum_compression, info.compression)
                rows.append([info.time, info.energy, info.compression, values[-1]])
            assert {p.id for p in particles} == set(range(935))
        finally:
            lib.wade_destroy(handle)
        dest = root/f'native-{nu:g}.csv'
        with dest.open('w') as stream:
            writer = csv.writer(stream)
            writer.writerow(['time_s','kinetic_energy_j','mean_compression','acceleration_m_s2'])
            writer.writerows(rows)
        results.append({'viscosity_m2_s': nu, 'simulated_s': len(drive)*.003,
            'wall_s': time.monotonic()-before, 'escaped': info.escaped,
            'final_energy_j': info.energy, 'sampled_max_compression': maximum_compression,
            'strict_compression_limit_passed': maximum_compression <= .001})
    summary = {'passed_finite_contained_iteration_guards': True,
        'guard_rejections_are_atomic': True,
        'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest(),
        'drive_sha256': hashlib.sha256((root/'drive.csv').read_bytes()).hexdigest(),
        'batch_steps': batch_steps,
        'execution': execution,
        'cases': results}
    if reference:
        previous = json.loads(reference.read_text())['native_safety']
        assert previous['drive_sha256'] == summary['drive_sha256'], 'Different forcing fixture'
        differences = []
        for row, old in zip(results, previous['cases'], strict=True):
            assert row['viscosity_m2_s'] == old['viscosity_m2_s']
            assert math.isclose(row['final_energy_j'], old['final_energy_j'], rel_tol=1e-8, abs_tol=1e-12)
            differences.append(row['final_energy_j'] - old['final_energy_j'])
        summary['reference_comparison'] = {
            'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
            'energy_differences_j': differences,
            'relative_tolerance': 1e-8, 'absolute_tolerance_j': 1e-12,
            'passed': True}
    (root/'native-check.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    p.add_argument('--batch-steps', type=int, choices=range(1, 13), default=12)
    p.add_argument('--reference', type=Path, help='Compare against reference_results.json native_safety')
    p.add_argument('--execution', type=int, choices=range(3), default=0)
    a = p.parse_args()
    run(a.output, a.library, a.batch_steps, a.reference, a.execution)
