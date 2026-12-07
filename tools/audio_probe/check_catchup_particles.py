#!/usr/bin/env python3
"""Check particle trajectories for recovered forcing and the largest expiry clusters."""

import argparse
import csv
import ctypes as C
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fluid_probe'))
from test_bridge import Particle, Snapshot

POLICIES = ('reset', 'retain', 'cap250')
PARTICLE = np.dtype([('pos', '<f4', 3), ('speed', '<f4'), ('id', '<u4')])


def trajectory(lib, drive, counts, settle, path):
    world = lib.wade_create(1e-6, 6, 6)
    if not world:
        raise RuntimeError('Cannot create fluid world')
    info, particles = Snapshot(), (Particle * 935)()
    offset = 0
    hashes = []
    try:
        # A historical excerpt starts from a common settled world. The short
        # undelayed/injected controls include the ordinary 500-step settle.
        zeros = (C.c_double * 12)()
        for i in range(0, settle, 12):
            if lib.wade_advance_driven(world, min(12, settle - i), zeros):
                raise ValueError('Common settling failed')
        with path.open('x') as out:
            writer = csv.writer(out)
            writer.writerow(['step', 'header_sha256', 'particles_sha256'])
            for count in counts:
                ptr = drive[offset : offset + count].ctypes.data_as(C.POINTER(C.c_double))
                if lib.wade_advance_driven(world, count, ptr) or lib.wade_snapshot(
                    world, C.byref(info), particles, 935
                ):
                    raise ValueError('Native advance or snapshot failed')
                offset += count
                raw = bytes(particles)
                array = np.frombuffer(raw, dtype=PARTICLE)
                if (
                    info.step != settle + offset
                    or info.count != 935
                    or info.escaped
                    or info.pressure_iterations >= 200
                    or not np.isfinite([info.energy, info.compression]).all()
                    or not np.isfinite(array['pos']).all()
                    or not np.isfinite(array['speed']).all()
                    or not np.array_equal(np.sort(array['id']), np.arange(935))
                ):
                    raise ValueError('Invalid native snapshot')
                pair = (hashlib.sha256(bytes(info)).hexdigest(), hashlib.sha256(raw).hexdigest())
                writer.writerow([info.step, *pair])
                hashes.append(pair)
        if offset != len(drive):
            raise ValueError('Forcing and batch endpoints differ')
        final = array['pos'][np.argsort(array['id'])].astype('float64')
        return hashes, final
    finally:
        lib.wade_destroy(world)


def run(args):
    record = json.loads((args.replay / 'comparison.json').read_text())
    if hashlib.sha256(args.library.read_bytes()).hexdigest() != record['fluid_sha256']:
        raise ValueError('Ordinary solver binary differs')
    lib = C.CDLL(str(args.library.resolve()))
    lib.wade_create.argtypes = [C.c_double] * 3
    lib.wade_create.restype = C.c_void_p
    lib.wade_advance_driven.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_double)]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    lib.wade_destroy.restype = None
    if lib.wade_abi_version() != 2 or C.sizeof(Particle) != PARTICLE.itemsize:
        raise ValueError('Unexpected particle ABI')
    args.output.mkdir(parents=True, exist_ok=False)
    results = {}
    for case, summary in record['profiles'].items():
        root = args.replay / case
        with (root / 'retain/batches.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        frames = [int(r['frame']) for r in rows]
        counts = [int(r['steps']) for r in rows]
        start, stop, settle = 0, len(rows), 0
        if case in ('music', 'microphone'):
            cluster = max(summary['retain']['episodes'], key=lambda e: e['skipped_us'])
            start = max(0, frames.index(cluster['first_frame']) - 10)
            stop = min(len(rows), frames.index(cluster['last_frame']) + 11)
            settle = 500
        cohort = dict(
            first_frame=frames[start],
            last_frame=frames[stop - 1],
            batches=stop - start,
            steps=sum(counts[start:stop]),
            common_settle_prefix_steps=settle,
            policies={},
        )
        selected = slice(sum(counts[:start]), sum(counts[:stop]))
        dest = args.output / case
        dest.mkdir()

        def extract(path, digest):
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('Forcing file changed after replay')
            drive = np.fromfile(path, dtype='<f8')
            if len(drive) != sum(counts) or not np.isfinite(drive).all() or np.max(np.abs(drive)) > 6:
                raise ValueError('Invalid or incomplete forcing')
            return drive[selected]

        base = extract(root / 'uninterrupted.f64le', summary['retain']['uninterrupted_sha256'])
        uninterrupted, final = trajectory(
            lib, base, counts[start:stop], settle, dest / 'uninterrupted.csv'
        )
        references = {hashlib.sha256(base).digest(): uninterrupted}
        for policy in POLICIES:
            actual = extract(root / policy / 'drive.f64le', summary[policy]['forcing_sha256'])
            oracle = extract(root / policy / 'oracle.f64le', summary[policy]['request_oracle_sha256'])
            key = hashlib.sha256(oracle).digest()
            if key not in references:
                references[key], _ = trajectory(
                    lib, oracle, counts[start:stop], settle, dest / (policy + '-oracle.csv')
                )
            snapshots, positions = trajectory(
                lib, actual, counts[start:stop], settle, dest / (policy + '.csv')
            )
            if snapshots != references[key]:
                raise ValueError(
                    f'{case}/{policy}: physics differs from timely sampling of the requested intervals'
                )
            different = [
                frame
                for frame, x, y in zip(frames[start:stop], snapshots, uninterrupted, strict=True)
                if x != y
            ]
            if not np.array_equal(actual, base) and not different:
                raise ValueError('Discontinuous forcing control produced no detectable state change')
            if np.array_equal(actual, base) and different:
                raise ValueError('Uninterrupted forcing failed to reproduce the trajectory')
            cohort['policies'][policy] = dict(
                matched_request_snapshots=len(snapshots),
                different_uninterrupted_snapshots=len(different),
                first_different_frame=next(iter(different), None),
                final_id_matched_rms_position_mm=float(
                    1000 * np.sqrt(np.mean(np.sum((positions - final) ** 2, axis=1)))
                ),
                snapshot_file_sha256=hashlib.sha256((dest / (policy + '.csv')).read_bytes()).hexdigest(),
            )
        results[case] = cohort
        print(case, cohort['batches'], 'snapshots per policy checked', flush=True)
    (args.output / 'parity.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('replay', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument(
        '--library', type=Path, default=Path('.local/sustained-default/bundle/lib/libwade_fluid.so')
    )
    run(p.parse_args())
