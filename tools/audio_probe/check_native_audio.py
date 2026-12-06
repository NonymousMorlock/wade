#!/usr/bin/env python3
"""Check native tap DSP against Dart, timestamps, bounded history and guards."""
import argparse
import csv
import ctypes as C
import hashlib
import json
import math
from pathlib import Path


class Stats(C.Structure):
    _fields_ = [(name, C.c_uint64) for name in
               ['epoch', 'frames', 'callbacks', 'resyncs', 'invalid', 'clipped', 'overwritten']] + [
        ('last_callback_us', C.c_int64), ('origin_us', C.c_int64)] + [
        (name, C.c_double) for name in ['level', 'peak', 'max_processing_ms', 'clock_error_ms']] + [
        ('source', C.c_uint64)]


def load(path):
    lib = C.CDLL(str(path.resolve()))
    assert lib.wade_audio_abi() == 1 and C.sizeof(Stats) == 112
    lib.wade_audio_reset.argtypes = [C.c_double, C.c_int]
    lib.wade_audio_probe.argtypes = [C.POINTER(C.c_float), C.c_uint32, C.c_uint32, C.c_int64]
    lib.wade_audio_sample.argtypes = [C.c_int64, C.c_uint32, C.POINTER(C.c_double), C.POINTER(C.c_int64)]
    lib.wade_audio_stats.argtypes = [C.POINTER(Stats)]
    return lib


def run(root, library):
    lib = load(library)
    raw = (root/'fixture.f32le').read_bytes()
    pcm = (C.c_float*(len(raw)//4)).from_buffer_copy(raw)
    frames = len(raw)//8
    reference = [float(r['acceleration_m_s2']) for r in csv.DictReader((root/'drive.csv').open())]
    assert frames >= 48000 and len(reference) == frames//144
    result = []
    info, values, meta = Stats(), (C.c_double*12)(), (C.c_int64*4)()
    for chunk in [144, 511, 2048, 5760]:
        lib.wade_audio_stop()
        assert lib.wade_audio_reset(4, 1) == 0
        maximum = 0
        compared = 0
        for first in range(0, frames, chunk):
            count = min(chunk, frames-first)
            arrival = 1000000 + math.floor((first+count)*1000000/48000+.5)
            ptr = C.cast(C.byref(pcm, first*8), C.POINTER(C.c_float))
            assert lib.wade_audio_probe(ptr, count, 2, arrival) == 0
            lib.wade_audio_stats(C.byref(info))
            assert info.frames == first+count and info.resyncs == 0
            assert info.origin_us == 1000000 and info.last_callback_us == arrival
            end = (first+count)//144
            for start in range(compared, end, 12):
                steps = min(12, end-start)
                assert lib.wade_audio_sample(1000000+start*3000, steps, values, meta) == 0
                assert meta[0] == 1000000+(start+steps-1)*3000+1500
                assert meta[1] == arrival and meta[2] == (start+steps)*144
                assert meta[3] == info.epoch
                for i in range(steps):
                    maximum = max(maximum, abs(values[i]-reference[start+i]))
            compared = end
        assert compared == len(reference) and maximum < 2e-12
        result.append({'chunk_frames': chunk, 'compared_bins': compared, 'max_absolute_error_m_s2': maximum})
    # Fractional overlap is integrated, uncovered history is neutral, and invalid
    # requests do not touch the output buffer. This also probes both history ends.
    tail = 1000000+(frames//144-1)*3000
    assert lib.wade_audio_sample(1000000, 1, values, meta) == 1 and values[0] == 0
    assert info.overwritten == frames//144-256
    assert lib.wade_audio_sample(tail+1500, 1, values, meta) == 1
    assert abs(values[0]-reference[-1]/2) < 2e-12 and list(meta) == [0]*4
    assert lib.wade_audio_sample(tail-1500, 1, values, meta) == 0
    assert abs(values[0]-(reference[-2]+reference[-1])/2) < 2e-12
    assert lib.wade_audio_sample(tail+3000, 1, values, meta) == 1 and values[0] == 0
    values[0] = 123
    assert lib.wade_audio_sample(tail, 13, values, meta) == -1 and values[0] == 123
    assert lib.wade_audio_sample(tail, 0, values, meta) == -1
    epoch = info.epoch
    assert lib.wade_audio_reset(float('nan'), 1) == -1
    lib.wade_audio_stats(C.byref(info))
    assert info.epoch == epoch
    for bad in [float('nan'), float('inf')]:
        corrupt = (C.c_float*2)(.5, bad)
        assert lib.wade_audio_probe(corrupt, 1, 2, 50000000) == -1
        lib.wade_audio_stats(C.byref(info))
        assert info.frames == 0
        assert lib.wade_audio_sample(tail, 1, values, meta) == 1 and values[0] == 0
    assert lib.wade_audio_probe(pcm, 5761, 2, 50000000) == -1
    assert lib.wade_audio_probe(pcm, 144, 3, 50000000) == -1
    assert lib.wade_audio_reset(4, 0) == 0
    assert lib.wade_audio_probe(pcm, 2048, 2, 50000000) == 0
    lib.wade_audio_stats(C.byref(info))
    assert info.frames == 0
    assert lib.wade_audio_reset(4, 1) == 0
    assert lib.wade_audio_probe(pcm, 2048, 2, 50000000) == 0
    lib.wade_audio_stats(C.byref(info))
    epoch = info.epoch
    assert lib.wade_audio_probe(pcm, 2048, 2, 50442667) == 0
    lib.wade_audio_stats(C.byref(info))
    assert info.epoch > epoch and info.resyncs == 1 and info.frames == 2048
    # Negative control: finite opposing channels must cancel BEFORE rectifying.
    lib.wade_audio_stop()
    assert lib.wade_audio_reset(4, 1) == 0
    opposite = (C.c_float*(5760*2))()
    for i in range(5760):
        opposite[2*i] = math.sin(2*math.pi*440*i/48000)*.8
        opposite[2*i+1] = -opposite[2*i]
    assert lib.wade_audio_probe(opposite, 5760, 2, 1120000) == 0
    lib.wade_audio_stats(C.byref(info))
    assert info.level == 0 and info.peak == 0
    assert lib.wade_audio_sample(1000000, 12, values, meta) == 0
    assert list(values) == [0]*12 and meta[2] == 1728
    # Positive clipping control: a clipped audible sine still obeys ±6 m/s².
    lib.wade_audio_stop()
    assert lib.wade_audio_reset(10, 1) == 0
    loud = (C.c_float*4800)(*[2*math.sin(2*math.pi*440*i/48000) for i in range(4800)])
    for i in range(10):
        assert lib.wade_audio_probe(loud, 4800, 1, 1100000+i*100000) == 0
    lib.wade_audio_stats(C.byref(info))
    assert info.clipped > 0 and 5.9 < info.peak <= 6
    summary = {'passed': True, 'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest(),
               'fixture_sha256': hashlib.sha256(raw).hexdigest(), 'parity': result,
               'history_capacity_bins': 256, 'history_ms': 768,
               'metadata_overlap_underflow_invalid_pause_stall': True,
               'stereo_cancellation_and_clipping_controls': True}
    lib.wade_audio_stop()
    (root/'native-audio-check.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('fixture', type=Path)
    p.add_argument('--library', type=Path, default=Path('.local/audio_timing/libwade_audio.so'))
    a = p.parse_args()
    run(a.fixture, a.library)
