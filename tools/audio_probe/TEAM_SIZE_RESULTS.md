# Two versus four solver threads on Linux

Keep the four-thread solver. In all four matched repeats it finished the same batches faster, both with and without a competing process. With two threads, every measured one-second window missed the 20% headroom target even on the idle host. Both team sizes reproduced the archived music trajectory.

| Team and load | Median batch work, range across repeats | p95 batch work, range across repeats | Batches over 33.33 ms | Windows with ≥20% headroom |
| --- | ---: | ---: | ---: | ---: |
| Two, idle | 27.05–28.19 ms | 31.66–38.32 ms | 45 / 600 | 0 / 20 |
| Four, idle | 15.87–22.35 ms | 20.61–25.14 ms | 2 / 600 | 20 / 20 |
| Two, helper | 55.50–58.95 ms | 65.50–104.68 ms | 600 / 600 | 0 / 20 |
| Four, helper | 32.04–32.80 ms | 38.83–41.54 ms | 222 / 600 | 0 / 20 |

The slowest idle four-thread window retained 31.35% headroom. With the helper, four-thread headroom ranged from −6.36% to 6.18%. Even though the four-thread median stayed inside the frame budget under load, the longest busy batches reached 49.23 ms. The two-thread busy maximum was 141.22 ms. The helper is an imposed CPU workload. Uncontrolled desktop work and clock speed can vary between trials.

## What was measured

On the i5-8300H host, every child received the same four OpenMP places, logical CPUs 0, 1, 2 and 3 on distinct physical cores, with close binding. The ordinary bridge requests four threads at creation and at each advance. Setting the child's `OMP_THREAD_LIMIT` to two or four controls the team that libgomp can supply. The two-thread team used CPUs 0 and 1. In every loaded trial a CPU-bound helper shared CPU 1 with member 1 from creation through replay. It sampled the solver process's affinity masks and recorded positive thread CPU time. The app uses the host's default affinity.

The two diagnostic replays checked the actual OpenMP team inside each of 103,554 wrapped parallel regions per replay. Libgomp also reported each member's CPU binding. Both sizes matched the ordered pressure, divergence and viscosity iteration counts and the applied forcing at all 2,666 steps. Peak counts including settling were 37, 5 and 2, respectively. All 16 ordinary-library timing trials independently matched the archived snapshot header and every particle record at all 240 batch endpoints. The native finite-state, escape and iteration guards ran at every step.

Each trial started a fresh world and replayed the same first 240 archived music batches, including the 500-step settle. Timing excludes the first 90 batches. Each of the four conditions ran once in each position in a four-trial block. The ordinary production binary supplied timing. The diagnostic probes and their logging ran separately.

Batch work sums native advance, OpenMP resource release and one wall-clocked FFI snapshot into the preallocated 935-particle buffer. Snapshot verification, Python loop and file I/O are outside those intervals. Each window contains 30 consecutive batches and uses their actual physical duration (333 or 334 steps of 3 ms). Each repeat contributes five nonoverlapping windows. The replays run unpaced. Clock rebases, audio coverage, Flutter transfer and presentation require an integrated run.

## Material checks and next measurement

The two-thread phase probe also replayed 36 seconds of PCM forcing at each of the three tested viscosities. Across 37,500 steps including settling, the applied acceleration and all three solver iteration counts matched the archived four-thread controls step for step. All 3,000 driven snapshot headers and particle buffers matched byte for byte. The high-viscosity solve reached nine viscosity iterations in a step. Each case had zero escapes and its sampled mean compression stayed below 0.1%.

The next measurement is a sustained app run with the ordinary four-thread bridge and default affinity, first with file playback and then with loopback capture. Record at least five steady minutes per source and check every work window for 20% headroom, alongside clock rebases, accumulated debt and uncovered input. The short headless comparison settles the team-size choice on this machine. Integrated clock continuity is still open.

## Reproduction

Use the archived music and material phase traces from the [solver phase study](SOLVER_PHASE_RESULTS.md). Run each experiment sequentially in a fresh directory on Linux with four accessible physical cores.

```sh
python3 tools/fluid_probe/build.py --precision float --bridge
cmake --build .local/fluid_probe/flutter --target wade_phase_probe -j3
python3 tools/audio_probe/probe_team_size.py .local/phases/music/world-2.json .local/team-size/comparison
python3 tools/audio_probe/check_team_viscosity.py .local/phases/forcing .local/team-size/viscosity
MPLCONFIGDIR=/tmp/wade-mpl .local/fluid_probe/plot-env/bin/python tools/audio_probe/plot_team_size.py \
  .local/team-size/comparison/comparison.json .local/team-size/comparison-plot
python3 -m unittest discover -s tools/audio_probe -p 'test_*accounting.py'
```

The [reference data](team_size_reference.json) records the trial order, input and library hashes, timings, observed teams and material checks. Per-batch CSVs, diagnostic traces, helper records and the PNG/SVG comparison are under `.local/team-size`.
