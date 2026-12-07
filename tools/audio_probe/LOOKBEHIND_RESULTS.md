# Native audio lookbehind at 30 Hz

**Carry 60 ms playback forward as a candidate and retain 80 ms for capture.** Across all eight Linux profiles, the lowest lookbehind that would have fully covered every observed post-warmup read was **54.859 ms for playback** and **77.845 ms for named loopback**. Both independent 60 ms playback starts covered every requested substep after warmup. The app used a shared 80 ms setting during this study. The 60 ms playback trials cover two short independent starts, and the capture trials used the isolated loopback device.

The subsequent sustained comparison selected 60 ms for in-app music and verified the 80 ms capture setting. [Playback through seek and restart](PLAYBACK_LOOKBEHIND_RESULTS.md)

## Live results

The table gives each fixed measurement window. A partially covered substep integrates the available part of the interval. An empty substep receives zero drive. Ages describe the native callback last represented at a fresh Scene update.

| Source | Lookbehind (ms) | Window (s) | Required for every read (ms) | Partial / empty steps | Callback age p95 (ms) |
|---|---:|---:|---:|---:|---:|
| Playback | 80 | 30 | 44.352 | 0 / 0 | 98.552 |
| Playback | 45 | 30 | 54.859 | 53 / 48 | 72.710 |
| Playback | 50 | 300 | 47.225 | 0 / 0 | 77.791 |
| Playback, run 1 | 60 | 30 | 44.082 | 0 / 0 | 88.132 |
| Playback, run 2 | 60 | 30 | 44.569 | 0 / 0 | 88.896 |
| Loopback | 75 | 30 | 76.013 | 9 / 0 | 102.848 |
| Loopback | 79 | 30 | 77.845 | 0 / 0 | 82.538 |
| Loopback | 80 | 300 | 77.010 | 0 / 0 | 108.175 |

Warmup accounted for 14–25 incomplete steps per launch before steady measurements began. Coverage was also checked through shutdown. At 45 ms playback the post-warmup totals rose to 119 partial and 132 empty steps. At 75 ms loopback the total rose to ten partial steps. The other six runs had full coverage throughout their recorded post-warmup reads. [Reference measurements](lookbehind_reference.json)

In the 45 ms playback trial the first batch requiring 54.859 ms was frame 931. The newest complete bin ended 22.859 ms before the scheduled wake, and the worker requested another 32 ms beyond that wake before applying lookbehind. The worker began reading 0.299 ms early. Native status reports in this run reached 11.123 ms of callback clock error and showed 512 more frames than the nominal 512 per callback would predict. These periodic counters cannot identify the packet size of a particular worker read.

The 50 ms setting would have left 16 batches incomplete on the separate 45 ms schedule. A clean sustained run at 50 ms therefore gives an incomplete picture of playback timing.

With ordinary 512-frame playback packets, the ideal worst alignment required **46.665 ms**. When one packet waited for the next delivery, that grew to **57.332 ms**. At the last microsecond before each paired delivery, 50 ms missed input in all 81 phase pairs and 60 ms covered all 81. Capture uses 2,048-frame packets. Its corresponding boundaries were **78.665 ms** and **121.332 ms**. The paired capture case is a controlled sensitivity check. The live capture counters are consistent with ordinary 2,048-frame delivery.

The two five-minute windows covered 99,889 playback steps at 50 ms and 99,956 loopback steps at 80 ms. All 60 ten-second windows cleared 20% worker headroom, with minima of 29.07% playback and 27.48% loopback. Playback rebased twice and skipped 334.501 ms of input. Loopback rebased once and skipped 134.669 ms. Its p95 callback age at fresh Scene updates was 108.175 ms and its estimated input midpoint age was 115.922 ms. The playback values were 77.791 ms and 83.102 ms. Across these windows the oldest fresh callbacks were 258.919 ms and 191.410 ms respectively.

## Measurement

The worker wakes once per 30 Hz batch and asks the tap for the next 11 or 12 physical steps. Each step integrates 3 ms of input. The lookbehind shifts this entire request earlier. A setting that covers the first step can still leave the final steps partially or entirely without input.

The profiling tap records the requested interval, current epoch, oldest complete bin, end of the newest complete bin, actual missing count and final covered callback for each native read. It takes the bounds under the same mutex used to integrate the forces and writes the trace after releasing the mutex. The ordinary build excludes the trace. Within an epoch the ring stores a contiguous interval of complete 3 ms bins.

Let `S` be the batch input start at zero lookbehind, `n` the step count, and `[A, B)` the available input interval. Every substep is fully covered exactly when

