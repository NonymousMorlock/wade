# Physical experiment results

Recorded 5 December 2026. **Phase 1 is complete as a qualitative three-dimensional
feasibility experiment.** Twenty-one controlled runs passed all 99 assessment
checks: finite state, containment, solver iteration budgets, occupied surface
probes, correct forcing, identical settling controls, and a viscosity response
that survives temporal and spatial refinement. Two CLI tests also passed,
covering invalid physics/typos and preservation of existing results.

This establishes a working physical solver experiment. Quantitative convergence,
capillary calibration, Faraday-wave onset, and real-time operation remain open.
The Flutter app continues to show its rendering baseline.

## Reproduction and evidence

Use the [build/run instructions](README.md) and [pinned solver lock](solver.lock.json).
The [reference measurements](reference_results.json) retain the configuration,
hardware, executable/source fingerprints, per-run summaries, thread counts, and
assessment results. Full local evidence is in
[fluid-validated](../../.local/benchmarks/fluid-validated/), including input JSON,
CSV measurements, particle snapshots, `comparison.csv`, and source manifests.

The checked build script uses SPlisHSPlasH
`043c373094728d599f4b3999a043fe6520bae662`, GCC 15.3.1, Release, double precision,
and CompactNSearch. Hardware: Intel Core i5-8300H, four physical cores/eight logical
CPUs, Linux x86_64. The baseline and timestep cases used one OpenMP thread; the
finer-particle and sweep cases used four. Viscosity pairs always use identical
thread counts. Across 183 overlapping finer-grid samples, one and four threads
produced identical physics values at the exported precision; timings differed.

The full suite can be rerun in one command using four threads. To reproduce the
recorded division into batches:

```sh
python3 tools/fluid_probe/build.py
python3 tools/fluid_probe/test_cli.py
python3 tools/fluid_probe/run_suite.py --output .local/benchmarks/repeat-base --threads 1 --cases quiet_low decay_low driven_low quiet_medium decay_medium driven_medium quiet_high decay_high driven_high decay_low_half_dt driven_low_half_dt decay_high_half_dt driven_high_half_dt
python3 tools/fluid_probe/run_suite.py --output .local/benchmarks/repeat-fine --threads 4 --cases decay_low_fine driven_low_fine decay_high_fine driven_high_fine sweep_f4_a3 sweep_f4_a6 sweep_f8_a3 sweep_f8_a6
python3 tools/fluid_probe/merge_results.py .local/benchmarks/repeat-base .local/benchmarks/repeat-fine --output .local/benchmarks/repeat-all
python3 tools/fluid_probe/assess.py .local/benchmarks/repeat-all
```

The original single-thread finer run was interrupted to change thread count;
its incomplete output was excluded from the collected results. Completed batches
were collected with configuration/fingerprint checks. The build-script
verification left the executable fingerprint unchanged.

## Physical response

The tank, common settling stage, shaker ramp, physical units, bulk/wall viscosity
separation, and surface-probe definitions are specified in [the contract](README.md#experiment-contract).
The baseline uses 935 particles, dt = 0.002 s, and a 6 Hz, 6 m/s² vertical shaker.
All runs settle for 1.5 s, then measure 3 s. “Late” means experiment time 1.5–3 s.

Mean late kinetic energy (J):

| Kinematic viscosity (m²/s) | Quiet | Seeded free decay | Seeded + shaker |
| --- | ---: | ---: | ---: |
| 1e-06 | 0.00040665 | 0.00076526 | 0.01217 |
| 0.0001 | 2.0432e-05 | 3.8216e-05 | 0.0027512 |
| 0.01 | 8.2219e-07 | 7.9939e-07 | 8.317e-06 |

The early seeded centre-of-mass oscillation is **27.4 times** the quiet control's
standard deviation, measured over 0.05–1 s. The low-viscosity driven run has
**15.9 times** the late energy of the corresponding free-decay run. These provide
evidence beyond background particle motion. Quiet low-viscosity energy grows to
a numerical background; its energy must not be interpreted as a measured wave
amplitude or physical thermal motion.

All 21 runs retained every fluid particle inside the open tank. The largest mean
positive density error in the late windows was 0.0205%; the initial lattice had
a 4.66% maximum positive density error before settling. Absolute density error
also includes free-surface underdensity. The maximum difference between the
exported shaker acceleration and independent substep quadrature was
6.2e-7 m/s². No pressure/viscosity solve reached its 200-iteration cap; sampled
divergence iterations stayed below the cap too.

## Numerical refinement

Energy ratios compare low viscosity (1e-6 m²/s) with high viscosity (1e-2 m²/s).
Each ratio uses the same discrete mass, so mass normalization leaves it unchanged.

| Profile | Particles | dt (ms) | Discrete mass (kg) | Decay low/high energy | Driven low/high energy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Base | 935 | 2 | 2.2163 | 957× | 1463× |
| Half timestep | 935 | 1 | 2.2163 | 468× | 1750× |
| Finer particles + half timestep | 2415 | 1 | 2.4150 | 598× | 2677× |

The viscosity ordering survives both refinements by several hundred-fold or
more. Halving dt changes low-viscosity late energy by 2.8% in decay and 6.2% under
the shaker. Residual high-viscosity decay energy is more sensitive to the timestep.

Spatial refinement changes discrete mass by about 9%, because the initial lattice
excludes wall-aligned particle centres. After mass normalization, low-viscosity
driven energy changes by about 33% from the base to the finer grid; high-viscosity
residuals change more. This validates the qualitative trend, not a
resolution-independent response curve. Slip walls and an uncalibrated surface
coefficient also limit quantitative material claims.

See the local [time series](../../.local/benchmarks/fluid-validated/plots/viscosity.png),
[specific-energy refinement plot](../../.local/benchmarks/fluid-validated/plots/refinement.png),
and [actual 3D particle snapshots](../../.local/benchmarks/fluid-validated/plots/particles.png).

## Frequency/strength sweep and timing

All sweep cases use low viscosity and 935 particles with four threads:

| Frequency (Hz) | Acceleration (m/s²) | Mean late energy (J) | Simulated time / loop wall time |
| ---: | ---: | ---: | ---: |
| 4 | 3 | 0.0018712 | 0.271× |
| 4 | 6 | 0.007777 | 0.274× |
| 8 | 3 | 0.0026118 | 0.268× |
| 8 | 6 | 0.0184 | 0.273× |

Both tested frequencies respond to drive strength. The sweep does not measure a
Faraday instability threshold or an audio-device transfer function.

The best observed four-thread sweep ran at **0.274× real time**, about 3.6 s of
wall time per simulated second. The 2415-particle reference cases ran at about
0.060–0.067×, including the settling stage and diagnostics/export. These short
exploratory timings do not meet the real-time target or establish a sustained
frame budget. One-thread baseline timings should not be compared directly with
four-thread timings as a resolution-only effect.

## Rejected configurations and next decision

The initial single-precision AVX run produced a non-finite state. Scalar single
precision also failed during settling, so disabling AVX did not resolve it.
The root cause was not diagnosed during phase 1; the later
[runtime investigation](RUNTIME_RESULTS.md) traced and corrected an adhesion-kernel
roundoff failure. A 12 m/s² exploratory low-viscosity shaker run
lost a particle and was rejected; the accepted suite uses 3–6 m/s². Logs remain
under `.local/benchmarks/fluid-initial/` and `.local/benchmarks/fluid-double/`.

The double-precision reference is a correctness experiment; its measured
performance did not justify Flutter integration. See the separate
[runtime decision and measurements](RUNTIME_RESULTS.md) for phase 2.
