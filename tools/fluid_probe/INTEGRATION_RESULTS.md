# Linux native worker and Flutter prototype

Recorded 5 December 2026 on the Intel Core i5-8300H Linux development machine,
Flutter 3.50.1 / Dart 3.14.0, flutter_scene 0.24.6, Impeller OpenGLESSDF,
1280 × 720. The app now displays the actual solver's 935 particles in a retained
instanced scene, with pause/resume, reset, viscosity and synthetic drive controls.
The worker and headless probe share `packages/wade_fluid/native/world.h`.
Build, protocol and ownership details are in the
[package instructions](../../packages/wade_fluid/README.md).

## Verification

- The refactored headless probe passed all 21 cases and all 99 physical checks.
- The Release bridge passed the 192,048 adhesion regression checks.
- C ABI checks covered invalid settings, capacity and step guards, singleton
  exclusion, 12 create/destroy cycles, stable particle IDs and containment.
  Repeated final energy matched exactly and agreed with the headless probe
  within 1e-6 J.
- Actual Dart worker checks covered three start/reset/dispose cycles, pause,
  resume without accumulated pause debt, owned packets surviving native writes,
  and 1,000 repeated requests yielding one response. A final same-turn
  inactive/hidden/inactive/resumed transition also returned to running, with
  no busy command, stale background flag, or runtime error.
- Flutter analysis, widget startup testing, hot reload and hot restart passed;
  runtime error inspection found no Dart/Flutter exceptions. The existing GTK
  Atk warning remains in the launch log, as in the rendering baseline.

BLoC lint passes on `lib test packages/wade_fluid/lib`. The root `.` invocation
encountered a missing `.agents` path in the tool environment; the scoped check
covers all 21 source/test files.

## Measurement method

Run in profile mode using the command in the package instructions, with the
other owned solvers/builds stopped. Compile-time measurement flags save ten
second `WADE_METRICS` windows and engine CPU pass timing to stdout. No particle
text export runs in the app. A small process-memory sampler reads only this
app's resident/peak memory every five seconds after warmup. Captures briefly
inspect the app window; all raw data stays in `.local/integration/`.

Scene rate counts SceneView ticks. Distinct snapshot rate counts changed
physical step IDs. Flutter's frame callback supplies UI/raster timing; instance
application times the retained matrix edits. Transfer runs from the worker's
send timestamp to Dart materialization and includes scheduling delay; it excludes
request waiting and construction of the transferable buffer. Snapshot age runs
from native copy completion to the render tick. Worker debt is lateness relative
to the next fixed 30 Hz deadline. Debt/compression in packets are sampled state,
not an exhaustive new sustained physics assessment.

The installed engine emits ScenePass/Resolve/Fxaa CPU timings. Its separate
encoder/instance-pack counters finish in the translucent pass and are absent
for this fully opaque scene. Raster timing covers the actual rendering path;
no isolated GPU upload/DMA timing is claimed.

## Sustained result

The run saved 32 complete ten-second windows. Excluding the first warmup
window leaves 310.56 seconds, with 29.99 displayed fps and 29.85 distinct
snapshots/s. The last logged simulation time is 319.266 s.

| Measurement | Range across steady ten-second windows |
| --- | ---: |
| SceneView rate | 29.80–30.05 fps |
| Flutter UI p95 | 1.348–1.545 ms |
| Flutter raster p95 | 1.950–2.508 ms |
| Snapshot age p95 | 21.73–43.97 ms |
| Send-to-materialization p95 | 1.667–8.142 ms |
| Instance matrix application p95 | 0.103–0.141 ms |
| Native worker frame work p95 | 26.050–29.221 ms |
| Native snapshot copy p95 | 0.006–0.007 ms |
| Largest observed recovered worker debt | 103.071 ms |

The final capture shows zero current debt. The retained plot includes all
spikes. Snapshot age stays bounded rather than growing with run duration.
These are per-window percentiles, not a pooled whole-run percentile or a claim
that every frame met its deadline.

The post-warmup process sampler recorded 47 readings over 230 s: resident
memory ranged from 275.27 to 284.55 MiB, first/last 277.49/279.21 MiB,
with process peak 286.86 MiB. This includes Flutter and the graphics driver;
it is not the native solver's isolated memory usage.

After the sustained measurement, visibility reconciliation was hardened for a
hide/restore event arriving during a pending control acknowledgement, and the
snapshot callback/platform-loading boundary was cleaned up for BLoC lint.
The measured manifest retains the exact earlier source hashes; final debug
reload/restart and control checks cover these follow-up changes. The solver,
fixed-step loop and retained instance update path retain the measured behavior.

## Saved evidence

- `.local/integration/profile.log`: complete profile log and measurement windows.
- `.local/integration/manifest.json`: exact measured source/build fingerprints.
- `.local/integration/process-memory.csv`: post-warmup app memory samples.
- `.local/integration/plots/integration.png` and `.svg`: timing and memory plots.
- `.local/integration/particles-profile-start.png` and `particles-profile-end.png`:
  low-viscosity synthetic drive in profile mode.
- `.local/integration/high-viscosity-debug.png`: the selected 0.01 m²/s preset.
- `.local/integration/paused-debug.png` and `reset-paused-debug.png`: control checks.
- `.local/integration/debug.log`: visual/reload/restart console evidence.
- `.local/integration/physics-assessment.json`, `bridge-check.log`,
  `worker-check.log`, `lifecycle-check.json`, `analyze.log`, `flutter-test.log`:
  verification evidence.

The compact versioned measurements are in `integration_reference_results.json`.
Historical physics/runtime JSON files remain unchanged, identifying their
original executables and source hashes. New probe manifests also fingerprint
the extracted shared world.

## Decision and remaining work

This establishes the Linux particle integration prototype. It does not resolve
the earlier strict jitter or compression failures documented in
[RUNTIME_RESULTS.md](RUNTIME_RESULTS.md). The UI can keep displaying a recent
snapshot while the worker recovers, and diagnostics expose that age/debt. This
is not a hard real-time guarantee or an audio input-to-visible latency result.

Next is contiguous, timed PCM capture/playback and a documented shaker transfer
function inside the measured 4–8 Hz forcing bandwidth. Audio must remain on its
sample clock, with bounded buffers and gap/seek handling. Reconstructed liquid
surfaces and other platforms remain subsequent milestones.