```text
S + 3000n − B ≤ lookbehind ≤ S − A     (microseconds)
```

Equality at either end gives complete coverage. The lower limit protects against requesting future input. The upper limit protects against requesting evicted history. Intersecting those ranges across worker reads gives the settings that would have covered that recorded schedule. A different setting changes the forcing presented to the solver and can change its future schedule. Each live trial therefore also checks the actual native missing counts and the app’s cumulative counters.

The ideal reference uses equally spaced PCM receipts at 48 kHz, published immediately, with every worker wake on time. For each of the nine worker phases and nine callback-to-bin alignments it checks the last integer microsecond before the next packet. Each other instant within that packet period has at least as much coverage margin. The native sampler checks full coverage at the calculated boundary, a partial step one microsecond beyond it, and identical forces on the covered interval after the next packet is delivered. A second native control holds the next nominal packet and delivers it together with the following packet. All preceding packets arrive normally, preserving the original epoch and source clock. This isolates the cost of one delayed delivery. The live trials include callback timing variation and worker wake jitter.

The first two seconds of the native worker generation are accounted for separately. Short trials use the following 30 wall-clock seconds and sustained trials use 300. The reference also records coverage for every native read from the end of warmup to process exit, including the final reads that can remain buffered in the worker CSV. The assessment checks every worker request and rebase against the ordinary cadence and joins every steady Scene tick to its worker snapshot. The callback age distribution uses the first tick displaying each new snapshot with a fully covered final substep. The reference reports how many fresh snapshots lacked that timestamp. The input midpoint age uses the estimated source time at the middle of the final substep on those same snapshots. Each ten-second worker headroom value is one minus the total work time of batches starting in that interval divided by their simulated time. Neither input age includes hardware delivery, shaker response or display scanout.

## Decision and next measurement

Run a sustained 60 ms playback comparison against 80 ms with per-read and per-tick tracing disabled. Use independent source starts, include restart and seek, and account for startup, skipped time, missing steps, callback age and headroom separately. Keep the 30 Hz cadence, 120 ms rebase and capture setting fixed. A later capture experiment can change the 2,048-frame packet size independently. The current loopback measurements leave little margin to shorten its lookbehind.

Both ordinary and diagnostic native builds gave identical phase-sweep results. Full intervals retained all 3,600 compared force values after subsequent delivery. The ordinary build also matched the existing 12,000-bin DSP fixture at four packet sizes to within 4.45 × 10⁻¹⁶ m/s². Host load, device startup phase and callback grouping can differ between launches.

## Reproduction

Build the scheduling profile with per-tick Scene and window logging. Copy the bundle to a fresh trial directory and replace its audio library with the diagnostic build.

```sh
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart \
  --dart-define=WADE_MEASURE=true --dart-define=WADE_TRACE_SCENE=true
mkdir -p .local/lookbehind
cp -a build/linux/x64/profile/bundle .local/lookbehind/bundle
c++ -std=c++17 -O3 -Wall -Wextra -Werror -fPIC -shared -DWADE_AUDIO_TRACE_HISTORY \
  native/audio/audio.cpp -ldl -pthread -o .local/lookbehind/bundle/lib/libwade_audio.so
python3 tools/audio_probe/check_lookbehind.py build/linux/x64/profile/bundle/lib/libwade_audio.so \
  .local/lookbehind/native-check.json
```

Use the isolated output sink and named capture device in the [audio probe setup](README.md#isolated-pcm-continuity-check). Set `WADE_WORKER_TRACE` to a new CSV for each launch and save combined stdout/stderr. Pass `--steps=0 --execution=0 --lookbehind-us=<microseconds>` and either `--trial-music=/absolute/path/to/fixture.wav` or `--trial-loopback`. Feed the same fixture to the silent sink for loopback. Enable Flutter GPU. Leave stall injection, covered catch-up and OpenMP overrides off. The recorded series used the previous clustered-stall AOT and ordinary solver, with matching source digests, and compiled only the diagnostic audio library.

Two initial 80 ms calibration runs used an earlier trace format and are preserved under `.local/lookbehind/pilot`. The eight reported runs used one diagnostic binary. The local archive contains runners, manifests, PID-verified routes, measured sources, raw logs, process samples, start and sustained screenshots. Reassess the captured directories and generate the comparison figure with

```sh
python3 tools/audio_probe/assess_lookbehind.py .local/lookbehind .local/lookbehind/assessment.json
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_lookbehind.py \
  .local/lookbehind/assessment.json .local/lookbehind/coverage-and-age
```
