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

Both adapters now process PCM synchronously through exported native plugin hooks
in `native/audio/audio.cpp`. Neither hook provides hardware sample IDs or ADC/DAC
timestamps. The first block's native receipt time minus its duration anchors
an **estimated** monotonic origin. Later timestamps advance by sample count.
A mapping discrepancy above 120 ms or an arrival gap above 180 ms resets that
origin and starts a new epoch. The watchdog reports missing PCM; missing input
contributes zero acceleration, never an indefinitely held last value. Clipping,
resyncs, rejected drive steps and clock discrepancy are reported.

The native bridge applies the same DSP as the pure Dart reference, writes 256
timestamped 3 ms means (768 ms), and frees each plugin packet synchronously.
The solver reads that fixed history directly from its isolate. The UI only
polls diagnostics every 250 ms; PCM and drive packets no longer cross the UI
isolate. History access is protected by a short mutex; this is bounded storage,
not a hard realtime or allocation-free plugin claim. Old history is overwritten;
its eviction counter is not a lost-device-frame counter. Missing intervals are
integrated as zero at fixed 3 ms steps. The 30 Hz worker uses 60 ms lookbehind
for in-app playback and 80 ms for capture. The earlier two-step (6 ms) worker
trial failed sustained headroom and remains an opt-in probe configuration.
If a scheduled audio frame starts over 120 ms late, the worker rebases its
wall-to-input clock and increments a visible counter. Physical steps are never
skipped; lost wall time is not simulated. The last slow frame can still be late,
but later steps consume recent audio instead of replaying catch-up input.
No PCM is queued or retained by application state. Particle delivery remains
independent and bounded. Recorder packets are released with their matching
`delete[]`; SoLoud packet tokens are synchronously claimed and released using
its `nativeFree`. The recorder still buffers 2048 frames before its hook, and
the mixer still has its 128 ms native ring with 4096-byte notifications (512
stereo F32 frames). Those plugin/device buffers can lose data under backend or
whole-process stalls; the adapter sequence cannot diagnose hardware loss.
The old Dart packet path is retained only for worker regression probes.

Pause stops microphone streaming/device capture and pauses the music voice.
Seek also restarts mixer capture so old playhead samples are not relabelled.
Source changes reset the fluid's common settling stage; seek preserves the fluid
state. Device interruptions stop input and surface status. Native failures and
file/device initialization errors surface in the UI with the worker paused.

The envelope's half-rise is approximately 55 ms even before buffering and
rendering. Source lookbehind adds a separate delay. `input_bin_age_estimate_p95_ms`
measures the arrival-anchored input-bin midpoint to Scene tick for a covered
substep; it excludes filter delay, unknown device delay and physical liquid
response. **It is not end-to-end audio-to-visible latency.** The provisional
under-100 ms target is not established by this prototype.
`native_delivery_to_scene_p95_ms` instead measures the delivery timestamp of the
native packet completing the final covered solver bin to the Scene tick. Snapshots
also carry that packet's counted frame and epoch, making this path traceable
without interpreting arrival estimates as hardware timestamps.

## Build and verification

Use the native build/app commands in [the package guide](../../packages/wade_fluid/README.md).
`flutter_recorder` 2.0.8, `flutter_soloud` 5.5.1 and `file_selector` 1.1.0 are
pinned in the root lockfile. Audio native build hooks compile their C++ sources
and can fetch Xiph prebuilds on first use; no audio source changes are vendored.
Linux CMake builds/bundles `libwade_audio.so`; a full relaunch is required after
editing its C++ source. It resolves the already-loaded pinned plugin DSOs and
joins their current engine registration; hook/format failures surface in the UI.
The package license files identify recorder and player as Apache-2.0; their
bundled miniaudio/SoLoud/codec notices remain part of those dependencies.

```sh
flutter test
python3 tools/audio_probe/generate_fixture.py .local/audio --seconds 36
dart --disable-dart-dev --packages=.dart_tool/package_config.json \
  tools/audio_probe/check_pcm.dart .local/audio
python3 tools/audio_probe/check_native.py .local/audio
# Native DSP parity, metadata, history bounds and failure recovery:
mkdir -p .local/audio_timing
g++ -std=c++17 -O3 -Wall -Wextra -Werror -fPIC -shared \
  native/audio/audio.cpp -ldl -pthread -o .local/audio_timing/libwade_audio.so
python3 tools/audio_probe/check_native_audio.py .local/audio \
  --library .local/audio_timing/libwade_audio.so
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

With those same isolated routes, the compiled runtime probe verifies an 800 ms
mixer PCM drought while playback continues, counted recovery, named microphone
ownership, pause/resume and native client release:

```sh
ALSA_CONFIG_PATH="$PWD/.local/audio/asound.conf" PULSE_SINK=wade_probe \
  flutter run -d linux --enable-flutter-gpu -t tools/audio_probe/check_runtime.dart \
  --dart-define=WADE_AUDIO_PROBE="$PWD/.local/audio_timing"
