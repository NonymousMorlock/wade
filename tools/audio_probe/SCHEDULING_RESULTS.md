# Worker scheduling investigation

6 December 2026. **Keep the original 30 Hz worker cadence and 80 ms lookbehind.**
The tested 6 ms / 60 ms configuration failed sustained worker headroom and
retained frequent clock rebases. It is available through an opt-in probe, not
selected as the ordinary app default. Phase 4's under-100 ms input-to-visible
gate and the historical strict deadline/compression guards remain open.

Retained changes: the native bridge soft-releases idle OpenMP resources between
calls, and worker counters now account for every completed batch. The isolated
wait-policy comparison supports the resource-release change; it does not prove
a full-app performance improvement. The restored defaults plus resource release
have final lifecycle/smoke checks, **not a new five-minute profile**.

## Wait-policy screen

Each case started a fresh process against the saved baseline bridge. All cases
used the same settled 935-particle world, four threads, 3 ms physics, 6 Hz / 6 m/s²
synthetic drive and 12 s experiment. The second screen reversed case order;
passive waiting was screened once. No compiler or second owned solver ran during
these measurements. CPU percentage includes all process threads; 100% is one CPU.

| Headless setting | Process CPU, first / reverse | Capacity from measured batch work, first / reverse |
| --- | ---: | ---: |
| 33.3 ms, default wait | 321.0% / 324.7% | 1.841× / 1.814× |
| 33.3 ms, passive throughout | 229.1% / — | 1.300× / — |
| 33.3 ms, soft release after each call | 222.4% / 218.4% | 1.780× / 1.810× |
| 6 ms, default wait | 356.2% / 351.9% | 1.716× / 1.845× |
| 6 ms, soft release after each call | 230.7% / 210.5% | 1.664× / 1.849× |

Soft release reduced CPU by about 31–33% in the 33.3 ms comparison while batch
work p95 remained around 23–24 ms. Making every OpenMP barrier passive lost
substantial capacity. The selected C++ implementation releases resources after
create/advance/destroy, outside parallel regions, retaining fast barriers inside
a batch. Its separate headless 6 ms check used 218.0% CPU and 4.567 ms batch-work
p95. The first soft-release 6 ms screen also recorded a 129.881 ms late-wake/debt
outlier; this is not a hard deadline fix.

All ten cases, including the final bridge, ended with identical particle bytes
and energy for this controlled experiment. These are isolated grouping/wait
checks, not a Flutter benchmark, thermal study or continuum-convergence claim.
The native bridge retains ABI 2 and the same physics/profile settings.

## Integrated 6 ms / 60 ms trial

The ordinary app was temporarily configured for two fixed substeps per 6 ms
deadline and 60 ms lookbehind. Other settings remained: i5-8300H, four OpenMP
threads, viscosity 10⁻⁶ m²/s, audio gain 4, 2 Hz envelope, 6 Hz carrier,
1280×720, Impeller OpenGLESSDF, Flutter 3.50.1 / Dart 3.14.0. Both sources used
the original generated 336 s fixture through verified isolated `wade_probe` /
`wade_capture` routes. No physical microphone audio was recorded. No owned
compiler or second solver ran alongside the steady profile.

Each population contains 32 complete ten-second windows bracketed by live input
reports in one uninterrupted native epoch. First-window/common-settling data,
file-picker activity, EOF and subsequent control windows are excluded; their
raw logs remain saved.

| Metric | Music | Microphone |
| --- | ---: | ---: |
| Complete steady time | 320.475 s | 320.487 s |
| Mean displayed fps | 29.999 | 29.976 |
| Estimated source-bin age, window p95 range | 94.741–185.274 ms | 94.694–179.186 ms |
| Native hook receipt → Scene, window p95 range | 78.095–165.839 ms | 86.495–152.820 ms |
| All-batch worker headroom, window range | 17.17–26.39% | 11.77–22.24% |
| Windows below 20% worker headroom | 5 / 32 | 15 / 32 |
| Worker clock rebases in selected windows | 15 | 16 |
| New uncovered physics steps in selected windows | 0 | 0 |
| Native input-clock resyncs / invalid / clipped | 0 / 0 / 0 | 0 / 0 / 0 |
| Worst UI / raster window p95 | 1.773 / 11.886 ms | 1.734 / 20.221 ms |
| Worst last-observed batch window p95 | 8.684 ms | 11.497 ms |

