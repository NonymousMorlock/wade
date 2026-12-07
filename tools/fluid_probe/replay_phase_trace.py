#!/usr/bin/env python3
"""Replay a recorded native world from creation, checking every published snapshot."""
import argparse
import csv
import ctypes as C
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
from time import perf_counter_ns

from test_bridge import Particle, Snapshot


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replay(settings, library, output, through_frame, phases):
    config = json.loads(settings.read_text())
    output.mkdir(parents=True, exist_ok=False)
    if phases:
        os.environ['WADE_PHASE_DIR'] = str(output.resolve())
    lib = C.CDLL(str(library.resolve()))
    lib.wade_create.argtypes = [C.c_double] * 3
    lib.wade_create.restype = C.c_void_p
    lib.wade_advance_timed.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_double),
                                      C.POINTER(C.c_int64), C.c_uint32]
    lib.wade_snapshot.argtypes = [C.c_void_p, C.POINTER(Snapshot), C.POINTER(Particle), C.c_uint32]
    lib.wade_destroy.argtypes = [C.c_void_p]
    lib.wade_destroy.restype = None
    if lib.wade_abi_version() != 2:
        raise ValueError('Expected ABI 2')
    handle = lib.wade_create(*(config[k] for k in ('nu', 'amplitude', 'frequency')))
    if not handle:
        raise RuntimeError('World creation failed')
    info, particles, times = Snapshot(), (Particle * 935)(), (C.c_int64 * 4)()
    frame = step = 0

    def compare(expected):
        start = perf_counter_ns()
        status = lib.wade_snapshot(handle, C.byref(info), particles, len(particles))
        elapsed = perf_counter_ns() - start
        if status != 0:
            raise RuntimeError('Snapshot failed')
        if (info.step != step or info.count != len(particles) or info.escaped or
                int(expected['step']) != step or sha(bytes(info)) != expected['info_sha256'] or
                sha(bytes(particles)) != expected['particles_sha256']):
            raise ValueError(f'Snapshot mismatch at frame {frame}, step {step}')
        return elapsed

    steps_path = settings.with_name(settings.stem + '-steps.csv')
    snaps_path = settings.with_name(settings.stem + '-snapshots.csv')
    try:
        with steps_path.open() as steps, snaps_path.open() as snapshots, (output / 'replay.csv').open('x') as out:
            rows = iter(csv.DictReader(steps))
            expected = iter(csv.DictReader(snapshots))
            first = next(expected)
            if int(first['step']) == 0:
                compare(first)
            else:
                expected = itertools.chain([first], expected)
            writer = csv.writer(out)
            writer.writerow(['frame', 'step', 'solver_ns', 'solver_cpu_ns', 'release_ns', 'release_cpu_ns', 'snapshot_ns'])
            for snap in expected:
                frame += 1
                count = int(snap['step']) - step
                if not 1 <= count <= 12:
                    raise ValueError(f'Invalid batch size at frame {frame}')
                block = list(itertools.islice(rows, count))
                if (len(block) != count or any((int(r['step']), int(r['offset']), int(r['count'])) !=
                        (step + i + 1, i, count) for i, r in enumerate(block))):
                    raise ValueError(f'Incomplete forcing at frame {frame}')
                values = [float(row['applied']) for row in block]
                if not all(math.isfinite(x) and abs(x) <= 6 for x in values):
                    raise ValueError('Invalid recorded acceleration')
                if lib.wade_advance_timed(handle, count, (C.c_double * count)(*values), times, 4) != 0:
                    raise RuntimeError(f'Advance failed at frame {frame}')
                step += count
                snapshot_ns = compare(snap)
                writer.writerow([frame, step, *times, snapshot_ns])
                if frame == through_frame:
                    break
            if not frame or (through_frame is not None and frame != through_frame):
                raise ValueError('Missing requested frames')
    finally:
        lib.wade_destroy(handle)
    result = dict(settings=str(settings), frames=frame, steps=step, final_snapshot=snap,
                  library_sha256=sha(library.read_bytes()), source_sha256={p.name: sha(p.read_bytes())
                  for p in (steps_path, snaps_path, settings)}, replay_sha256=sha((output / 'replay.csv').read_bytes()))
    if phases:
        phase_path = output / 'world-1-steps.csv'
        if not phase_path.exists():
            raise ValueError('Expected the phase probe library')
        result['phase_sha256'] = sha(phase_path.read_bytes())
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f'{frame} consecutive snapshot pairs matched through physical step {step}', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('settings', type=Path, help='world-N.json from the phase probe')
    p.add_argument('output', type=Path)
    p.add_argument('--library', type=Path, default=Path('.local/fluid_probe/flutter/lib/libwade_fluid.so'))
    p.add_argument('--phases', action='store_true', help='Record internal timings with libwade_phase_probe.so')
    p.add_argument('--through-frame', type=int, help='Stop after verifying this positive batch index')
    a = p.parse_args()
    if a.through_frame is not None and a.through_frame < 1:
        p.error('--through-frame must be positive')
    replay(a.settings, a.library, a.output, a.through_frame, a.phases)