```

Generate the fixture in that directory first. The probe saves
`final-runtime-check.json`, fails on missing data/wrong routing, and exits after
cleanup. Run native FFI lifecycle probes as compiled code; injecting a new FFI
lookup through VM expression evaluation hit a Dart 3.14 kernel assertion during
this investigation. That failed debugger log is retained separately.

`WADE_MEASURE=true` enables bounded `WADE_AUDIO` and `WADE_METRICS` measurement
windows in the ordinary app. Avoid concurrent compiles/solvers for profile runs.
See [RESULTS.md](RESULTS.md) for the measured outcome and remaining gates.

For sustained profiling, generate a 336 s fixture, save the app log as
`profile-final.log` under the measurement directory, and run both sources with
that fixture through the isolated routes above. Keep other compiles/solvers
stopped. Then run `summarize_profile.py DIRECTORY --minimum-seconds 300`; it
requires at least 300 s of complete steady windows **per source** and fails on
missing/non-finite timings. Retain the full log, native/build/source hashes,
memory samples and screenshots alongside the summary.

For worker scheduling comparisons, preserve the baseline bridge binary and run
`benchmark_scheduling.py DIRECTORY --library BASELINE_LIBRARY`. Each case starts
a fresh process, compares default/passive waiting with explicit OpenMP soft
release, and changes batch size without changing 3 ms physics. `--cases` can
reverse the order for a repeat. These are headless CPU/work measurements, not
Flutter latency. The selected bridge now releases resources internally; an
extra external soft-release case therefore measures a redundant call.

The ordinary app keeps its previous timing defaults. To repeat the smaller-batch
trial in the same scene/controls, use the probe entry point:

```sh
ALSA_CONFIG_PATH="$PWD/.local/audio/asound.conf" PULSE_SINK=wade_probe \
  flutter run --profile -d linux --enable-flutter-gpu \
  -t tools/audio_probe/profile_scheduling.dart --dart-define=WADE_MEASURE=true
```

Only this probe reads `WADE_BATCH_STEPS` (default 2),
`WADE_AUDIO_LOOKBEHIND_US` (default 60000) and `WADE_EXECUTION` (default 0).
It injects an app-owned worker;
normal flavor entry points use the default worker. Change defines with a full
relaunch. The saved first trial predates this entry point; its archived source
and explicit post-trial default restoration are recorded separately.

`monitor_profile.py APP_PID DIRECTORY` writes one-second process CPU/RSS samples
to `process.jsonl` and labels them from `profile-final.log`. It rejects an
existing output file and a recycled PID. Start before audio, keep it running
through both sources, and retain actual sample gaps. It monitors only the named
app process, not device latency or proof of leak freedom.

To compare the smaller batch against the original audio forcing, copy the saved
`drive.csv` to a new directory and run:

```sh
python3 tools/audio_probe/check_native.py DIRECTORY --batch-steps 2 \
  --reference tools/audio_probe/reference_results.json
```

The fixture hash must match and final energies must agree at all three
viscosities. A more frequent compression sample is not a new continuum or
per-step accuracy guarantee. See [scheduling results](SCHEDULING_RESULTS.md).

For native ownership comparisons, build the bridge and use
`benchmark_ownership.py DIRECTORY`. Each fresh-process case selects direct
execution, a native owner that releases idle OpenMP resources, or a native owner
that retains its team. `--steps 0 2 4 6` compares exact 30 Hz cadence (0) with
6/12/18 ms batches. `--migrate` alternates two persistent serialized caller
threads; `--spin-count 10000` explicitly tests another OpenMP wait setting.
Physics, settling and final physical step count stay fixed. Preserve the script
and library hashes and all failed/slow results. Headless results select app
experiments; they do not establish an integrated improvement.

The probe also accepts Linux runner arguments `--steps=0..12`,
`--lookbehind-us=0..768000`, `--execution=0..2` (direct, owner with release,
owner retaining its team). Arguments override define defaults. This lets one
profile AOT build compare configurations without recompiling. For example,
after `flutter build linux --profile -t tools/audio_probe/profile_scheduling.dart
--dart-define=WADE_MEASURE=true`, launch the bundle with the same engine flags
that `flutter run --enable-flutter-gpu` supplies:

```sh
ALSA_CONFIG_PATH="$PWD/.local/audio/asound.conf" PULSE_SINK=wade_probe \
FLUTTER_ENGINE_SWITCHES=2 \
FLUTTER_ENGINE_SWITCH_1=enable-dart-profiling=true \
FLUTTER_ENGINE_SWITCH_2=enable-flutter-gpu=true \
  build/linux/x64/profile/bundle/wade \
  --steps=6 --lookbehind-us=80000 --execution=1
