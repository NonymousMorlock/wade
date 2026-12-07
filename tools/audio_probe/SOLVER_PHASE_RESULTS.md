# Solver phase and parallel wait measurements on Linux

This follow-up to the [worker stall study](STALL_RESULTS.md) asks whether a
slow worker batch needs more solver iterations or takes longer to execute the
same physical work.

## What made the slowest batches expensive?

| Measurement on the same physical batch | Music | Loopback microphone |
| --- | ---: | ---: |
| Batch / 3 ms steps | 5,580 / 12 | 2,611 / 11 |
| Pressure / divergence / viscosity iterations | 143 / 12 / 0 | 104 / 11 / 0 |
| Same-size pressure iterations, median / p95 | 130 / 145 | 119 / 141 |
| Solver wall time, live → replay | 214.19 → 18.28 ms | 598.54 → 16.10 ms |
| Observed barrier and peer wait, live → replay | 103.09 → 2.54 ms | 318.34 → 2.61 ms |
| Pressure solve, live → replay | 41.40 → 7.56 ms | 277.73 → 5.60 ms |
| Divergence solve, live → replay | 26.07 → 1.41 ms | 62.60 → 1.08 ms |
| Viscosity CG solve, live → replay | 24.06 → 0.71 ms | 22.51 → 0.68 ms |

The comparison population includes the selected batch. Iterations are
summed over the batch. At this low viscosity the CG solver can accept its
initial guess with zero iterations while still spending time evaluating it.

Both peaks completed within the 33.33 ms batch budget on replay. The recorded
wait intervals grew by 100.54 ms for music and 315.73 ms for microphone,
accounting for 51.3% and 54.2% of their respective live-minus-replay elapsed
differences. Waiting occurred across multiple phases. Pressure occupied
277.73 ms of the microphone peak, including 177.90 ms at measured barriers
and unfinished peers. In the music peak the largest phase was other step work
at 122.54 ms, including 58.67 ms of measured waits.

Across all 16 steady rebases, the slowest solver call in each preceding
episode took 74.7–598.5 ms live and 15.4–26.3 ms on replay. To check a broader
population, select the slowest 1% of steady batches separately for each source
and pair each with its own replay. The 94 music pairs accumulated 1.931 s of
extra elapsed solver time, including 0.866 s (44.8%) of extra measured wait.
The 93 microphone pairs accumulated 6.016 s, including 3.104 s (51.6%) of
extra measured wait. These are signed sums over all selected pairs.

The two replays matched the ordered iteration counts and applied forces at
every step from world creation through the last steady window. All 19,397
batch endpoints matched both snapshot digests, covering 215,521 physical
steps including warmup. Different source timing gave each live world its own
forcing history. Each replay uses that world's recorded input.

## Integrated profiles

| Steady measurement | Music | Loopback microphone |
| --- | ---: | ---: |
| Wall duration / complete windows | 310.64 s / 31 | 310.54 s / 31 |
| Batches / physical steps | 9,310 / 103,444 | 9,236 / 102,622 |
| Worker clock rebases | 2 | 14 |
| New uncovered audio steps | 0 | 0 |
| Worker headroom range | 27.47–31.77% | 4.31–33.29% |
| Windows below 20% headroom | 0 | 3 |

The music trial and the named microphone loopback used the same generated
336 s fixture, archived scheduling-profile AOT and diagnostic bridge. The
worker ran at 30 Hz with 80 ms lookbehind. PipeWire links verified the app's
playback and capture routes. The two processes ran sequentially under ordinary
desktop scheduling. Both temporary audio modules were removed and the original
defaults verified. Only the diagnostic bridge was replaced in the copied bundle.
The ordinary bridge rebuilt to the exact SHA-256 of the previous stall study.

## What the probe measures

The diagnostic shared library uses the app's solver archive, 935 particles,
3 ms substeps, production tolerances, containment checks and four OpenMP
threads. It records the actual mean container acceleration applied at every
substep, with enough digits to recover the input double. Each world has its
own material and drive settings. Each batch endpoint also records separate
SHA-256 digests of the snapshot header and all 935 particle records.

Each substep has a monotonic wall-time interval and the solver's actual
pressure, divergence and viscosity iteration counts. Differences of the
upstream cumulative elapsed timers give pressure solve, divergence solve
and the conjugate-gradient solve inside Weiler viscosity. Viscosity assembly,
preconditioning and force application fall under other step work, along with
neighbour search, other forces, integration and the safety measurements.
Between-step instrumentation, CSV formatting, flushes and native entry costs
remain in the outer solver interval.

The diagnostic link wraps three libgomp calls from the pinned static archives.
For each four-member parallel region it records the end of each member's
outlined function. On the initiating thread it measures three disjoint intervals.

