# Native ownership and intermediate batches

Measured on 6 December 2026. **Keep the existing 30 Hz cadence and 80 ms
lookbehind. Native ownership remains an opt-in probe.** These experiments do
not establish the under-100 ms input-to-visible target or resolve the earlier
strict compression/deadline failures. Phase 5 remains deferred.

The preceding [scheduling trial](SCHEDULING_RESULTS.md) left thread migration and
OpenMP team management as hypotheses for integrated jitter. The new bridge
records actual caller/execution thread transitions. All six short app trials
recorded **zero caller transitions**, including direct execution. A dedicated
native owner therefore did not remove an observed migration in these runs, and
it did not consistently improve the measured scheduling results. This does not
prove Dart isolates can never migrate or identify the cause of the remaining
long batches/wake delays.

## Implementation and controls

`FluidExecution.isolate` remains the default. `nativeThread` constructs, advances,
copies and destroys the same solver on one native OS thread, releasing idle
OpenMP resources after calls. A synchronous condition-variable handoff has one
command slot, borrows input/output buffers until completion and creates no work
or snapshot queue. Its command closure stays on the waiting caller's stack.
Destruction releases resources on the owner and joins it. The Dart isolate still
schedules every batch; this is **not a native pacing loop**.

`nativeThreadRetained` additionally retains its OpenMP team between calls. It is
an experimental comparison, with idle CPU cost dependent on the process wait
policy. No OpenMP environment setting is changed by the library. Existing
single-world ownership, fixed 3 ms steps, 935 particles, four OpenMP threads,
viscosity, forcing, common settling and bounded snapshot demand are preserved.
ABI 2 gains additive create/stats operations; the rebuilt bridge is required.
Particle/snapshot layouts remain 20/48 bytes.

Six uint64 stats record call count, caller transitions, execution transitions,
first/last execution TIDs and the last caller TID. They exclude stats reads and
destruction. Snapshots/ten-second metrics include execution mode, caller and
execution transitions and current execution TID. These counters restart with
the world, include startup and do not count distinct threads or migration time.
They identify the OpenMP calling thread, not every team worker.

## Headless screen

Each case used a fresh process, 500 settling steps and nine simulated seconds
of the identical synthetic 6 Hz, 6 m/s² experiment at ν = 1e-6 m²/s. Work includes
advance, resource release, owner/caller dispatch when selected, and snapshot
copy. CPU includes all process threads; 100% is one logical CPU. The final batch
finishes slightly before the nine-second wall deadline when capacity permits;
there is no terminal idle sleep. Results select integrated experiments and are
not app or hardware latency measurements.

| Batch | Direct capacity / CPU | Owner with release capacity / CPU | Owner retaining team capacity / CPU |
| --- | --- | --- | --- |
| Original 30 Hz | 1.923× / 205.7% | 1.979× / 198.7% | 1.810× / 324.5% |
| 6 ms | 1.833× / 211.6% | 1.742× / 215.3% | 1.652× / 357.0% |
| 12 ms | 1.862× / 210.5% | 1.786× / 215.0% | 1.768× / 354.4% |
| 18 ms | 1.869× / 210.7% | 1.805× / 214.6% | 1.799× / 353.9% |

A separate `GOMP_SPINCOUNT=10000` screen tested all three modes at 30 Hz/12/18 ms.
Retaining the team used 235.1–250.2% CPU and gave 1.624–1.691× capacity, compared
with direct 204.8–215.3% CPU and 1.825–1.931× capacity. Lower idle spin reduced
its CPU cost without establishing a capacity advantage. These are sequential
screens with uncontrolled host/thermal conditions, not randomized benchmarks.
No alternate spin setting was selected for the app.

An alternating-caller screen used two persistent single-thread executors,
serializing each complete advance/copy before alternating. Direct execution
recorded 270/750 caller and execution transitions at 30 Hz/12 ms; the owner
modes recorded the same caller transitions and **zero execution transitions**.
Thus the identity instrumentation distinguished a deliberate migration control.
Both dispatch overheads were included in work. This artificial caller pattern
was absent in the app observations.

All **27 headless cases** produced identical final particle bytes:
`aa45051c42eae85b9a01823a72cabcf0cb4e2d30f04d81af806040564b1f9b50`,
and final energy 0.042985724614330915 J. Sampled compression still exceeds 0.1%
in parts of this screen; no earlier strict failure is relabelled as passing.

## Same-build app screen

One profile AOT build of `profile_scheduling.dart` was launched with explicit
runner arguments. Each trial used the same original 336 s fixture, isolated
music output, 80 ms lookbehind, ν = 1e-6 m²/s, gain 4, unchanged 2 Hz envelope/
6 Hz carrier, 1280 × 720 Scene view and Impeller OpenGLESSDF. Native audio/DSP,
particle rendering, physics and source settings were unchanged. No owned second
solver or compiler ran alongside the profiles. Other host activity and thermal
state were not controlled; the sequential differences do not establish cause.

