# Playback lookbehind through seek and restart

**The app now uses 60 ms lookbehind for in-app music and 80 ms for microphone capture.** Both five-minute playback trials covered every requested 3 ms step after restart. At 60 ms the median ten-second callback-age p95 was 75.536 ms. At 80 ms it was 113.021 ms. The two shorter launches also favored 60 ms. The worker met the 20% headroom target in every steady window.

| Measurement after restarting the track | 80 ms | 60 ms |
|---|---:|---:|
| Uninterrupted steady playback | 310.600 s | 310.613 s |
| Physics steps | 103,545 | 103,545 |
| Missing steps / late-wake rebases | 0 / 0 | 0 / 0 |
| Minimum ten-second worker headroom | 26.17% | 28.47% |
| Callback age, range of ten-second p95 values | 107.848–121.038 ms | 67.701–88.600 ms |
| Oldest callback at a fresh Scene update | 211.494 ms | 193.085 ms |

Across all four launches, the 84 steady windows covered 280,537 physics steps with zero missing steps and zero skipped input time. At each startup or playhead change the native history begins empty. The table gives the incomplete substeps in the ten-second window containing each event. No unexpected native epoch transitions, native resyncs or invalid packets were observed. [Per-window reference measurements](playback_lookbehind_reference.json)

| Setting and launch | Startup | Seek +10 s | Restart track |
|---|---:|---:|---:|
| 80 ms, long | 26 | 26 | 27 |
| 60 ms, short | 18 | 20 | 19 |
| 60 ms, long | 22 | 20 | 20 |
| 80 ms, short | 27 | 30 | 27 |

The previous native phase sweep required 57.332 ms when one playback packet waited for the following packet. That left a small margin at 60 ms and ruled out 50 ms for that case. The live comparison adds sustained coverage and lower callback age across independent starts. The 37.485 ms difference between sustained median window p95 values includes the scheduling and presentation phases of those runs. Hardware-to-visible latency remains open. [Native phase sweep](LOOKBEHIND_RESULTS.md)

The next capture experiment is to reduce the recorder’s 2,048-frame packet size in an isolated build and measure frame continuity, processing cost, lookbehind and callback age on the named loopback. Keep the 30 Hz worker and 120 ms rebase fixed.

## What the comparison measures

Four independent Linux app launches played the same 48 kHz fixture into the isolated output sink. In launch order they used 80 ms (long), 60 ms (short), 60 ms (long) and 80 ms (short). The 30 Hz worker, 3 ms physics step, four-thread solver and 120 ms late-wake rebase were fixed. All runs used the same AOT build with an explicit worker timing override. Native per-read, worker per-batch and Scene per-tick tracing were disabled. The subsequent app change selects the measured setting when configuring a music source and preserves it when viscosity changes.

Each launch selected the file at startup. Immediately after the third ten-second report the runner clicked **Seek +10 s**. After the sixth it clicked **Restart track**. It checked the app window PID, actual audio route and native input epoch, saved both bracketing audio reports, and checked the change in player position after subtracting elapsed wall time. This distinguishes the two buttons even though both start a fresh native input history.

The first ten-second report includes startup. The report containing each button press includes the control and initial recovery. All other complete intervals are steady playback. The sustained population begins at the first report after restart and extends through the final metric endpoint. Each short run provides another independent launch and two control transitions. Missing counts cover all physics batches through each endpoint, including batches the Scene did not display. The first reporting window can only localize a miss to those ten seconds. The short interval between the last endpoint and shutdown is outside the counter totals.

The worker now accumulates the actual microseconds it moves the input clock on each late-wake rebase. This sum survives pause and seek and clears when the physics world resets. A seek or pause leaves this counter unchanged. The control records separately measure the deliberate playhead jump. For fully covered reporting endpoints in one uninterrupted epoch, differences in source frame and physical step independently bound the accumulated shift to within a 3 ms bin on either side. Measurements spanning different epochs use the worker counter directly.

Age is the time between native callback receipt and the first Scene tick displaying a fresh snapshot with a covered final substep. Each window reports its p95 and maximum. The median of window p95 values weights each reporting interval equally. It does not reconstruct the pooled distribution or include hardware output, shaker response or display scanout. Worker headroom uses all physical work between the first and last observed counter in each window. Host contention and callback phase can differ between these sequential runs.

## Worker checks

The explicit profiling override still takes precedence over the source setting. Three controlled workers used 80 or 620 ms overrides with a 60 ms source setting. At every captured snapshot the cumulative skipped-time counter agreed exactly with the sum of the traced rebase shifts. The independent replay matched all 10,898 forces and 981 particle snapshots. The forced-stall check also verified that a world reset cleared skipped time and that the ordinary worker could switch between 80 and 60 ms.

With the final app selecting its own timing, a fresh music launch, active hot reload and hot restart all reported 60 ms. A separate launch verified 80 ms with the named loopback device. Both used the ordinary worker and restored the original audio routes.

## Reproduction

Build the ordinary scheduling profile with ten-second metrics. Archive the resulting bundle and run all four launches against it. Use the same fixture, isolated sink and named route verification as in the [native lookbehind study](LOOKBEHIND_RESULTS.md).

```sh
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart \
  --dart-define=WADE_MEASURE=true
```

Unset `WADE_WORKER_TRACE` and `WADE_PHASE_DIR` in the launch environment. Enable Flutter GPU, leave OpenMP overrides unset, and pass `--steps=0 --execution=0 --lookbehind-us=<60000 or 80000> --trial-music=/absolute/path/to/fixture.wav`. Save app stdout/stderr. After the controls, collect 32 further reports in each long run and four in each short run. Wait for a subsequent audio status report before capturing the final screenshot and closing the app.

The local archive under `.local/playback-lookbehind` includes the runner, ordinary bundle, measured sources, manifests, raw logs, process samples, verified sink routes, control records, screenshots and figure. Reassess the recorded runs from the repository root with

```sh
python3 tools/audio_probe/assess_playback_lookbehind.py \
  .local/playback-lookbehind .local/playback-lookbehind/assessment.json
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python \
  tools/audio_probe/plot_playback_lookbehind.py \
  .local/playback-lookbehind/assessment.json .local/playback-lookbehind/playback
```
