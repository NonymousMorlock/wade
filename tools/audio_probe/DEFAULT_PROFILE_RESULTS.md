# Sustained Flutter timing with the ordinary solver

The four-thread worker cleared 20% headroom in all 62 steady windows. File playback kept a continuous drive clock. Loopback capture skipped **348–354 ms of recorded input time** across two worker rebases, even though every interval the solver requested during steady operation had full input coverage.

| Steady measurement | File playback | Loopback capture |
| --- | ---: | ---: |
| Wall time / simulated time | 310.455 / 310.467 s | 310.642 / 310.302 s |
| Worker batches / physical steps | 9,314 / 103,489 | 9,309 / 103,434 |
| Scene ticks per second | 29.975 | 29.996 |
| Worker headroom, range of 31 windows | 29.43–35.69% | 27.14–32.04% |
| Worker clock rebases / newly uncovered steps | 0 / 0 | 2 / 0 |
| Peak / final endpoint deadline debt | 77.961 / 0 ms | 210.808 / 0 ms |
| Native packet receipt to Scene tick, range of window p95 | 86.39–105.70 ms | 92.28–108.11 ms |

Both peaks occurred during steady measurement and exceeded the 33.33 ms frame budget. Both workers had recovered by the last accepted snapshot. In capture windows 9 and 19 the worker clock advanced an extra 135–141 and 210–216 ms respectively. The 348–354 ms bound uses the first and last steady source frames. The native audio epoch stayed continuous for each run, with zero native resyncs, invalid packets or clipped samples. The cumulative uncovered-step counts seen in the screenshots (28 playback, 17 capture) were already present before the first steady interval. The temporary audio routes were removed and the original defaults verified after each run.

Keep the four-thread solver. The next experiment is to replay the recorded stalls against the 768 ms input history and test whether the worker can catch up while the requested audio is still available. Measure skipped input, peak debt, recovery time and particle/forcing parity before changing the 120 ms rebase policy. The end-to-end response target still needs a hardware and visible-motion measurement.

## Measurement

The Linux profile build uses the app and native audio path from commit `d610f56`, with the measurement HUD enabled. The ordinary solver binary matches the [two- and four-thread comparison](TEAM_SIZE_RESULTS.md). It requests four OpenMP threads. The app ran with the host's default CPU placement and wait policy, direct isolate execution, 30 Hz batches, 3 ms physical steps, 935 particles and 80 ms audio lookbehind. Worker CSV tracing and native phase instrumentation were disabled. This measures the operating configuration without the cost of recording each parallel region or batch.

Each fresh app instance used the same generated 336-second, 48 kHz stereo WAV. The playback run opened it in the app and sent output to a temporary PipeWire sink. The capture run selected the named loopback input and received the fixture from a separate player on that sink. Route records identify the app's process and the connected nodes. The runner saved the app window at 1280 × 720 and sampled process CPU and RSS once a second.

An initial playback attempt timed out at the file picker while the synthetic source was still active. Its manifest, screenshot and route cleanup record are preserved separately. The completed runs used the app-owned picker and confirmed the selected source before timing. Sequential desktop runs include uncontrolled host load. Capture used the loopback fixture throughout.

The assessment uses whole ten-second display windows inside one continuous source session and native audio epoch, after the previous report has reached eight seconds of experiment time. Headroom comes from cumulative worker work divided by physical time advanced between each window's first and last observed snapshots. Rebase and uncovered-step counts use differences between successive report endpoints. A rebase moves the wall-clock origin forward and preserves the simulation's next physical step. An uncovered step means the native history could not provide the full requested 3 ms of input. These counters answer different questions.

## Checking skipped input time

The worker advances exactly `floor(100 × batch / 9)` physical steps through a batch endpoint. Within one native audio epoch, a fully covered endpoint also reports the end frame of its last overlapping 144-frame PCM bin. At 48 kHz each bin spans 3 ms. Subtract the physical step count from the number of source bins traversed and multiply by 3 ms to estimate how much the worker advanced its wall-clock origin. Each source endpoint is rounded up to a bin edge. Their difference has less than 3 ms of error over the whole interval, even across several rebases. The worker's explicit rebase count supplies an independent lower bound of 120 ms per event. With zero rebases, both endpoints must advance by exactly the same number of bins and physical steps.

The assessment withholds that estimate if an endpoint is uncovered or belongs to another epoch. Deadline debt measures how late a batch finishes. The HUD retains its maximum since reset and separately reports the largest value among snapshots displayed in each window.

To check whether debt was still outstanding at the final snapshot, recover the native input clock origin from callback receipt time, the counted frames and the logged clock error. All reports for that epoch must give the same origin. The final PCM bin then bounds the requested input endpoint within 3 ms. Adding back the 80 ms lookbehind and accounting for the difference between the scheduled 30 Hz deadline and the integer number of 3 ms steps gives a deadline range. Comparing the snapshot completion time with this range can establish zero residual debt even when the previous peak was large. The assessment checks the shift and debt estimates against archived runs with directly timestamped worker deadlines and rebases.

Those checks passed for all 62 historical windows and their 64 report endpoints. Across the 13 playback rebases the directly measured shift was 2,177.297 ms, inside the estimated 2,175–2,181 ms. Across the 16 capture rebases it was 5,643.025 ms, inside 5,640–5,646 ms.

## Reproduction and artifacts

Build the current scheduling-profile entry point with the ordinary bridge, leave the OpenMP environment and trace paths unset, and use the [isolated audio setup](README.md#isolated-pcm-continuity-check). The two runs use the same bundle, with `--steps=0 --execution=0 --lookbehind-us=80000`. Select file playback in one process and the named loopback input in the next. Record 330 seconds after verified input startup per source.

```sh
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart --dart-define=WADE_MEASURE=true
python3 tools/audio_probe/assess_default_profile.py .local/sustained-default .local/sustained-default/assessment.json \
  --trace-controls .local/stalls/music .local/stalls/microphone
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_default_profile.py \
  .local/sustained-default/assessment.json .local/sustained-default/steady-windows
python3 -m unittest discover -s tools/audio_probe -p 'test_*accounting.py'
```

The [reference data](default_profile_reference.json) contains the per-window results, binary and source fingerprints, and clock-estimator controls. The app bundle, capture scripts, raw logs, source archives, route and cleanup records, time-series plots and app screenshots are in `.local/sustained-default`.
