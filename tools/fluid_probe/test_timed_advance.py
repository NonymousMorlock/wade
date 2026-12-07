#!/usr/bin/env python3
"""Compare every timed and ordinary snapshot for identical mixed forcing."""
import argparse
import ctypes as C
import hashlib
import json
import math
from pathlib import Path

from test_bridge import Particle, Snapshot


def run(library):
    lib = C.CDLL(str(library.resolve()))
    lib.wade_create_execution.argtypes = [C.c_double] * 3 + [C.c_uint32]
    lib.wade_create_execution.restype = C.c_void_p
    plain = [C.c_void_p, C.c_uint32]
    driven = plain + [C.POINTER(C.c_double)]
    lib.wade_advance.argtypes = plain
    lib.wade_advance_driven.argtypes = driven
    lib.wade_advance_timed.argtypes = driven + [C.POINTER(C.c_int64), C.c_uint32]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    cases = []
    for mode in range(3):
        digests = []
        for timed in (False, True):
            world = lib.wade_create_execution(1e-6, 6, 6, mode)
            assert world
            times, info, particles = (C.c_int64 * 4)(), Snapshot(), (Particle * 935)()
            digest = hashlib.sha256()
            try:
                invalid = (C.c_double * 2)(0., float('nan'))
                assert lib.wade_advance_timed(world, 2, invalid, times, 4) == -1
                assert lib.wade_advance_timed(world, 2, None, times, 3) == -1
                assert lib.wade_advance_timed(world, 2, None, None, 4) == -1
                assert lib.wade_advance_timed(world, 0, None, times, 4) == -1
                assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0 and info.step == 0
                for batch in range(135):
                    start, end = batch * 100 // 9, (batch + 1) * 100 // 9
                    steps = end - start
                    values = (C.c_double * steps)(*[3 * math.sin(i * .05) for i in range(start, end)])
                    if timed:
                        assert lib.wade_advance_timed(world, steps, values if batch % 2 else None, times, 4) == 0
                        assert min(times) >= 0 and min(times[:2]) > 0
                    elif batch % 2:
                        assert lib.wade_advance_driven(world, steps, values) == 0
                    else:
                        assert lib.wade_advance(world, steps) == 0
                    assert lib.wade_snapshot(world, C.byref(info), particles, 935) == 0
                    assert info.step == end and info.count == 935 and info.escaped == 0
                    digest.update(bytes(info))
                    digest.update(bytes(particles))
            finally:
                lib.wade_destroy(world)
            digests.append(digest.hexdigest())
        assert digests[0] == digests[1], 'Timing changed particle or snapshot data'
        cases.append({'mode': mode, 'snapshot_pairs': 135, 'sha256': digests[0]})
    return {'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest(), 'cases': cases}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    print(json.dumps(run(p.parse_args().library), indent=2))
