# Linux scheduling of individual solver workers

The [phase study](SOLVER_PHASE_RESULTS.md) found large waits even when the
particle state and iteration counts matched. This experiment measures the
four solver threads inside the same parallel region and tests how sharing
a logical CPU affects a replay.

## What happened in the app

| Steady measurement | Music | Loopback microphone |
| --- | ---: | ---: |
| Accepted wall time / batches | 310.69 s / 9,305 | 310.67 s / 9,315 |
| Physical steps / uncovered inputs | 103,389 / 0 | 103,500 / 0 |
| Worker clock rebases | 4 | 1 |
| Windows below 20% headroom | 28 of 31 | 30 of 31 |
| Regions lasting at least 1 ms | 779 | 569 |
| Total wall time in those regions | 1,808.52 ms | 1,317.54 ms |
| Lower estimate of time with a runnable member | 736.34 ms | 533.84 ms |

The slowest music batch (1,370) took **131.12 ms**. Its 17 recorded regions
occupied 99.39 ms, including at least **59.36 ms** with a team member waiting
for CPU. Pressure contributed 31.35 ms of that estimate and other step work
19.58 ms. In one 13.34 ms pressure region, member 1 ran on logical CPU 6 at
both sample endpoints and recorded an involuntary context switch. Its callback
included at least 11.53 ms runnable and 1.74 ms on CPU. It spent 13.25 ms
inside a barrier call, illustrating how barrier wall time includes preemption.

The slowest microphone batch (1,546) took **123.02 ms**. Its 26 recorded
regions occupied 89.61 ms, including at least **40.47 ms** with a runnable
member. Pressure contributed 20.90 ms. In the longest region (7.72 ms, other
step work), the last worker entered its callback 7.70 ms after dispatch and
the body lasted only 3 µs. The counters give no thread-state evidence for
that entry delay. Across the slow regions of this batch, 31.41 ms elapsed
before measurement of the last-finishing callback bodies began.

These totals describe this instrumented run. Per-member clocks and procfs
reads execute on every wrapped region. Headroom ranged from 6.53–21.56%
for music and 13.82–20.45% for microphone. The full probe is suitable for
diagnosis and its headroom is a poor estimate for the production bridge.
Sequential desktop trials also include uncontrolled system load. A brief
clock-check build and calibration took place during music capture. Both
peak batches above occurred outside that check.

The first microphone attempt ended at the input picker and is excluded. Its
artifacts are retained separately. The completed run selected the named input
after it appeared. PipeWire routes were verified by process identity, both
test apps stopped, and the original audio defaults were verified after cleanup.

## Controlled placement

Three members stayed on logical CPUs 0, 1 and 2. Only the fourth member
moved, between CPU 3 and its SMT sibling CPU 7. Both use the same physical
core. In loaded trials a separate CPU-bound helper ran on CPU 3 throughout
replay. Idle trials used the same placements without the helper. Runs used
the first 240 archived music batches, omitting 90 batches from timing.
Each of the 16 fresh worlds matched all 240 original snapshots and the
per-step forcing and iteration signature across 2,666 steps. Later trials
reversed the order of the four conditions and the two probe types.

| Placement and load | Phase probe median, repeats 1 / 2 | Member probe median, repeats 1 / 2 | Fourth member runnable lower estimate in logged regions, repeats 1 / 2 |
| --- | ---: | ---: | ---: |
| CPU 3, idle | 18.33 / 18.42 ms | 21.54 / 21.85 ms | 0.00 / 0.00 ms |
| CPU 7, idle | 18.79 / 18.70 ms | 21.93 / 21.21 ms | 17.02 / 0.01 ms |
| CPU 3, helper on CPU 3 | 35.04 / 34.15 ms | 40.24 / 40.04 ms | 1,543.09 / 1,622.58 ms |
| CPU 7, helper on CPU 3 | 30.43 / 29.70 ms | 34.12 / 34.39 ms | 1.48 / 84.81 ms |

The last column sums a single worker's observed runnable time over 150
measured batches. The preceding columns are per-batch medians. Moving the
worker to CPU 7 consistently reduced both runnable delay and elapsed time
under the artificial load. Even there the phase probe took about 30 ms per
batch, compared with about 19 ms on the same placement with the helper idle.
Two hardware threads on one physical core still share execution resources.
This comparison does not isolate a particular hardware resource or identify
the process responsible for a desktop stall.

The member probe added about 2.5–3.4 ms to idle median solver time across
the matched short trials. Under same-logical-CPU contention its median was
about 5–6 ms higher than the phase probe. Use the lighter probe when comparing
capacity. The next controlled comparison is two versus four solver threads
under idle and loaded conditions. Check the physical trajectory and iteration
counts before evaluating a smaller team in the app. The 20% headroom target
and the end-to-end response gate remain open.