| Interval | Wall time charged |
| --- | --- |
| Barrier | Inside a wrapped `GOMP_barrier` or synchronizing `GOMP_loop_end` call |
| Unfinished peer | From completion of the initiating thread's outlined work to completion of the last peer, when a peer finishes later |
| Return tail | From the last member's completion to return from `GOMP_parallel` |

The reported observed wait adds the first two intervals. The return tail is
reported separately. All three are already included in their enclosing phase
times. These wall clocks include preemption and runtime bookkeeping.
They cannot distinguish spinning from sleeping, measure all internal libgomp
waits or identify which other process occupied a CPU. The remainder also
includes unmeasured synchronization. The probe verifies the flat four-member
regions assumed by this accounting.

## Controls and interpretation

Four short native controls replayed the same first 300 music batches in
ordinary, diagnostic, diagnostic, ordinary order. All 300 snapshots matched
in every run. Omitting the first 90 batches from timing gave median solver
times of 17.50, 17.50, 17.59 and 17.97 ms, respectively. These controls
check ordinary-bridge parity and the scale of typical measurement overhead.
Per-region timestamps and file output can still change thread scheduling.
The sustained measurements characterize the instrumented build on this host.
Replays omit the desktop app and run unpaced. They preserve the entire physical
trajectory while changing several execution conditions at once.

A separate 36 s audio-forcing check reproduced the original final kinetic
energies exactly at all three viscosities. Finite-state, containment, iteration
and whole-block rejection checks passed. The high-viscosity case reached nine
CG iterations in a substep, exercising the viscosity counter beyond the
zero-iteration values seen in the live profiles. Four phase-accounting tests
cover overlapping timings, a partial physical batch, an impossible outer
solver duration and exclusion of the return tail from observed wait.

The observed slowdown warrants a controlled thread-scheduling experiment
at the same forcing and tolerances. Measure when a delayed team member is
running, runnable or blocked in the pressure and remaining step work. Compare
team size or placement one variable at a time, then repeat both sustained
input trials before changing app defaults. The input-to-visible latency gate
remains open.

The compact [reference data](solver_phase_reference.json) record the build
and input hashes, both measured peaks, paired differences and physics controls.
Full per-step CSVs, every batch digest, accepted-window summaries, route
checks, app logs, screenshots and the PNG/SVG comparison are in
`.local/phases`.

## Reproduction

Build the ordinary bridge, then explicitly build the diagnostic library.
The latter requires the OpenSSL headers and libcrypto development library
for snapshot hashing.

```sh
python3 tools/fluid_probe/build.py --precision float --bridge
cmake --build .local/fluid_probe/flutter --target wade_phase_probe -j3
```

For integrated measurements copy the Linux scheduling-profile bundle into a
fresh directory. Copy `.local/fluid_probe/flutter/lib/libwade_phase_probe.so`
over `lib/libwade_fluid.so` **in that copy**. Start the copy with the engine
flags and isolated fixture routes in the [audio probe guide](README.md).
Set `WADE_PHASE_DIR` to an existing, empty result directory and
`WADE_WORKER_TRACE` to a new CSV path. Use
`--steps=0 --execution=0 --lookbehind-us=80000`. The app and ordinary bridge
can still be run independently. Phase files use exclusive creation. A process
terminated during a physical batch can leave an incomplete trailing record.

The assessor uses the previous study's whole-window criteria and rebase
accounting. It selects the native world by its first step's clock interval,
checks every selected batch against the corresponding FFI call and physical
step count, and requires complete native steps through the last accepted
window. It checks that per-phase parallel intervals fit the phase duration.
Its 2 µs allowance accommodates the local clocks' resolution and conversion.

For example, the following commands reproduce the analysis on a completed
profile with its source manifest, worker trace, process samples and app log.

```sh
root=.local/phases/music
python3 tools/audio_probe/assess_phases.py "$root" .local/phases/music.json
settings=$(jq -r .settings .local/phases/music.json)
last=$(jq -r .last_frame .local/phases/music.json)
python3 tools/fluid_probe/replay_phase_trace.py "$root/$settings" .local/phases/music-replay \
  --library .local/fluid_probe/flutter/lib/libwade_phase_probe.so --phases --through-frame "$last"
python3 tools/audio_probe/assess_phases.py "$root" .local/phases/music.json --replay .local/phases/music-replay
```

Repeat for the microphone directory. The native replay runs batches back to
back, from world creation through the selected endpoint. Every batch checks
both original snapshot digests. The paired assessment also compares the
ordered pressure, divergence and viscosity counts of every constituent step.
For an independent physics check, run the replay with its default library
and a fresh output directory to use the ordinary bridge.

```sh
python3 tools/audio_probe/test_phase_accounting.py
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_phases.py \
  .local/phases/{music,microphone}.json --output .local/phases/slowest-batches
```
