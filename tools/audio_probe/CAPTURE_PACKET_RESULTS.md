# Linux capture packet size

A 1,024-frame recorder packet delivered continuous mono PCM at twice the callback rate. It fully covered all 99,945 physical steps executed in the five-minute candidate window. At the existing 80 ms lookbehind the p95 age of the latest represented receipt at a fresh Scene update rose from 104.1 to 133.0 ms. Capture still ships with the stock 2,048-frame recorder and 80 ms lookbehind.

## Five-minute comparison

| Named loopback, 48 kHz mono | 2,048 frames | 1,024 frames |
| --- | ---: | ---: |
| Native callbacks | 7,032 | 14,063 |
| Callback interval, p95 / max (ms) | 42.858 / 61.276 | 21.489 / 30.100 |
| Wade tap wall time, p95 / max (µs) | 77 / 649 | 42 / 814 |
| Total tap time per wall second (ms) | 1.409 | 1.514 |
| Whole-process CPU, 100% per core | 325.95% | 338.47% |
| Executed 3 ms steps | 98,700 | 99,945 |
| Partially covered / empty steps | 1 / 3 | 0 / 0 |
| Missing steps in the separate two-second warmup | 14 | 22 |
| Minimum lookbehind covering every recorded steady read (ms) | 91.947 | 34.036 |
| Receipt to fresh Scene update, p95 / max (ms) | 104.084 / 383.220 | 132.994 / 265.112 |
| Estimated last substep midpoint to Scene, p95 (ms) | 115.362 | 116.137 |
| Worker clock rebases / skipped input (s) | 22 / 3.930397 | 1 / 0.151923 |
| Minimum ten-second worker headroom | −31.96% | 24.29% |
| Ten-second windows below 20% headroom | 2 of 30 | 0 of 30 |

The 12-second coded check aligned all 576,000 source frames on each mixer channel and the mono loopback in each build. Both mono recordings had the same maximum gain-adjusted sample error of 2.95 × 10⁻⁸. Every delivered mono packet had the expected length in both the coded recordings and the native traces. Callback processing stayed below one packet period throughout the measured windows. Host load varied between these sequential launches, so the differences in worker rebases, headroom and aggregate CPU cannot be attributed to packet size alone.

The control's four incomplete steps came from one worker read. It began 59.225 ms after the preceding packet and 2.051 ms before the next, inside a 61.276 ms receipt gap. The worker's late-wake policy also skipped input on separate occasions. Those skipped intervals are counted independently of coverage for the steps executed.

## Why the first receipt matters

Wade estimates the first sample time as the first packet's receipt time minus one packet duration. It then advances that clock by counting samples. In the two candidate launches, the second packet followed the first by 49 and 50 µs. A 1,024-frame period at 48 kHz is 21.333 ms. Across the respective steady windows, packets arrived a median 23.322 and 21.341 ms earlier than their estimated end times. The control's first two receipts were separated by 42.620 and 42.673 ms, close to its 42.667 ms period.

In the independent 30-second repeats, both settings covered every executed step. The minimum lookbehind covering all post-warmup reads was 34.290 ms for the candidate and 75.590 ms for the control. Their fresh receipt ages were 117.843 and 92.464 ms at p95. The control had no worker rebase and the candidate had one, skipping 161.674 ms.

This explains why the candidate can appear to need only about 34 ms of lookbehind while presenting older receipts at the same worker setting. Bins receive later estimated source times when the first two packets arrive together. Workers can therefore find complete bins further ahead on the estimated clock. The loopback supplies no independent ADC timestamps to establish the physical capture time of those bins.

With regular ideal arrivals, the native sampler's all-phase minimum lookbehind falls from **78.665 to 57.332 ms**. When one packet is held and delivered together with the next, those bounds are **121.332 and 78.665 ms**. That gives a reason to pursue one-period delivery while retaining margin for grouped callbacks.

The next experiment is to test how Wade establishes the capture clock across startup and resume. Feed it known sample times with regular receipts, an initial two-packet burst, and a delayed packet after startup. Compare estimated bin times, fully covered drive values and clock resets before testing shorter lookbehind on the live source. Hardware-to-visible latency remains open.

Per-launch counts, trace hashes, ideal phase sweeps and measured timing distributions are available in the [reference data](capture_packet_reference.json).