## Verification and artifacts

Independent replays with the ordinary production library matched the snapshot
header and every particle record at all 2,916 batch endpoints from creation
through the two live peaks (32,399 steps). Those peak batches took 18.17 ms
for music and 15.12 ms for microphone during unpaced replay. The ordinary
library rebuilt to the previous study's SHA-256. Extracting the counter reader
into a shared header for calibration also reproduced the exact measured
diagnostic libraries. The clock calibration recorded 80.01 ms of thread CPU
in the CPU workload and 0.014 ms of CPU with one voluntary context switch
in the 80.09 ms sleep. All 14 accounting tests passed.

The [reference measurements](member_scheduling_reference.json) include
source, input and binary hashes, scheduler estimates and all 16 placement
trials. Full member and phase CSVs, both live screenshots, the paired replay
checks, calibration, controls and PNG/SVG plots are in `.local/members`.

## Measurement

The optional `wade_member_probe` target links the same solver archive as the
phase probe. Each member samples its own thread CPU clock, the runnable-delay
field of `/proc/thread-self/schedstat`, voluntary and involuntary context
switches, and its current logical CPU. Two monotonic timestamps bracket each
set of counter reads. The file descriptor belongs to that OS thread and closes
at thread exit. Each member also times its explicit barrier and synchronizing
loop-end calls. On-CPU time includes spinning and runtime work.

The initiating thread times dispatch to return and keeps all four records
when the complete region lasts at least 1 ms. The CSV identifies the physical
step, region ordinal, phase, team member and Linux TID. Sub-millisecond regions
contribute to the enclosing solver times. Samples inside a callback cannot
classify the delay before that callback starts or after it returns. A worker
can also reach a barrier late while others spend CPU time spinning there.

The analysis checks ordered, disjoint region clocks against each physical
step, phase duration, number of regions, and accepted worker batches.
For each callback, time from the end of the first read to the start of the
last read is its measured body. For CPU and runnable delay, subtract both
read-bracket widths and a 10 µs allowance from the respective counter delta
to form a conservative lower estimate, with a floor of zero. For remaining
off-CPU time, subtract both deltas and their allowances from the body time.
An inconsistent counter sum leaves the body unclassified. The off-CPU
remainder can include blocking and accounting error. Context switches and
a known voluntary sleep provide independent checks on that interpretation.
The loaded placement runs also verify a positive runnable-delay signal on
this kernel. A zero run-queue reading alone cannot establish blocking.

Two summaries use these estimates. The largest runnable estimate among four
overlapping callbacks gives a lower estimate of wall time during which at
least one member waited for CPU. It does not show how much faster the whole
solver would run if that wait vanished. The second summary follows the
member whose body finished last in each region. Its entry interval, body
components, uncertainty and return interval add up to region wall time.
Barrier time overlaps these components. Phase totals for pressure,
divergence, viscosity CG and remaining work use the previous study's
definitions.

## Reproduction

Build the two diagnostic targets and run the clock calibration and accounting
checks from the repository root.

```sh
python3 tools/fluid_probe/build.py --precision float --bridge
cmake --build .local/fluid_probe/flutter --target wade_phase_probe wade_member_probe -j3
c++ -O2 -std=c++17 tools/fluid_probe/test_member_clocks.cpp -o /tmp/wade-member-clocks
/tmp/wade-member-clocks
python3 -m unittest discover -s tools/audio_probe -p 'test_*accounting.py'
```

For the desktop trial, follow the [phase study's bundle and route setup](SOLVER_PHASE_RESULTS.md#reproduction),
copying `libwade_member_probe.so` to `lib/libwade_fluid.so` in the diagnostic
bundle. Keep the 30 Hz default, 80 ms lookbehind, four threads and normal host
affinity. Record a 330 s trial with the generated file, then a separate trial
with the same fixture routed to the named loopback input. The term microphone
in this report refers to that loopback capture. The production library and
the diagnostic copies use the same numerical settings.

```sh
python3 tools/audio_probe/assess_members.py .local/members/music .local/members/music.json
python3 tools/audio_probe/assess_members.py .local/members/microphone .local/members/microphone.json
python3 tools/audio_probe/probe_member_placement.py .local/phases/music/world-2.json .local/members/placement
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_members.py \
  .local/members/{music,microphone}.json .local/members/placement/comparison.json .local/members/comparison
```

The placement runner needs four accessible physical cores and an accessible
SMT sibling on the fourth core. It selects a fresh output directory and starts
each replay in a separate process. The optional helper is pinned only in its
child process. The app and desktop affinity are independent of this experiment.
