# Worker stall attribution on Linux

This investigation follows the [native ownership comparison](OWNERSHIP_RESULTS.md).
It measures what consumed the time preceding each audio-clock rebase. The worker
advances 935 particles at 3 ms per step, in the original 30 Hz batches, using
the same audio forcing and 80 ms lookbehind. A start more than 120 ms late
triggers the existing rebase.

## Sustained baseline

| Steady population | Music | Loopback microphone |
| --- | ---: | ---: |
| Wall duration | 310.464 s | 310.545 s |
| Complete windows / traced batches | 31 / 9,249 | 31 / 9,148 |
| Clock rebases / total shift | 13 / 2.177 s | 16 / 5.643 s |
| Windows below 20% worker headroom | 2 | 1 |
| New uncovered audio steps | 0 | 0 |
| Median / p95 solver time | 23.54 / 29.03 ms | 23.38 / 28.72 ms |
| Maximum solver time | 179.47 ms | 1,011.08 ms |
| Maximum snapshot and stats copy | 0.198 ms | 0.172 ms |

Solver time exceeding its scheduled batch budgets explains 92.5–99.7% of
each steady music rebase and 98.4–99.9% of each microphone rebase. The
microphone's largest shift was 1,095.6 ms. Across two preceding batches,
one solve took 1,011.1 ms, including 815.3 ms charged to the calling thread.
The worker armed the next timer after the debt had accrued. Across a 1,261 ms
Linux observation bracketing the episode, the execution thread spent about
209 ms runnable and waiting for CPU. This supports a scheduling contribution.
CPU time inside the solver includes arithmetic, diagnostics and OpenMP waits.
These counters cannot assign the remaining time to a particular pressure
iteration, barrier or system process.

All steady steps used covered input and the audio adapters reported zero
resyncs. A worker rebase changes which wall-clock interval later steps consume.
The worst ten-second worker headroom was −8.58% for music and −61.83% for
microphone. Negative headroom means more worker time elapsed than simulated
time advanced within the window. Previous runs on this host met the target in
every window. Neither those passes nor the new failures establish a worst-case
guarantee over other host conditions.

## Shorter OpenMP spin wait

Each candidate profile used the same AOT build, 336 s fixture, 1280 × 720
Linux Scene and four-thread solver. Only the child process received
`GOMP_SPINCOUNT=10000`. PipeWire links verified the owned music output and
named microphone loopback. The four traced populations cover 36,966 physical
batches and all 42 corresponding steady rebases.

| Candidate population | Music | Loopback microphone |
| --- | ---: | ---: |
| Wall duration / complete windows | 310.509 s / 31 | 310.499 s / 31 |
| Traced physical batches | 9,268 | 9,301 |
| Headroom range | 21.04–32.86% | 23.42–30.53% |
| Clock rebases / total shift | 10 / 1.588 s | 3 / 0.441 s |
| Median / p95 / max solver time | 23.68 / 28.89 / 296.98 ms | 24.21 / 28.65 / 210.89 ms |
| New uncovered audio steps | 0 | 0 |

Shorter spinning passed the worker-work threshold in both candidate runs and
recorded fewer clock rebases. The candidate music trial still had a slower
worst solve than baseline music. These sequential trials on an i5-8300H had
uncontrolled background load and thermal conditions. The controlled repeats
below also gave mixed results. Keep the existing app wait policy. The remaining
diagnostic target is the long solver call itself. Record pressure, divergence
and viscosity iteration counts and elapsed phases on the same batch, including
OpenMP waits, to distinguish extra physical work from synchronization before
changing numerical settings.

A separate music run with tracing disabled used the same AOT build and
default OpenMP settings. Its 6 accepted windows covered 60.099 s,
with 0 steady rebases and 30.28–32.47% worker headroom.
This shorter control cannot quantify a rare-stall rate or the causal timing
cost of tracing. An earlier untraced control was interrupted before the
runner's final capture and is excluded. Its raw partial log is preserved.

## Controlled CPU sharing

The helper and one OpenMP team member shared a logical CPU for the middle
30 batches. The other 120 batches of each run had the same affinity and an
idle or exited helper. The helper observed solver thread masks for CPUs
0, 1, 2 and 3. Every trial produced identical snapshot bytes across all 150
batches, including energy, particle positions, velocities' magnitudes and IDs.

| Trial in order | Median solver time outside contention | Median during contention | p95 during contention |
| --- | ---: | ---: | ---: |
| Default, first | 16.91 ms | 35.74 ms | 42.93 ms |
| Spin 10,000, first | 19.01 ms | 33.85 ms | 42.80 ms |
| Spin 10,000, second | 17.28 ms | 36.12 ms | 53.93 ms |
| Default, second | 17.11 ms | 33.76 ms | 49.69 ms |

CPU sharing pushed the median solve beyond the 33.33 ms batch budget in
every case. Changing the wait policy gave mixed results across repeats.
This establishes sensitivity to the specified load. The desktop trials
ran with unrestricted affinity and uncontrolled background activity.

## Measurement