```

Create the isolated routes first as described above; do not change default audio
devices. Keep source, AOT/bridge hashes, active-source logs and regular process
samples for each trial. `assess_ownership.py DIRECTORY` validates archived and
current runtime sources, library identities, whole active windows and execution
counters. Incomplete trials are preserved and excluded. `plot_ownership.py`
uses the recorded plotting environment to save PNG/SVG comparisons. See
[ownership results](OWNERSHIP_RESULTS.md) for the decision and limitations.

For per-batch timing, set `WADE_WORKER_TRACE` to a new CSV path when launching
the scheduling probe. Use `--steps=0 --execution=0` for the normal cadence
and set `--lookbehind-us=60000` for music or `--lookbehind-us=80000` for capture. The trace records each scheduled attempt, including clock
rebases, and breaks down native advancement and OpenMP release on the executing
thread. For steady-window selection and reproduction see the
[worker stall measurements](STALL_RESULTS.md).

For per-step pressure, divergence and viscosity counts, build the separate
Linux phase probe. It records parallel barrier time, peer completion times,
replayable forcing and snapshot hashes. Build, replay and assessment commands
are in the [solver phase measurements](SOLVER_PHASE_RESULTS.md).

For per-member scheduling measurements, build `wade_member_probe` and use
the same profile entry point and fixture routes. The controlled replay
compares two logical CPU placements on the same physical core. The commands
and results are in the [member scheduling study](MEMBER_SCHEDULING_RESULTS.md).

For the two- versus four-thread comparison, `probe_team_size.py` checks the
observed teams and replays the same batches with the ordinary bridge.
The [team-size study](TEAM_SIZE_RESULTS.md) includes the controlled load,
snapshot and iteration checks, timings, and reproduction commands.

The [sustained default-worker profile](DEFAULT_PROFILE_RESULTS.md) measures
playback and loopback capture with the ordinary four-thread solver. Its
assessment checks headroom, deadline debt, covered input and skipped audio
time using the app's window reports.

The [catch-up replay](CATCHUP_RESULTS.md) compares clock resets with recovery
from the native input history. It uses recorded batch costs, validates the
resulting forcing and particle trajectories, and reports skipped input and
deadline debt for isolated and clustered stalls.

The [live worker catch-up trial](WORKER_CATCHUP_RESULTS.md) exercises the opt-in
250 ms policy under timed Flutter playback stalls. It measures recovery and input
age and checks applied forcing and particle snapshots in controlled worker runs.

The [sustained catch-up comparison](SUSTAINED_CATCHUP_RESULTS.md) measures
natural wake delays in playback and named loopback capture. The untraced
worker reports how many late batches consumed covered input. The comparison
includes skipped input time, callback age, deadline debt and headroom.

The [clustered-stall comparison](CLUSTERED_STALL_RESULTS.md) applies two
closely spaced timer holds in the running worker. It joins each Scene tick
to the snapshot it used, including repeated ticks during a stall, to measure
how long older input remains represented during recovery.

The [native lookbehind study](LOOKBEHIND_RESULTS.md) measures the input history available at each worker read. It checks full 3 ms substep coverage and callback age separately for playback and named loopback at 30 Hz.

The [sustained playback comparison](PLAYBACK_LOOKBEHIND_RESULTS.md) verifies 60 ms in-app music lookbehind across fresh starts, seek and restart. Microphone capture uses 80 ms. The [Linux capture packet comparison](CAPTURE_PACKET_RESULTS.md) measures 1,024- and 2,048-frame recorder delivery at that same setting.
