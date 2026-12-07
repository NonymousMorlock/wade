#!/usr/bin/env python3
"""Exercise the lookbehind boundary of the native audio sampler on ideal callbacks."""

import argparse
import ctypes as C
import json
import math
from pathlib import Path

from assess_ownership import sha
from check_native_audio import load
from replay_catchup import elapsed, steps


def check(library, packet_frames, channels, *, settings=None):
    lib = load(library)
    packet = (C.c_float * (2 * packet_frames * channels))(
        *(
            0.4 * math.sin(2 * math.pi * (i // channels) / 48)
            for i in range(2 * packet_frames * channels)
        )
    )
    values, meta = (C.c_double * 12)(), (C.c_int64 * 4)()
    origin = 1_000_000
    if settings is None:
        settings = (45, 50, 55, 60, 80) if channels == 2 else (75, 79, 80, 85)

    def arrival(k):
        return origin + (k * packet_frames * 1_000_000 + 24000) // 48000

    def push(k, packets):
        if lib.wade_audio_probe(packet, packets * packet_frames, channels, arrival(k)):
            raise ValueError("Native PCM callback failed")

    def read(start, count, missing):
        if lib.wade_audio_sample(start, count, values, meta) != missing:
            raise ValueError("Native coverage differs at the calculated boundary")
        return list(values[:count])

    def sweep(packets):
        cases = matched = worst = 0
        failed = dict.fromkeys(settings, 0)
        for k in range(36, 36 + 144 // math.gcd(144, packet_frames)):
            # Start each phase with an established origin and ordinary packets.
            # Only the pending delivery is combined in the two-packet case.
            lib.wade_audio_stop()
            if lib.wade_audio_reset(4, 1):
                raise ValueError("Native audio reset failed")
            for i in range(1, k + 1):
                push(i, 1)
            end = origin + k * packet_frames // 144 * 3000
            wake = arrival(k + packets) - 1
            pending = []
            for f in range(1, 10):
                count = steps(f) - steps(f - 1)
                unshifted_start = wake - elapsed(f - 1) + steps(f - 1) * 3000
                minimum = unshifted_start + count * 3000 - end
                worst = max(worst, minimum)
                start = unshifted_start - minimum
                pending.append((start, count, read(start, count, 0)))
                read(start + 1, count, 1)
                for ms in settings:
                    shortage = max(0, minimum - ms * 1000)
                    missing = min(count, (shortage + 2999) // 3000)
                    read(unshifted_start - ms * 1000, count, missing)
                    failed[ms] += missing > 0
                cases += 1
            push(k + packets, packets)
            for start, count, forces in pending:
                if read(start, count, 0) != forces:
                    raise ValueError("A later callback changed fully covered forcing")
                matched += count
        lib.wade_audio_stop()
        return dict(
            phase_pairs=cases,
            minimum_for_all_phases_us=worst,
            incomplete_phase_pairs=failed,
            matched_forces=matched,
        )

    return dict(packet_frames=packet_frames, **sweep(1), paired_packet=sweep(2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = dict(
        library_sha256=sha(args.library),
        music=check(args.library, 512, 2),
        microphone=check(args.library, 2048, 1),
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
