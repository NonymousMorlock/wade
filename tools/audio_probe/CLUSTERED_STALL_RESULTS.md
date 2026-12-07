# Closely spaced stalls in the live worker

**Keep the 120 ms rebase as the default.** The 250 ms candidate preserved every requested audio interval in two of four runs with a pair of 138 ms holds. In those two recoveries the Scene represented callbacks older than 150 ms for 722 and 833 ms. With a 138 ms hold followed by 213 ms, the candidate rebased on the second wake in all four runs. It saved 23–36 ms of input relative to the corresponding control runs, while increasing the time the Scene represented older audio in each comparison.

## Input continuity and Scene age

Each cell lists run 1 / run 2. Exposure is the total time that the callback represented by the Scene was over 150 ms old, in a fixed 1,500 ms window starting at the first hold. The 150 ms threshold distinguishes the older part of the observed distribution. The reference also records exposure at 100 and 250 ms and the preceding 1,500 ms of each run.

| Source and holds | 120 ms control, audio skipped (ms) | 250 ms candidate, audio skipped (ms) | Control exposure (ms) | Candidate exposure (ms) |
|---|---:|---:|---:|---:|
| Playback, 138 + 138 | 277 / 275 | 294 / 0 | 244 / 216 | 404 / 833 |
| Loopback, 138 + 138 | 276 / 275 | 0 / 250 | 149 / 170 | 722 / 312 |
| Playback, 138 + 213 | 351 / 351 | 315 / 322 | 293 / 296 | 399 / 387 |
| Loopback, 138 + 213 | 350 / 351 | 328 / 320 | 291 / 274 | 372 / 366 |

The shorter pair delayed physical batches 101 and 105. In the two recoveries that kept the original clock, the second wake was 228.361 ms late in playback and 238.539 ms late in loopback. The worker next met its deadline 634 and 558 ms after that wake. The Scene first used that recovered batch or a later one 1,028 and 945 ms after the first hold began. Every physical batch requested in all 16 analysis windows had complete audio coverage. Skipped input in the table comes from moving the worker's clock during a rebase.

The other two candidate runs crossed the cap. Playback run 1 already owed 61.481 ms when it armed the first timer. At the second timer it owed 155.038 ms, and a measured wait of 138.562 ms brought wake lateness to 293.600 ms. This run skipped more input than its control. In loopback run 2 the second wake reached 250.164 ms, just 0.164 ms over the cap.

The longer pair delayed batches 251 and 254. By the time the worker armed the second timer in the candidate runs it owed 102–114 ms. The second wakes landed 315–328 ms late. Both policies returned to their shifted deadlines within 25 ms after the second wake. The peak age of the callback represented by the Scene during these windows was **430–442 ms** with the candidate and **317–348 ms** with the control.

## What reached the Scene

Each Scene tick recorded its monotonic time and the worker batch, snapshot completion time, audio epoch and last covered callback of the snapshot it used. The assessment joined every tick in each analysis window to the worker trace. Between ticks the Scene holds its last particle state. For a held snapshot whose last callback arrived at time `c`, exposure above age `L` starts at `c + L` and ends when the Scene applies a fresher snapshot or the measurement window closes. Repeated ticks can therefore contribute exposure without receiving another snapshot.

Across all eight control windows, zero newly applied snapshots arrived with callback age over 150 ms. The existing snapshot still aged during each hold. In the two candidate runs that fully recovered the shorter pair, **15 playback and 13 loopback updates** arrived already over 150 ms old. This accounts for the longer exposure after the worker resumed. These times describe the application Scene. Hardware playback/capture latency, shaker filter response and screen scanout require separate measurements.

Eight Linux profile runs used the same AOT build, ordinary four-thread solver, 30 Hz cadence, 80 ms lookbehind and 48 kHz fixture. The extra waits were added to each timer's ordinary remaining wait, once per physical batch. A retry after rebasing did not repeat the hold. Playback used reset/covered/covered/reset order, and named loopback used the reverse. All routes were verified by process ID and restored. Two preliminary launches stalled at the file picker while still running synthetic input. Their captures are archived separately. The measured runs selected the file or named device at startup through the app's audio-source code.

Both worker and Scene tracing were enabled. These are short, sequential comparisons under variable host load. The requested holds and physical batch numbers match across policies. The additional CPU delays, callback phases and wall-clock moment of the second hold can differ. The accompanying reference includes each actual wait, inherited lateness, rebase decision, deadline recovery, and both fresh and held snapshot ages. [Reference measurements](clustered_stall_reference.json)

## Reproduction

Build the scheduling profile and enable the per-tick Scene log. Use the isolated output sink and loopback source from the [audio probe setup](README.md#isolated-pcm-continuity-check).

```sh
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart \
  --dart-define=WADE_MEASURE=true --dart-define=WADE_TRACE_SCENE=true
```

For each run, set `WADE_WORKER_TRACE` to a fresh CSV path, save the app output, enable Flutter GPU and pass `--steps=0 --execution=0 --lookbehind-us=80000 --cluster-trial`. Add `--covered-catch-up` for the candidate. Select the fixture with `--trial-music=/absolute/path/to/fixture.wav`, or use `--trial-loopback` and play the same file into the silent sink. The latter requires a device named `Wade PCM capture`. The current app defaults and the isolated-stall probe are available without the cluster flag.

The captured bundle, runner scripts, source copies, logs, route records, comparison plot and per-run screenshots are under `.local/clustered-stalls`. The following commands reassess the recorded runs from the repository root.

```sh
python3 tools/audio_probe/assess_clustered_stalls.py .local/clustered-stalls .local/clustered-stalls/assessment.json
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_clustered_stalls.py \
  .local/clustered-stalls .local/clustered-stalls/assessment.json .local/clustered-stalls/scene-age
```

The original isolated-stall, epoch-change and partial-expiry fixtures also passed after the timer change. Their independent replay matched 10,887 applied forces and 980 particle snapshots.

The next timing experiment is to hold the 30 Hz worker and 120 ms rebase fixed and measure how much of the 80 ms lookbehind each source needs to supply every 3 ms substep. This isolates a recurring input-age cost even on runs with no late wakes.