All-batch maxima carried by these windows include every batch since world reset,
including warmup: work reached 262.621/230.617 ms, debt 315.741/273.374 ms and
late wake 315.856/273.460 ms, music/microphone respectively. Native DSP/history
maximum work was 0.722/1.167 ms, excluding plugin/device allocation and buffering.

Worker headroom is `1 − batch work / physical time advanced` between window
endpoint snapshots. Work includes native audio sampling, stepping and copy; it
excludes timer waiting, UI/raster/device costs. The last-observed batch p95 is
still display-sampled. Cumulative counters/maxima cover the batches between
display snapshots, so older sparse debt/work measurements are not directly
equivalent to these all-batch maxima.

Rebases preserve physical substeps but discard lost wall time and jump the
wall-to-input mapping. Zero uncovered steps therefore does not mean every old
input bin was applied. Approximately 30 displayed fps is not proof of faithful
physical-clock progress or latency. The previous native report had 7/4 rebases
in its selected populations; these separate full-app runs are not controlled A/B
pairs, and no application jitter improvement is established here.

One-second process monitoring remained regular across both sources: fresh-input
sample spans were 335.19/339.18 s, maximum gaps 1.006/1.003 s. RSS ranges were
301.45–313.67 / 304.56–314.66 MiB and median whole-process CPU was 350.8/367.3%.
Source summaries reject reports stale for over three seconds. The raw monitor
and plot also retain EOF/paused tails, labelled by their last input report.
Point samples do not measure between samples or prove leak freedom.

## Physics, final defaults and evidence

The original 36 s audio fixture was rerun in two-step batches at all three
viscosities. Every final energy matched its historical result exactly:
0.00836916717531044 / 0.001193143701253638 / 0.0000036760257124727826 J.
Finite/containment/iteration and atomic invalid-block checks passed. The forcing,
fixed timestep, geometry, viscosity, pressure settings and transducer did not
change. More frequent compression samples are not a new refinement study.
The existing strict synthetic compression/deadline failures remain recorded.

After rejecting the trial as default, the worker restored the exact integer
100-substep/nine-deadline cadence and 80 ms lookbehind. Optional worker settings
and an app-owned worker injection let
`tools/audio_probe/profile_scheduling.dart` reproduce the trial configuration
without changing normal flavor entry points. The final default and probe both
ran and hot-reloaded; active-music hot restart released native clients. Final
analysis, all seven Flutter tests, scoped BLoC lint, four worker cadence/ownership
cycles (default/1/2/12 substeps), legacy audio and forced-stall recovery passed.
`dart fix --apply` made one declaring-parameter fix before final checks.

The [machine reference](scheduling_reference.json) preserves all 64 windows,
native checks, source/build hashes, final default decision and raw artifact
hashes. The measured runtime sources are archived under
`.local/scheduling/profile/measured-source`; `final-decision.json` explicitly
records the five runtime files changed afterwards to restore defaults and expose
the probe. Do not describe the trial populations as measurements of the final
default app. The final native binary is unchanged after the trial.

Raw evidence is in `.local/scheduling`: `screen-1`, `screen-2`, `selected-bridge`,
`forcing`, `profile`, check logs and `plots/scheduling-{screen,profile,process}`
PNG/SVG figures. Active music/microphone sustained screenshots, final default and
probe screenshots were inspected with their logs. All owned apps/playback and
the two isolated audio modules were removed; default devices were unchanged.

Reproduce the analysis after capture:

```sh
python3 tools/audio_probe/summarize_profile.py .local/scheduling/profile --minimum-seconds 300
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python \
  tools/audio_probe/plot_scheduling.py .local/scheduling
python3 tools/audio_probe/assess_scheduling.py .local/scheduling
```

Next isolate the integrated worker's wake/team-management costs, comparing a
stable native owner thread and intermediate batch sizes with the same forcing
and bounded snapshot contract. Do not promote a smaller batch from headless
timing alone. Smaller input buffers and a faster transducer still need separate
PCM/forcing/refinement checks before controlled hardware response timing. The
surface milestone remains deferred until the latency decision is explicit.

The later [ownership follow-up](OWNERSHIP_RESULTS.md) tests the stable-thread
hypothesis with actual caller/execution transition counters and same-AOT app
comparisons. It also measures the retained defaults separately; those later
populations do not replace the rejected 6 ms / 60 ms trial recorded here.
