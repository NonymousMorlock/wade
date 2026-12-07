# Native fluid worker prototype

This local Dart package connects the pinned SPlisHSPlasH solver to the Linux app.
The solver setup, physical diagnostics, and forcing live in `native/world.h`,
shared with the headless probe. It uses the measured `runtime_profile.json`,
including common settling, fixed 3 ms steps, float SIMD, and four OpenMP threads.

Build from the repository root:

```sh
flutter pub get
python3 tools/fluid_probe/build.py --precision float --bridge
flutter run -d linux --enable-flutter-gpu -t lib/main_development.dart
```

The first native build fetches pinned dependencies. It requires the Git,
Python, CMake, Make, C++17 and OpenMP tools described in the
[probe instructions](../../tools/fluid_probe/README.md).
The bridge is a Release shared library with position-independent static
solver dependencies. It retains upstream host-specific AVX2/FMA optimization;
this build is for the measured development machine, not a distributable binary.
Linux CMake bundles it as `lib/libwade_fluid.so` and rejects stale/unrecorded
builds using the source and library hashes in its build manifest. Rebuild the
native library after changing native sources or the runtime profile. Native
changes require a full app relaunch. Dart hot reload/restart remains supported.
All downloaded sources and binaries stay under ignored `.local/fluid_probe`.
Dependency licenses remain inventoried in
[DEPENDENCIES.md](../../tools/fluid_probe/DEPENDENCIES.md).

## Ownership and timing

`FluidWorker` owns a Dart isolate. That isolate alone calls the synchronous C
ABI: create, advance, copy snapshot, destroy. One world can exist per process
because the upstream solver uses singletons. C++ exceptions become failure
codes at the ABI boundary; detailed failures go to stderr. Dart surfaces worker
errors in application state. No native solver pointer reaches Flutter.

ABI 2 uses the recorded 935-particle layout, 1.5 s common settling and 3 ms fixed
step. The default worker advances 100 substeps every nine 30 Hz deadlines, using
integer step counts and a monotonic process clock independently of rendering.
`FluidWorker(stepsPerBatch:, audioLookbehindMicros:)` exposes these scheduling
choices for probes: an explicit 1–12 steps selects a uniform batch; null retains
the default cadence. A 6 ms / 60 ms trial failed the integrated headroom gate
and was not selected as the default. OpenMP team settings are applied on
each entry because Dart isolates can move between OS threads. The native bridge
soft-releases OpenMP resources before yielding to Dart, preserving fast barriers
inside each batch without keeping idle teams spinning between calls. Rendering never
drives solver time. Pause freezes the world; resume rebases deadlines without
simulating the paused interval. Reset destroys/recreates the world and reruns
common settling, including the viscosity warm-start reset and reproducible kick.
Synthetic forcing retains its exact substep integral. ABI 2 adds
`wade_advance_driven`: one finite, bounded [-6, 6] m/s² mean per fixed step.
The entire block is validated before any step; settling ignores external drive.
The worker integrates the overlap of timestamped audio bins with each substep.
The app's `FluidDrive.nativeAudio` reads a shared 768 ms native history directly
from the solver isolate. The app configures each world with 60 ms lookbehind
for music or 80 ms for microphone capture. An explicit worker timing override
applies to all worlds in that probe. `native/audio` builds as a
separate small C++17 library in Linux CMake; it uses the pinned plugins' exported
hooks without changing their sources. PCM buffers are processed and released
synchronously before those hooks return. Source receipt times/frame sequences
are recorded at these hooks, not at ADC/DAC hardware. UI stalls do not queue PCM
into Dart. The original `FluidDrive.audio` owned-packet path (one packet in flight
plus 144 ms coalesced, 768 ms worker history) remains available for headless
regression checks. Missing intervals contribute zero in both paths.
Source epochs discard stale input after seek/reset/interruption. Audio worker
starts over 120 ms late rebase the input clock and report a resync; physical
steps are preserved and lost wall time is not simulated. See the
[audio contract](../../tools/audio_probe/README.md) for conversion, timing
estimates, plugin buffering limitations and remaining latency gates. Native
delivery-to-Scene timing is recorded separately from estimated source-bin age;
neither measurement includes hardware, filter or fluid response latency.