Each short trial requested 78 s after input confirmation. The table uses six
whole ten-second windows, about 60.1 s per trial. Windows must be bracketed by
active reports of the same source/session/epoch, with no report gap over three
seconds; the preceding metric end must have at least eight simulated seconds.
Startup, input selection and EOF are excluded. Headroom derives from cumulative
work divided by physical time advanced, covering every batch. It excludes timer
waiting, UI/raster/device cost. `worker_p95_ms` still samples batches visible at
display ticks; cumulative maxima cover all batches since reset, including startup.

| Execution | Batch | Worker headroom range | New steady clock rebases | Hook receipt → Scene window p95 |
| --- | --- | --- | --- | --- |
| Direct | Original 30 Hz | 27.67–30.96% | 0 | 106.899–113.358 ms |
| Native owner | Original 30 Hz | 25.32–32.42% | 1 | 94.974–107.482 ms |
| Direct | 12 ms | 26.89–31.46% | 0 | 109.449–112.932 ms |
| Native owner | 12 ms | 21.94–27.42% | 2 | 108.759–117.382 ms |
| Native owner | 18 ms | 22.22–27.86% | 2 | 108.458–118.788 ms |
| Direct | 18 ms | 23.80–28.05% | 2 | 110.053–144.684 ms |

All short populations cleared 20% work headroom, with zero new uncovered drive
steps and zero caller/execution transitions. The owner reduced one age estimate
in the 30 Hz trial while introducing a steady clock discontinuity; the complete
screen gives no consistent improvement supporting a default change. A rebase
preserves physical substeps but drops lost wall time and may bypass old valid
input. Zero uncovered steps and about 30 displayed fps do not prove faithful
input-clock progression. All raw startup counters remain in the logs.

## Sustained retained defaults

The retained default was measured separately for both sources using the same
profile AOT build and 330 s requested runs. Each accepted population contains
31 complete windows after warmup and at least 300 s in one uninterrupted native
input epoch. The microphone was selected by its visible **Wade PCM capture**
label; PipeWire graph/client identity verified `wade_capture → alsa_capture.wade`
and the owned `paplay → wade_probe` route. These are isolated loopback sources,
not microphone/speaker hardware-response measurements.

| Measure | Music | Microphone |
| --- | --- | --- |
| Complete steady wall population | 310.514836 s | 310.636623 s |
| Weighted displayed fps | 29.96636 | 29.99646 |
| Worker headroom range | 20.0346–32.2139% | 21.2383–31.0212% |
| Windows below 20% | 0 / 31 | 0 / 31 |
| New steady worker-clock rebases | 5 | 7 |
| Physical seconds advanced / wall second | 0.996841 | 0.996016 |
| New steady uncovered drive steps | 0 | 0 |
| Estimated source-bin age: window p95 range | 86.449–143.017 ms | 95.756–122.342 ms |
| Native-hook receipt → Scene: window p95 range | 81.111–135.675 ms | 89.181–109.306 ms |
| Worst UI / raster window p95 | 1.841 / 33.936 ms | 1.692 / 2.943 ms |
| Worst display-sampled batch p95 | 33.202 ms | 29.613 ms |
| All-batch maximum work / debt / wake since reset | 283.884 / 329.941 / 330.039 ms | 456.567 / 435.519 / 435.603 ms |
| Maximum native DSP/history processing | 1.288 ms | 0.710 ms |
| Fresh process samples / span | 330 / 329.155 s | 330 / 329.151 s |
| Largest fresh process sample gap | 1.001247 s | 1.001626 s |
| Fresh-report RSS range | 282.801–311.113 MiB | 267.781–296.031 MiB |
| Median process CPU | 332.81% | 336.84% |
| Process thread range | 24–41 | 19–25 |

Both measured populations pass the **worker-work headroom** threshold. They do
not pass clock continuity or full input-to-visible latency. Five/seven rebases
bypass about 0.981/1.238 s of wall time across these populations; physical
substeps are retained. The microphone's final raw counter is eight, including
one rebase before the selected population; the steady total is seven. Native
input epoch stayed six in each source, with zero reported input resyncs,
invalid packets or clipping. Frame counts begin at the adapter and do not prove
hardware sample continuity.

Fresh process statistics include samples whose latest report changed within
three seconds. Full raw traces also preserve startup/cleanup; these RSS ranges
are not a leak-freedom proof. No cgroup CPU quota or recorded throttling was
found in a saved mid-run observation of the app's cgroup/ancestors; those shared
IDE counters do not isolate the cause of an individual delay. A post-run GLX
query on the display reported NVIDIA GTX 1050 Ti; the app reports Impeller
OpenGLESSDF. This is not a measurement of per-pass GPU or upload time.