Set `WADE_WORKER_TRACE` to an unused CSV path when launching the Linux
`profile_scheduling.dart` entry point. The worker creates the file exclusively.
Ordinary app entry points use the original advance functions. The diagnostic
advance calls the same solver and guards and measures elapsed time and calling
thread CPU time around both advancement and OpenMP soft release. The solver
interval includes validation, OpenMP team setup, substeps and per-step safety
measurements. Thread CPU includes spinning and excludes work done on the other
team threads. Subtracting it from elapsed time cannot distinguish blocking
from preemption.

Each attempt records its generation, batch, step count, nominal start/deadline,
timer arm and wake, input preparation, FFI return, and snapshot/stats completion.
A zero-step row records a rebase before the next physical step. Transfer
preparation measures construction and sending of requested snapshots since
the preceding attempt. Its time can overlap the requested timer wait.
Receiver-side delivery age is available separately in the Scene metrics.
The worker buffers up to 32 rows, writes on each rebase and flushes on close.
A process terminated after capture can lose the final partial block.
The assessment requires coverage of every accepted window, including its
endpoint snapshots, and checks traced physical steps and rebase counts.

To reconstruct a rebase, walk backwards until the previous batch finished
before the next scheduled start, the schedule changed, or another rebase
intervened. Charge the available batch budgets against the measured solver
time, then add release, FFI overhead, input preparation, copying and the elapsed
gaps between batches. Together with the initial wake offset these terms must
sum to the recorded clock shift within 2 μs. This distinguishes a single late
wake from debt accumulated over several slow batches.

## Physics and implementation checks

The timed and ordinary native calls matched all snapshot bytes on each of 135
batches per execution mode, 405 pairs overall, alternating synthetic and
external input. Invalid blocks were rejected before the first physical step.
The original 12-cycle bridge check also reproduced 0.012731651509570868 J.
With the candidate spin setting, the 36 s audio fixture reproduced the original
final kinetic energies at all three viscosities with zero numerical difference.
The pinned adhesion check passed 192,048 cases. Four accounting tests cover
idle late wake, inherited debt, accumulated overruns and a missing batch.

The five completed app profiles used one archived AOT build. Post-profile
Dart edits added finalization and error cleanup for opt-in trace resources
and resolved analyzer findings. The native bridge and physical computation
used by those profiles are identical to the final versions. Final worker
checks passed seven lifecycles with 222 snapshots, including clean-close
partial-block flush and exclusive-file rejection. Dart fixes, formatting,
Flutter analysis, scoped BLoC lint and all seven Flutter tests passed. A final
debug run with tracing active hot-reloaded, hot-restarted, produced a new
generation of trace data and exited cleanly. The first debug trace was moved
before restarting to preserve it. The debug output includes a GTK accessibility
assertion at startup. The Scene and worker then initialized successfully.
All owned test processes exited and both temporary loopback modules were
removed. The original default audio devices were verified after cleanup.

## Reproduction

Build the bridge and profile app from the repository root.

```sh
python3 tools/fluid_probe/build.py --precision float --bridge
flutter build linux --profile -t tools/audio_probe/profile_scheduling.dart --dart-define=WADE_MEASURE=true
```

With a fresh output directory and the existing audio fixture/loopback prepared,
the measured desktop runner and source/binary manifests are saved in
`.local/stalls`. It launches with `--steps=0 --execution=0 --lookbehind-us=80000`.
The reduced-spin trial adds `GOMP_SPINCOUNT=10000` only to the child app.
An untraced control omits `WADE_WORKER_TRACE`. Select the named loopback input
for microphone trials. Each sustained trial requests 330 s. The assessment
uses complete ten-second windows bracketed by continuous reports within a
single active input epoch after warmup and requires at least 300 s for a
sustained result. It also checks the archived sources, packaged bridge and
matching AOT binaries/fixture.

```sh
python3 tools/fluid_probe/test_timed_advance.py
python3 tools/audio_probe/probe_solver_contention.py .local/stalls/contention
```

The native contention control starts a fresh process for each default, lower
spin, lower spin, default trial. It pins the four-thread team to four distinct
physical cores and runs one additional runnable thread on the last logical CPU
for the same 30 selected batches in each trial. Its CSV records every measured
batch, including recovery. All 150 snapshots per trial contribute to a cumulative
hash. Production and integrated profile processes use the host's ordinary
affinity. Results from the forced-contention control apply to that setup.

The archived comparison and plots can be regenerated with the following commands.

```sh
python3 tools/audio_probe/assess_stalls.py --archived \
  .local/stalls/{music,microphone,spin-music,spin-microphone,untraced-music} \
  --output .local/stalls/assessment.json --reference tools/audio_probe/stall_reference.json
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python \
  tools/audio_probe/plot_stalls.py .local/stalls/assessment.json .local/stalls/plots
```

By default the assessor also verifies the current runtime sources. The
`--archived` flag verifies the archived runtime sources and requires the same
source, fixture and binary hashes across the compared profiles. Raw CSVs,
one-second process samples, PipeWire route checks, start/end screenshots, the
measured bundle and per-event accounting are in `.local/stalls`. The stage
chart and the timeline of the largest rebase are saved as PNG and SVG in
`.local/stalls/plots`. The Linux scheduler observer started partway through
baseline music. It bracketed one of its 13 steady rebases and all 16 baseline
microphone rebases. Observer intervals include the reported time on either
side of each event. A separate 1,000-read check bracketed the local Dart and
Linux monotonic clock difference within ±1 μs.