`execution: FluidExecution.nativeThread` is an opt-in ownership experiment.
The Dart isolate still schedules every batch and calls the synchronous ABI;
one native OS thread constructs, advances, copies and destroys the solver.
Its single command slot borrows caller buffers until completion and adds no
work/snapshot queue. Destruction releases OpenMP resources and joins the owner.
`nativeThreadRetained` additionally keeps its OpenMP team between calls; its
idle CPU cost depends on the process wait policy. Neither mode is an app default.
The additive ABI 2 operations `wade_create_execution` and `wade_thread_stats`
require rebuilding the bridge. Six uint64 counters identify calls, caller and
execution transitions, first/last execution TIDs and the last caller TID.
The worker retains a reusable 48-byte stats allocation and copies transition
counts/identity into snapshots. Metrics report cumulative counts since reset.
A transition count is not a count of distinct threads or time spent migrating.
See the [ownership measurements](../../tools/audio_probe/OWNERSHIP_RESULTS.md).

The worker retains one reusable 48-byte metadata allocation and one 18,700-byte
particle buffer. Each mixed particle record is float32 x/y/z/speed plus uint32
stable ID in native byte order. A pull request copies this into
`TransferableTypedData`; materialization gives Flutter owned bytes. At most one
snapshot request and one control command are in flight. A slow renderer gets the
latest copied state when it asks; there is no growing snapshot queue. The app
retains the latest packet and updates 935 persistent instance matrices by ID.
Measurement windows also retain their first and last snapshot for cumulative
work accounting; this adds bounded packet retention, not a growing queue.
Old experiment packets are rejected by generation. BLoC emits control/lifecycle
state only, not particles. Measurement histories are capped and cleared in ten
second windows. Native allocations have finalizer fallbacks, and normal shutdown
explicitly destroys the world and frees buffers on the worker.

The scene uses one low-resolution icosphere batch, a container frame and a base.
It displays physical snapshots directly, without fabricated wave motion or
surface reconstruction. HUD snapshot age is measured from native copy completion;
it naturally grows while paused. Worker debt is lateness relative to its
monotonic batch deadline. Cumulative work, batch counts and worst work/debt/wake
times cover every batch since reset, including batches between display snapshots.
The ten-second metrics derive worker headroom from total work divided by physical
time advanced; this excludes audio-device, UI/raster and idle scheduling costs.
The reported `worker_p95_ms` still samples the last batch observed at display
ticks, rather than all batches. These measurements do not establish audio latency.

## Verify and measure

```sh
python3 tools/fluid_probe/test_bridge.py
python3 tools/fluid_probe/test_ownership.py
# Add --physics PATH_TO_COMPLETED_SUITE to compare final energy with the probe.
dart run tools/fluid_probe/check_worker.dart
flutter analyze
flutter test

# Profile the complete UI, native solver and snapshot path:
flutter run --profile -d linux --enable-flutter-gpu -t lib/main_development.dart \
  --dart-define=WADE_MEASURE=true --dart-define=FLUTTER_SCENE_PROFILE=true
```

The `WADE_METRICS` JSON lines report ten-second windows: SceneView ticks,
distinct snapshots, Flutter UI/raster p95, worker/copy/apply time, transfer time,
snapshot age and maximum observed worker debt. Transfer ends at Dart packet
materialization; instance application ends before the Scene render pass.
Flutter raster timing and the engine's ScenePass logs cover later rendering
work. The installed engine does not emit encoder/instance-pack samples for this
fully opaque scene; those counters finish in its translucent pass. The report
therefore makes no separate GPU upload or DMA timing claim. Debug timings are not
used for performance conclusions. See
[INTEGRATION_RESULTS.md](../../tools/fluid_probe/INTEGRATION_RESULTS.md).

Linux is the tested integration target. Other native platforms show an unsupported
message; web selects a non-FFI stub. Mobile/web solver backends, hardware audio
clock alignment, surface reconstruction and calibrated material properties
remain later milestones. The earlier strict runtime jitter/compression failures
remain open; they are not erased by passing the probe or displaying particles.
