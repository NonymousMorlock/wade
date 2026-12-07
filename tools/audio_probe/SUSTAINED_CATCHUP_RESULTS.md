# Sustained catch-up under natural scheduling

The Linux worker retained one fully covered audio batch during 310.5 seconds of loopback capture. It woke 122.720 ms late, kept its drive clock continuous and was back on deadline by the end of the ten-second reporting window. Playback ran for another 310.5 steady seconds with a worst wake of 100.866 ms, below the 120 ms threshold. Both sources advanced through every steady input interval and all 62 windows cleared 20% worker headroom.

**Keep the 250 ms candidate opt-in.** One natural late batch demonstrates recovery near the lower threshold. The earlier controlled playback recovered at 138 and 213 ms, and the historical cost replay found that repeated stalls could leave the worker several hundred milliseconds behind. The next comparison is closely spaced stalls in the running worker, replaying the same delay sequence under both policies and checking when the older input reaches the Scene. [Controlled worker results](WORKER_CATCHUP_RESULTS.md) · [Historical stall replay](CATCHUP_RESULTS.md)

## Comparison with the archived 120 ms control

| Steady measurement | Playback control | Playback catch-up | Loopback control | Loopback catch-up |
|---|---:|---:|---:|---:|
| Wall time (s) | 310.455 | 310.535 | 310.642 | 310.504 |
| Worker batches | 9,314 | 9,316 | 9,309 | 9,315 |
| Worker headroom, range of window values | 29.43–35.69% | 29.64–34.86% | 27.14–32.04% | 27.41–34.41% |
| Newly uncovered 3 ms steps | 0 | 0 | 0 | 0 |
| Worker rebases | 0 | 0 | 2 | 0 |
| Skipped audio time (ms) | 0 | 0 | 348–354 | 0 |
| Peak / final deadline debt (ms) | 77.961 / 0 | 100.683 / 0 | 210.808 / 0 | 122.657 / 0 |
| Native callback to Scene, range of window p95 (ms) | 86.39–105.70 | 107.06–109.43 | 92.28–108.11 | 92.92–115.15 |
| Scene ticks/s | 29.975 | 30.000 | 29.996 | 29.948 |

The candidate advanced 103,511 playback steps and 103,500 capture steps. Neither source had a native audio resync, invalid packet or clipped sample. The 30 playback and 28 capture missing steps visible in the final screenshots all preceded the steady windows.

Capture window 26 spanned 250.371–260.404 steady seconds. It had one retained late batch, 29.20% headroom, zero clock shift and zero endpoint debt. Its callback-to-Scene age was 99.913 ms at p95 and 215.925 ms at maximum. Playback's maximum observed callback age was 199.207 ms in a window with no retention. The maximum uses the latest covered callback for each newly displayed physical step. Both recovery and unrelated scheduling delays can increase this measure. The ten-second reports cannot identify the precise duration of the natural recovery or assign its window maximum to a specific batch.

The control and candidate ran in separate sessions. They shared the fixture, CPU affinity, Linux runner, engine, plugins and both native solver/audio libraries. The Dart AOT image changed. The 348–354 ms skipped in the earlier capture describes that control run's two stalls. The candidate experienced a different schedule. Hardware acquisition, transducer response and display scanout remain outside the callback-to-Scene measurements. [Archived control](DEFAULT_PROFILE_RESULTS.md)

## Measurement and reproduction

The worker increments a cumulative counter after successfully advancing and copying a batch whose audio wake exceeded 120 ms. Each accepted batch counts once, including batches between display snapshots. The assessment subtracts successive counters within one uninterrupted audio epoch, checks the active policy, and computes skipped time and endpoint debt from PCM frames and physical steps. It also checks the actual app arguments, absence of per-batch tracing, source and binary fingerprints, route ownership and cleanup. The process monitor recorded 331 fresh observations per source with maximum sampling gaps of 1.01 seconds.

In a separate traced check, 11 accepted late batches accumulated across the two injected sub-cap stalls. The reset control and the same-epoch partial-expiry case each counted zero retained batches. The snapshot counters agreed with the per-attempt trace at all 980 captured snapshots. The independent solver replay matched all 10,887 forces and all particle records. The deterministic fixture, trace and replay files for this check are in `.local/sustained-catchup/counter-checks`.

Build the Linux scheduling profile and use the isolated playback sink and named capture route from the audio probe README. Run the same bundle twice with `--steps=0 --execution=0 --lookbehind-us=80000 --covered-catch-up`, ordinary OpenMP settings and both tracing paths unset. Record 330 seconds after source verification for each run. The report uses 31 complete ten-second steady windows per source. [Isolated audio setup](README.md#isolated-pcm-continuity-check)

```sh
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart --dart-define=WADE_MEASURE=true
python3 tools/audio_probe/assess_default_profile.py .local/sustained-catchup .local/sustained-catchup/assessment.json --covered-catch-up
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_sustained_catchup.py .local/sustained-catchup/assessment.json .local/sustained-catchup/comparison
```

The measured bundle, source copies, capture scripts, raw logs, route records, PNG/SVG comparison and both app screenshots are in `.local/sustained-catchup`. The reference record includes each window's retention count, skipped-time bounds, headroom, debt and input age. [Reference measurements](sustained_catchup_reference.json)
