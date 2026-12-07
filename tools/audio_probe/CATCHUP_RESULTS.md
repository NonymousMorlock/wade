# Catching up from retained audio

The ordinary worker can consume delayed audio in order after isolated stalls of the sizes seen in the [sustained Flutter run](DEFAULT_PROFILE_RESULTS.md). In the midpoint scenario, 138 ms and 213 ms late wakes produced the same forcing and particle snapshots as uninterrupted input. The current policy skipped 351 ms. Back-to-back stalls gave a different result. Keeping the clock until audio expired cut the playback trace's skipped input by 710 ms, but its peak deadline debt grew from 230 ms to 753 ms.

## Recorded stall sequences

The control reproduced every first wake, input-read timestamp proxy, completion, deadline and clock shift in the two original steady traces. Playback covered 9,249 batches and 102,766 physical steps. Loopback covered 9,148 batches and 101,644 steps. The table reports virtual time. A recovery episode starts at the first wake more than 120 ms late and ends at the first batch that finishes by its current deadline. Recovery time includes any intervening resets.

| Recorded costs | Recovery policy | Resets | Skipped input | Peak finish debt | Longest recovery |
| --- | --- | ---: | ---: | ---: | ---: |
| Playback | Current 120 ms reset | 13 | 2,177.297 ms | 230.175 ms | 2.319 s |
| Playback | Retain while available | 2 | 1,466.808 ms | 752.765 ms | 7.234 s |
| Playback | Retain up to 250 ms late | 5 | 1,497.983 ms | 390.112 ms | 4.649 s |
| Loopback | Current 120 ms reset | 16 | 5,643.025 ms | 1,095.449 ms | 4.926 s |
| Loopback | Retain while available | 5 | 4,872.043 ms | 1,095.449 ms | 4.926 s |
| Loopback | Retain up to 250 ms late | 9 | 4,872.043 ms | 1,095.449 ms | 4.926 s |

All three policies ended with zero debt and zero uncovered substeps in the batches actually used for physics. They consumed different intervals of the fixture. The two retention policies recovered six loopback episodes without shifting the clock. In the severe loopback cluster, one batch finished more than a second past its deadline, beyond the 768 ms history. A wake-time limit acts after the preceding solve has completed. It cannot bound the duration of that solve.

The 250 ms limit is an exploratory comparison added after observing the playback backlog. On playback it spent another 31.175 ms of input relative to retention until expiry and reduced peak debt by 362.653 ms. Neither candidate establishes a new production default. The next step is an opt-in worker trial of coverage-checked catch-up with the tighter limit, measuring actual wake times, deadline recovery, forcing and input age under injected stalls before another sustained two-source run.

## Replaying the two recent stalls

The untraced Flutter capture bounded its two shifts at 135–141 and 210–216 ms, and their sum at 348–354 ms. Its individual batch costs are unavailable. The replay injects delays at batches 100 and 175 of a fresh world and holds ordinary batch work at the historical loopback median of 23.462 ms. The two outer cases stress the independent bounds. Their totals of 345 and 357 ms are outside the measured whole-run interval. The midpoint case lies inside all three bounds. These are controlled scenarios on an active part of the fixture.

Across all three scenarios, retention through 250 ms and retention until expiry consumed every original substep. Catch-up took 328–352 ms after the first late wake and 516 ms after the second. The 120 ms policy returned to its shifted deadline in one normal batch by dropping the intervening audio.

## Forcing and particle checks

The replay delivered 512-frame stereo playback packets or 2,048-frame mono capture packets to the shipped native audio library, with gain 4 and regular 48 kHz delivery. Capture uses the mean of the fixture's two channels. For each read the library integrated the same 3 ms bins used by the app. A late batch tried its original source interval. A retention fallback discarded the entire provisional read and sampled the full batch again at the new origin. Each accepted force stream matched an independent pass that fetched the same source intervals before eviction. A separate uninterrupted pass kept the original origin throughout.

The ordinary native solver replayed all 240 batches from creation for each injected scenario. For the two historical traces it replayed the retention episode with the largest loss, plus ten batches on either side. Each historical excerpt started from a common 500-step settled world. Snapshot comparisons cover the header and all 935 particle records at every selected batch endpoint. The historical excerpts check the physics response to the selected force sequences from a common initial state. They do not reconstruct the original live particle state at the start of those excerpts.

All 2,853 policy snapshots matched independently running the solver on timely reads of the requested intervals. In the midpoint case, both catch-up policies also matched the uninterrupted world at all 240 endpoints. Resetting diverged at batch 101 and stayed different for the remaining 140 snapshots. Its final RMS particle displacement from the uninterrupted world was 28.05 mm, pairing particles by ID. Every selected snapshot passed the finite-state, particle-count and containment checks.

## Scheduling assumptions and reproduction

Batch costs and timer errors come from the earlier [per-batch traces](STALL_RESULTS.md), with hashes checked against the archived reference. Each physical batch keeps its measured delay from the previous completion to timer arming, signed timer error relative to the later of arming and the scheduled start, and time from the read to completion. The simulated wake cannot precede arming. On an original reset, the measured decision and retry overhead stays in the shared wake-to-read time. Sampling uses the logged timestamp immediately before the input call. Counterfactual reset decisions use the available recorded decision delay (zero on an originally ordinary batch). The exact 30 Hz cadence, 80 ms lookbehind and physical step sequence remain fixed.

Costs follow physical batch index. Different forcing, more frequent consecutive worker calls and different host contention could change those costs in a live app. Packet arrivals follow the fixture clock anchored to the measured native epoch. The instrumented runs did not archive every device callback or the original PCM waveform at the tap. Epoch changes, device outages and hardware-to-display latency require separate validation.

Run from the repository root with the archived ordinary bundle, sustained fixture, batch traces and Python with NumPy. Use a fresh replay directory.

```sh
python3 tools/audio_probe/replay_catchup.py .local/catchup-study
python3 tools/audio_probe/check_catchup_particles.py .local/catchup-study .local/catchup-study/physics
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_catchup.py .local/catchup-study
python3 -m unittest discover -s tools/audio_probe -p 'test_*accounting.py'
```

The [reference data](catchup_reference.json) preserves input and library hashes, recovery episodes, forcing digests and particle comparisons. Full timelines, binary forcing streams, per-snapshot hashes and the PNG/SVG plot are in `.local/catchup-study`.
