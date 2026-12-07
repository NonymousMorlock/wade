# Coverage-checked catch-up in the Linux worker

In two short runs of the same Flutter profile build, coverage-checked catch-up preserved the audio across wakes 138 and 213 ms late. The 120 ms control skipped 350.681 ms across those two wakes. Catch-up also made the displayed input older. In the ten-second window containing the stalls, native callback receipt to Scene update reached 136.076 ms at p95 with catch-up and 111.289 ms with the control. Both policies rebased at the third, 300 ms stall. The app still defaults to the 120 ms rebase.

## Playback in Flutter

Each trial played the same 48 kHz WAV through the app mixer and a verified silent output route. Both used the ordinary four-thread solver, 30 Hz worker and 80 ms lookbehind. The probe delayed the first timer for physical batches 101, 176 and 251. Each subsequent batch did its real sampling, solve and snapshot copy. Recovery ends at the first completed batch that meets its current deadline. For a rebase that deadline has moved forward by the skipped interval.

| Requested delay | Policy | Actual wake lateness | Input skipped | Batches to deadline | Time from wake to recovery | Peak callback age at snapshot copy |
|---|---|---:|---:|---:|---:|---:|
| 138 ms | 120 ms control | 137.705 ms | 137.706 ms | 1 | 21.588 ms | 58.373 ms |
| 138 ms | Covered up to 250 ms | 138.311 ms | 0 | 12 | 259.866 ms | 198.890 ms |
| 213 ms | 120 ms control | 212.974 ms | 212.975 ms | 1 | 20.596 ms | 60.398 ms |
| 213 ms | Covered up to 250 ms | 213.329 ms | 0 | 19 | 414.862 ms | 277.598 ms |
| 300 ms | 120 ms control | 299.955 ms | 299.955 ms | 1 | 20.756 ms | 66.666 ms |
| 300 ms | Covered up to 250 ms | 300.302 ms | 300.302 ms | 1 | 22.085 ms | 61.008 ms |

Both complete ten-second windows had zero newly uncovered steps and about 30 Scene updates/s. Worker work left 35.55% headroom in the control window and 33.88% in the candidate window. Startup accounted for the cumulative 27 and 30 missing substeps. The windows span all three injections. Per-batch tracing adds overhead, host load can vary between runs, and the 250 ms threshold limits wake lateness only. Callback age measures the last covered substep. Hardware buffering, filter response and scanout remain outside these measurements.

## Forcing and particle parity

The worker now has an opt-in policy for direct native audio. For lateness above 120 ms and at most 250 ms, it samples the original interval once. It accepts that buffer only if every 3 ms substep is covered and the final bin belongs to the previous batch's reported nonzero epoch. The native tap clears its history when the epoch changes and returns coverage, metadata and forces under one lock. A rejected read advances zero physical steps. The worker shifts its baseline and samples the shifted interval on the retry. Only the accepted batch contributes to the missing-step counter.

Three additional AOT Dart runs exercised the same worker isolate with clocked, deterministic PCM and independent snapshot requests. Two ran for 430 batches at the normal lookbehind. The third deliberately extended lookbehind to 620 ms to force real ring expiry during a wake below the cap.

| Candidate guard | Observation | Outcome |
|---|---|---|
| Above 250 ms | 300.061 ms late | Rebased before sampling |
| Partial coverage after epoch change | Three uncovered substeps | Discarded provisional forces |
| Full coverage after epoch change | Zero uncovered, epoch changed from 2 to 3 | Rebased |
| Partial expiry within the same epoch | 165.202 ms late, three uncovered, epoch stayed at 1 | Rebased |

A fresh native PCM ring sampled each accepted interval shortly after its end. All **10,887 applied forces** matched byte for byte. An independent native world advanced with those timely forces and matched the live worker's 935 particle records at **all 980 snapshots**. The checks also validated the physical steps, reported rebase and missing counts, particle IDs, containment flag and iteration guard. Each policy was compared against its own source origin. Separate playback starts have independent clock phases.

## Reproduction and artifacts

Build the ordinary bridge as described in the audio probe README. From the repository root, the following commands run the controlled trials and verify the physics without a desktop session. Supply a fresh output directory.

```sh
flutter build linux --profile --no-pub -t tools/audio_probe/profile_scheduling.dart --dart-define=WADE_MEASURE=true
trial=.local/worker-catchup-repeat
libs=build/linux/x64/profile/bundle/lib
mkdir -p "$trial"
dart compile exe packages/wade_fluid/tool/trial_catchup.dart -o "$trial/runner"
for policy in reset covered expiry; do
  "$trial/runner" "$trial/fixture-$policy" "$libs" "$policy" || exit 1
done
python3 tools/audio_probe/assess_worker_catchup.py "$trial" "$trial/assessment" --fixtures-only --libs "$libs"
```

For the desktop comparison, use the same profile binary twice with `--steps=0 --lookbehind-us=80000 --execution=0 --stall-trial`. Add `--covered-catch-up` for the candidate. Give each run a fresh `WADE_WORKER_TRACE` file, enable Flutter GPU and open the fixture on the isolated playback route. Omit `--stall-trial` to exercise the policy under natural scheduling. The trial trace appends the requested interval, prior and sampled epochs, coverage count, last callback time and the exact binary64 force bits. A negative coverage count denotes a read that was never attempted.

Raw traces, PCM origins, particle buffers, profile manifests, source hashes and app screenshots are in `.local/worker-catchup`. The two desktop captures are `music-reset/sustained.png` and `music-covered/sustained.png`. The assessment can be repeated against those captures with the following commands. The compact measurements and trace hashes are also in [the reference record](worker_catchup_reference.json).

```sh
python3 tools/audio_probe/assess_worker_catchup.py .local/worker-catchup .local/worker-catchup/new-assessment
.local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_worker_catchup.py .local/worker-catchup .local/worker-catchup/new-assessment
```

The next comparison is sustained playback and named loopback capture with catch-up enabled, ordinary scheduling, no injected delays and per-batch tracing off. Measure skipped input, uncovered steps, deadline debt, input age and headroom against the sustained control before choosing a default.
