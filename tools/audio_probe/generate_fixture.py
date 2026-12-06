#!/usr/bin/env python3
"""Generate an original 48 kHz stereo test signal and float PCM reference.

Each channel includes distinct continuous tones; the envelope has silence,
steady level, two smooth modulations and abrupt transitions. No music assets
or recordings are required. The fixture is a test signal, not a music claim.
"""
import argparse
import array
import json
import math
from pathlib import Path
import sys
import wave


def generate(root, seconds, coded=False):
    root.mkdir(parents=True, exist_ok=True)
    pcm = array.array('f')
    wav = array.array('h')
    seed = 1234567
    for i in range(48000 * seconds):
        t = i / 48000
        phase = t % 12
        level = 0 if phase < 2 else .25 if phase < 5 else (
            .15 + .12*math.sin(2*math.pi*.7*t) if phase < 9 else .45)
        for frequency in (440, 660):
            seed = (1664525*seed + 1013904223) & 0xffffffff
            pilot = .01*(seed/0xffffffff*2-1) if coded else 0
            value = level * math.sin(2*math.pi*frequency*t) + pilot
            # The WAV and raw reference share exactly the quantized samples.
            quantized = round(value*32767)
            wav.append(quantized)
            pcm.append(quantized/32768)
    if sys.byteorder != 'little':
        pcm.byteswap()
        wav.byteswap()
    (root/'fixture.f32le').write_bytes(pcm.tobytes())
    with wave.open(str(root/'fixture.wav'), 'wb') as stream:
        stream.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        stream.writeframes(wav.tobytes())
    (root/'fixture.json').write_text(json.dumps({
        'sample_rate': 48000, 'channels': 2, 'seconds': seconds,
        'tones_hz': [440, 660], 'period_s': 12,
        'description': __doc__}, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--seconds', type=int, default=36)
    parser.add_argument('--coded', action='store_true', help='Add a deterministic wideband continuity pilot')
    args = parser.parse_args()
    generate(args.output, args.seconds, args.coded)
