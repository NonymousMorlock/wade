#!/usr/bin/env python3
"""Verify native thread ownership across changing serialized C ABI callers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as C
import hashlib
import json
from pathlib import Path

from test_bridge import Particle, Snapshot


def run(library):
    lib = C.CDLL(str(library.resolve()))
    lib.wade_create_execution.argtypes = [C.c_double] * 3 + [C.c_uint32]
    lib.wade_create_execution.restype = C.c_void_p
    lib.wade_advance.argtypes = [C.c_void_p, C.c_uint32]
    lib.wade_advance_driven.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_double)]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_thread_stats.argtypes = [C.c_void_p, C.POINTER(C.c_uint64), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    assert lib.wade_abi_version() == 2
    assert not lib.wade_create_execution(1e-6, 6, 6, 3)
    results = []
    for mode in [0, 1, 2, 2, 1, 0]:
        assert not lib.wade_create_execution(float('nan'), 6, 6, mode)
        world = lib.wade_create_execution(1e-6, 6, 6, mode)
        assert world
        info, particles, stats = Snapshot(), (Particle * 935)(), (C.c_uint64 * 6)()
        callers = [ThreadPoolExecutor(max_workers=1) for _ in range(2)]

        def advance(n):
            assert lib.wade_advance(world, n) == 0
            assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0

        try:
            assert not lib.wade_create_execution(1e-6, 6, 6, (mode + 1) % 3)
            assert lib.wade_advance(world, 0) == -1
            assert lib.wade_advance(world, 13) == -1
            assert lib.wade_snapshot(world, C.byref(info), particles, 934) == -1
            assert lib.wade_thread_stats(world, stats, 5) == -1
            bad = (C.c_double * 12)(*[0] * 11, float('nan'))
            assert lib.wade_advance_driven(world, 12, bad) == -1
            bad[11] = 6.01
            assert lib.wade_advance_driven(world, 12, bad) == -1
            assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0
            assert info.step == 0, 'Invalid block partially advanced the world'
            # Three experimental seconds after the same 1.5 s settling.
            for i, start in enumerate(range(0, 1500, 12)):
                callers[i % 2].submit(advance, min(12, 1500 - start)).result()
            assert info.step == 1500 and info.escaped == 0 and info.count == 935
            assert {p.id for p in particles} == set(range(935))
            assert lib.wade_thread_stats(world, stats, 6) == 0
            assert stats[1] >= 124
            assert stats[2] == (stats[1] if mode == 0 else 0)
            if mode:
                assert stats[3] == stats[4] and stats[4] != stats[5]
            results.append({'mode': mode, 'energy_j': info.energy,
                            'particles_sha256': hashlib.sha256(bytes(particles)).hexdigest(),
                            'calls': stats[0], 'caller_changes': stats[1],
                            'execution_changes': stats[2], 'owner_tid': stats[4] if mode else None})
            owner_tid = stats[4]
        finally:
            for caller in callers:
                caller.shutdown()
            lib.wade_destroy(world)
        if mode:
            assert not Path(f'/proc/self/task/{owner_tid}').exists(), 'Owner thread was not joined'
    assert len({r['particles_sha256'] for r in results}) == 1, 'Thread ownership changed particle output'
    return {'passed': True, 'cycles': len(results), 'cases': results,
            'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest()}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    a = p.parse_args()
    print(json.dumps(run(a.library), indent=2))
