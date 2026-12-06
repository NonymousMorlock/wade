# Timed audio investigation (Linux)

Wade accepts microphone PCM or the PCM actually leaving its in-app music mixer.
The liquid is still produced by SPlisHSPlasH; audio changes the container's
vertical acceleration. The source menu defaults to the existing synthetic drive. Startup releases native
audio engines retained across a Dart hot restart.
Microphone capture starts only when an input is selected. Open music uses a native
file dialog; WAV, MP3, Ogg, FLAC and Opus are offered. Codec/device availability
still depends on the selected backend. System-wide capture is not an app feature.

## Virtual shaker

This prototype deliberately exposes an audio **level-to-shaker** mapping, not a
calibrated model of a physical loudspeaker or an acoustic pressure measurement:

1. Request 48 kHz interleaved F32LE PCM. Average channels to mono.
2. Reject invalid samples; clamp normalized samples to [-1, 1] and count clipping.
3. Remove DC with `y[n] = x[n] - x[n-1] + exp(-2π·20/48000)·y[n-1]`.
4. Rectify and apply a 2 Hz one-pole envelope with pole `exp(-2π·2/48000)`.
5. Multiply that envelope by selectable gain (1, 4 or 10), limited to [0, 1].
6. Modulate a continuous 6 Hz sine by that level, capped at ±6 m/s².
7. Average every 144 samples into one 3 ms container acceleration.

The filter state and carrier phase continue across PCM block boundaries. Source
changes, pause/resume, seek, invalid PCM and long delivery gaps reset the input
clock/filter. Silence decays through the envelope filter while the liquid keeps
settling. There is no beat detector, FFT-driven wave generator, or hand-authored
particle motion. This nonlinear transducer loses the original audio carrier's
phase: it preserves amplitude activity instead. Stereo cancellation is possible
and tested. The 2 Hz filter has a transition band; modulation sidebands are **not
strictly confined to 4–8 Hz**. The earlier sinusoidal validation does not establish
arbitrary audio forcing accuracy. New transient tests are engineering evidence,
not an expansion of the calibrated material or shaker bandwidth.

## Timing, ownership and interruptions

Both adapters count PCM frames. Neither public stream provides hardware sample
IDs or ADC/DAC timestamps. The first block's arrival minus its duration anchors
an **estimated** monotonic origin. Later timestamps advance by sample count.
A mapping discrepancy above 120 ms or an arrival gap above 180 ms resets that
origin and starts a new epoch. The watchdog reports missing PCM; missing input
contributes zero acceleration, never an indefinitely held last value. Clipping,
resyncs, rejected drive steps and clock discrepancy are reported.

The UI consumes PCM synchronously, then sends owned Float64 acceleration means:
one packet in flight plus at most 48 coalesced values (144 ms). The worker owns
256 timestamped values (768 ms); consumed/missing intervals are integrated at
fixed 3 ms steps, using an 80 ms lookbehind. Dropped intervals contribute zero.
If a scheduled audio frame starts over 120 ms late, the worker rebases its
wall-to-input clock and increments a visible counter. Physical steps are never
skipped; lost wall time is not simulated. The last slow frame can still be late,
but later steps consume recent audio instead of replaying catch-up input.
No PCM is queued or retained by application state. Particle delivery remains
independent and bounded. These bounds cover Wade's queues; the plugins' upstream
native-to-Dart callbacks are not proven bounded under an arbitrary UI stall.

Pause stops microphone streaming/device capture and pauses the music voice.
Seek also restarts mixer capture so old playhead samples are not relabelled.
Source changes reset the fluid's common settling stage; seek preserves the fluid
state. Device interruptions stop input and surface status. Native failures and
file/device initialization errors surface in the UI with the worker paused.

The envelope's half-rise is approximately 55 ms even before buffering and
rendering. The 80 ms lookbehind is additional. `input_bin_age_estimate_p95_ms`
measures the arrival-anchored input-bin midpoint to Scene tick for a covered
substep; it excludes filter delay, unknown device delay and physical liquid
response. **It is not end-to-end audio-to-visible latency.** The provisional
under-100 ms target is not established by this prototype.

## Build and verification

Use the native build/app commands in [the package guide](../../packages/wade_fluid/README.md).
`flutter_recorder` 2.0.8, `flutter_soloud` 5.5.1 and `file_selector` 1.1.0 are
pinned in the root lockfile. Audio native build hooks compile their C++ sources
and can fetch Xiph prebuilds on first use; no audio source changes are vendored.
The package license files identify recorder and player as Apache-2.0; their
bundled miniaudio/SoLoud/codec notices remain part of those dependencies.

```sh
flutter test
python3 tools/audio_probe/generate_fixture.py .local/audio --seconds 36
dart --disable-dart-dev --packages=.dart_tool/package_config.json \
  tools/audio_probe/check_pcm.dart .local/audio
python3 tools/audio_probe/check_native.py .local/audio
python3 tools/audio_probe/check_stall.py
# Existing synthetic-drive ownership/equivalence regressions:
python3 tools/fluid_probe/test_bridge.py --physics .local/integration/physics
dart run tools/fluid_probe/check_worker.dart
```

The original two-tone fixture alternates silence, steady level, smooth modulation
and abrupt transitions. Generated audio and raw measurements belong in `.local`.
`check_native.py` runs its forcing at three viscosities and checks finite values,
containment, iteration guards and atomic invalid-block rejection. Its compression
summary samples after each block; it does not replace the per-step physical suite.

### Isolated PCM continuity check

Requires PulseAudio-compatible PipeWire tools and the ALSA PipeWire plugin. Create
an isolated sink and a named source, keeping the returned module IDs for cleanup:

```sh
pactl load-module module-null-sink sink_name=wade_probe
pactl load-module module-remap-source master=wade_probe.monitor source_name=wade_capture
```

Write an ignored ALSA configuration including `/usr/share/alsa/alsa.conf` and:

```text
pcm.wade_capture {
  type pipewire
  capture_node "wade_capture"
  hint { show on description "Wade PCM capture" }
}
```

For this test's playback, route Wade's output to `wade_probe` (use a playback PCM
with `playback_node "wade_probe"`, or move its sink input with `pactl`). Do not
change the default microphone. The capture probe refuses to stream/save PCM
unless the selected `Wade PCM capture` route resolves to `wade_capture`.

```sh
python3 tools/audio_probe/generate_fixture.py .local/audio/continuity --seconds 12 --coded
ALSA_CONFIG_PATH="$PWD/.local/audio/asound.conf" flutter run -d linux \
  --enable-flutter-gpu -t tools/audio_probe/capture_app.dart \
  --dart-define=WADE_AUDIO_PROBE="$PWD/.local/audio/continuity"
python3 tools/audio_probe/assess_capture.py .local/audio/continuity
```

The coded fixture adds a deterministic broadband pilot. The probe copies finite
PCM into fixed-duration test buffers, saves callback offsets/times, then explicitly
stops/disposes both engines. The assessment aligns actual captured samples against
the full source; it fails on empty data, insufficient coverage or excess residual.
Successful continuity for this controlled device/run does not prove that every
backend/device or interruption is gap-free. Startup offsets are not hardware
latency measurements. Remove only the two test modules afterwards (source first,
then sink) using their returned IDs.

`WADE_MEASURE=true` enables bounded `WADE_AUDIO` and `WADE_METRICS` measurement
windows in the ordinary app. Avoid concurrent compiles/solvers for profile runs.
See [RESULTS.md](RESULTS.md) for the measured outcome and remaining gates.
