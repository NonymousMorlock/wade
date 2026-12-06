#!/usr/bin/env python3
"""Exercise the Linux C ABI ownership, guards, and shared-probe equivalence."""
import argparse
import ctypes as C
import json
from pathlib import Path


class Particle(C.Structure):
    _fields_ = [(k, C.c_float) for k in ("x", "y", "z", "speed")] + [("id", C.c_uint32)]


class Snapshot(C.Structure):
    _fields_ = [("step", C.c_uint64)] + [(k, C.c_double) for k in ("time", "energy", "compression")] + [
        (k, C.c_uint32) for k in ("count", "settling", "escaped", "pressure_iterations")]


def run(library, physics):
    lib = C.CDLL(str(library.resolve()))
    lib.wade_create.argtypes = [C.c_double] * 3
    lib.wade_create.restype = C.c_void_p
    lib.wade_advance.argtypes = [C.c_void_p, C.c_uint32]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    assert lib.wade_abi_version() == 1
    assert C.sizeof(Particle) == 20 and C.sizeof(Snapshot) == 48
    assert not lib.wade_create(float("nan"), 6, 6)
    assert not lib.wade_create(1e-6, 7, 6)
    info, particles = Snapshot(), (Particle * 935)()
    energies = []
    for cycle in range(12):
        handle = lib.wade_create(1e-6, 6, 6)
        assert handle, "World not released by previous destroy"
        try:
            assert not lib.wade_create(1e-6, 6, 6), "Multiple simultaneous worlds accepted"
            assert lib.wade_advance(handle, 0) == -1
            assert lib.wade_advance(handle, 13) == -1
            assert lib.wade_snapshot(handle, C.byref(info), particles, 934) == -1
            steps = 1500 if cycle < 2 else 12
            for start in range(0, steps, 12):
                assert lib.wade_advance(handle, min(12, steps-start)) == 0
            assert lib.wade_snapshot(handle, C.byref(info), particles, 935) == 0
            assert info.step == steps and info.count == 935 and info.escaped == 0
            assert {p.id for p in particles} == set(range(935))
            assert all(-.12 <= p.x <= .12 and 0 <= p.y <= .24 and -.08 <= p.z <= .08 for p in particles)
            if cycle < 2:
                assert abs(info.time - 3) < 1e-12
                energies.append(info.energy)
        finally:
            lib.wade_destroy(handle)
    assert abs(energies[0] - energies[1]) < 1e-6, "Repeated worlds diverge"
    # The headless probe and ABI use identical initial state, forcing and steps.
    if physics:
        import csv
        rows = list(csv.DictReader((physics / "driven_low/metrics.csv").open()))
        reference = float(rows[-1]["kinetic_energy_j"])
        assert abs(energies[0]-reference) < 1e-6, (energies, reference)
    return {"passed": True, "cycles": 12, "repeated_final_energy_j": energies}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=Path(".local/fluid_probe/flutter/lib/libwade_fluid.so"))
    parser.add_argument("--physics", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.library, args.physics), indent=2))