## What the experiment changes

The pinned Linux recorder requests a 1,024-frame miniaudio device period. Its PCM stream accumulates two periods, copies 2,048 frames into a plugin-owned allocation and calls Wade. The candidate sets `STREAM_BUFFER_SIZE` to one period. That also halves the vector's initial reserve. Both reserves fit their respective mono float packet. The device period, waveform/FFT buffers, sample format, DSP, 144-frame drive bins and matching `delete[]` release are the same in both variants. The control build reproduced the shipped recorder library byte for byte.

All four live launches use the same Flutter profile AOT, four-thread native solver, 30 Hz worker, 3 ms physics step, 120 ms late-wake rebase and 80 ms lookbehind. The 336-second stereo stimulus plays to the silent sink. PipeWire routes its named monitor source to the app. Each run records the mapped libraries, process IDs and audio routes. A separate 12-second coded stereo fixture checks sample continuity through the app mixer and the mono capture route.

The diagnostic audio build records each packet's receipt time, byte count and elapsed wall time through DSP and packet release. The measurement excludes upstream recorder work and the diagnostic write that follows release. Both arms include diagnostic I/O. Packet counts and cumulative frames are checked against the native counters. Process CPU includes all app threads.

The steady window starts two seconds into the capture worker's generation. The first pair runs for 300 measured seconds per setting. The second pair repeats in reverse order for 30 measured seconds per setting from fresh source starts. A substep has full coverage when all 3 ms lie within the contiguous native history available at the read. The observed minimum lookbehind shifts the recorded requests against those exact bounds. It describes the recorded worker and device phases. The age measurement uses the first Scene tick showing a new snapshot and the receipt timestamp of the last packet represented by its final covered step. The estimated source midpoint is reported separately. Both measurements end before display scanout.

## Reproduction

Build the scheduling profile and copy its bundle to a fresh experiment directory. Prepare isolated copies of both recorder variants and the diagnostic audio library.

```sh
out=.local/capture-packets
mkdir -p "$out/pcm"
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart \
  --dart-define=WADE_MEASURE=true --dart-define=WADE_TRACE_SCENE=true
cp -a build/linux/x64/profile/bundle "$out/profile"
flutter build linux --profile --no-pub -t tools/audio_probe/capture_app.dart \
  --dart-define=WADE_AUDIO_PROBE="$PWD/$out/pcm"
cp -a build/linux/x64/profile/bundle "$out/continuity"
python3 tools/audio_probe/build_capture_recorder.py "$out/control" 2048
python3 tools/audio_probe/build_capture_recorder.py "$out/candidate" 1024
c++ -std=c++17 -O3 -Wall -Wextra -Werror -fPIC -shared \
  -DWADE_AUDIO_TRACE_HISTORY -DWADE_AUDIO_TRACE_CAPTURE \
  native/audio/audio.cpp -ldl -pthread -o "$out/libwade_audio.so"
for variant in control candidate; do
  for probe in continuity profile; do
    cp -a "$out/$probe" "$out/$variant/$probe"
    cp "$out/$variant/libflutter_recorder_plugin.so" "$out/$variant/$probe/lib/"
  done
  cp "$out/libwade_audio.so" "$out/$variant/profile/lib/"
done
```

Use the named loopback and generated fixtures from the [audio probe setup](README.md#isolated-pcm-continuity-check). For each continuity launch, place the 12-second coded fixture in the configured PCM directory, run the variant's continuity bundle, then archive the files and run `assess_capture.py`. For each profile launch, enable Flutter GPU, set `WADE_WORKER_TRACE` to a fresh CSV, play the sustained fixture to `wade_probe` with `paplay` and launch the variant's profile bundle with `--trial-loopback --steps=0 --execution=0 --lookbehind-us=80000`. Save combined stdout/stderr and the process monitor output. The original acquisition scripts, named route checks, start and sustained screenshots, PCM recordings, and binaries are archived under `.local/capture-packets`.

Reassess and plot the archived captures with

```sh
python3 tools/audio_probe/assess_capture_packets.py "$out" "$out/assessment.json"
python3 tools/audio_probe/plot_capture_packets.py "$out/assessment.json" "$out/capture-packets"
```