## Verification and evidence

The original 36 s audio fixture was run on the native owner in six-step/18 ms
batches at ν = 1e-6, 1e-4 and .01 m²/s. Final kinetic energies reproduced the
recorded reference exactly, with differences **0.0 J** at all three viscosities:
0.00836916717531044, 0.001193143701253638 and 0.0000036760257124727826 J.
Finite/containment/iteration guards and whole-block rejection passed. This is
an execution/grouping regression, not a new convergence or material calibration.

Six repeated native lifecycle runs deliberately changed caller threads, checked
invalid creation/steps/capacity/nonfinite/out-of-range forcing, proved rejection
before any step, verified all particle IDs and exact repeated particle bytes,
and checked that each destroyed owner TID disappeared after join. Seven Dart
worker cycles covered direct default/1/2/12-step and owner default/5-step modes,
including the retained-team mode: all passed bounded demand, owned snapshots,
pause/resume, reset, clocks and shutdown checks (214 snapshots).
The standalone handoff passed **8,000 calls, 400 propagated exceptions and eight
joined lifetimes** under Clang 21 ThreadSanitizer. GCC's sanitizer runtime was
absent; installed Clang supplied the working sanitizer. Its scope is the command
handoff, not the solver/OpenMP implementation. The rebuilt adhesion check passed
192,048 cases. Dart fixes/formatting, Flutter analysis and all seven Flutter tests
passed; live verification is recorded separately below.

The opt-in owner/18 ms debug app ran active music, pause/zero-force/resume and
track restart checks, then passed hot reload and active-audio hot restart with
no Dart runtime errors reported. Its actual snapshot showed execution mode 1,
18,000 μs quantum, 80,000 μs lookbehind and zero execution transitions. Hot
restart joined the old owner TID, created a different owner, cleared source
frames and left zero owned audio nodes. Debug screenshots/logs are saved;
their timings are not performance evidence. A separate controlled 400 ms
SIGSTOP/SIGCONT check recovered the legacy audio worker clock, and original
ABI compatibility/lifecycle checks again passed all 12 cycles with exact
repeat energy. Final formatting changed zero files; analysis and scoped BLoC
lint passed. The formatting tool retained its package-include warning while
analysis was clean. Test apps, playback and owned loopback modules were removed,
and original default audio devices were unchanged.

Raw artifacts are in ignored `.local/ownership`: all 27 headless CSV/JSON/logs,
bridge/build baselines, native forcing, sanitizer/worker logs, per-app source
archives, AOT/native/source hashes, one-second CPU/RSS/thread traces, inspected
screenshots and PNG/SVG plots. `ownership_reference.json` preserves the compact
assessment, full accepted metric windows and provenance/hashes. Two unsuccessful
file-picker automation trials are retained and excluded; one exited with SIGSEGV
when its unready native picker was closed through XDestroyWindow. The first
window filter was corrected to require the app PID, picker confirmation was
allowed to settle, and subsequent owned apps were terminated explicitly after
measurement. The saved coredump localizes the crashing main-thread stack to GLib
`g_weak_ref_get` through a Flutter GTK timeout; it does not identify a fluid
solver crash. Its underlying teardown cause was not further isolated.

`assess_ownership.py` rejects empty/nonfinite accounting, wrong modes/identities,
changed runtime sources, mismatched native libraries and a claimed sustained
population below 300 s. Controlled empty/nonfinite/owner-migration/short-population
inputs were rejected. It requires at least 50 s for short screens. Native and
current source hashes are validated against the measured archives before a
reference is saved. These checks do not prove absence of leaks or hardware loss.

Reproduce the headless cases and owner forcing with the commands in the
[audio instructions](README.md) and [native package](../../packages/wade_fluid/README.md).
The saved local runner shows the exact profile controls and engine environment;
it verifies window process ownership and selects the microphone loopback by its
visible name. Normal flavor entry points still use `const App()` and the default
worker. The prototype keeps native ownership available for further controlled
investigation without changing those defaults.

Next address the remaining timing mechanism and input/transducer budget. A
stable execution thread alone did not remove integrated jitter. The unchanged
80 ms lookbehind plus the documented 55 ms envelope half-rise consume about
135 ms under that filter metric, before upstream/fluid/display response. A
visible-response threshold also depends on input level and gain/clipping and
has not been calibrated. Smaller capture buffers and a faster transducer
need explicit coverage/forcing/refinement checks, followed by a controlled
hardware-response threshold and clock reference. Do not infer completion of
phase 4 from a smaller delivery-age number.
