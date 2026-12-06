# Standalone fluid experiment

This Linux experiment drives an actual three-dimensional SPlisHSPlasH particle
fluid before introducing Flutter, audio, or a reconstructed surface.
The first completed comparison is recorded in [RESULTS.md](RESULTS.md).
Runtime measurements and the supported profile are in [RUNTIME_RESULTS.md](RUNTIME_RESULTS.md).
The Linux Flutter prototype is documented in [INTEGRATION_RESULTS.md](INTEGRATION_RESULTS.md)
and [the native package](../../packages/wade_fluid/README.md).

Native thread ownership is a separate scheduling probe, documented in
[OWNERSHIP_RESULTS.md](../audio_probe/OWNERSHIP_RESULTS.md). After building the
bridge, `python3 tools/fluid_probe/test_ownership.py` checks changing serialized
caller threads, atomic invalid-input rejection, repeated worlds, identical
particle bytes and owner shutdown. The standalone handoff can also be checked
without the solver:

```sh
clang++ -std=c++17 -pthread -fsanitize=thread -g -O1 \
  tools/fluid_probe/test_owner.cpp -o /tmp/wade-owner-test
/tmp/wade-owner-test
```

This requires a compiler with the ThreadSanitizer runtime. It checks the command
handoff and exception/lifetime synchronization, not the solver's OpenMP code.

## Build and run

Requirements: Git, Python 3 (standard library only), CMake 3.19+, a C++17 compiler,
Make, and OpenMP. The first build needs network access. All fetched source and
build products stay under `.local/fluid_probe`; no system packages are installed.

From the repository root:

```sh
python3 tools/fluid_probe/build.py
python3 tools/fluid_probe/test_cli.py
python3 tools/fluid_probe/run_suite.py --output .local/benchmarks/fluid-physical --threads 4
python3 tools/fluid_probe/assess.py .local/benchmarks/fluid-physical
```

The build script verifies the exact solver revision and adhesion-patch hash in
`solver.lock.json`. It applies the recorded patch to a clean checkout, accepts
exactly that diff on subsequent builds, and refuses other tracked changes. Upstream CMake pins
CompactNSearch, Discregrid, and GenericParameters. Its `SPH_LIBS_ONLY` build avoids
the GUI, Python bindings, and rigid-body simulator. The probe target is attached
with `CMAKE_PROJECT_INCLUDE`. Use Makefiles:
upstream external static libraries do not declare the byproducts Ninja needs.
The build uses Release, double precision, the CPU neighborhood search, and the
upstream host-specific compiler optimization flags; the binary is not portable
to arbitrary CPUs. See `DEPENDENCIES.md` for the fetched/built dependencies.

The original, unpatched single-precision builds produced non-finite states.
The runtime investigation traced this to cancellation in the adhesion kernel's
fourth-root argument, including when wall adhesion is zero. The recorded patch
factors the same polynomial and checks the vector's rounded support radius.
It does not clamp particles or add damping. Each build runs a focused kernel
regression test. The phase-1 double-precision measurements remain the historical
reference; their executable is preserved locally under `reference-bin`.

Build the faster single-precision SIMD variant, then repeat the physical checks:

```sh
python3 tools/fluid_probe/build.py --precision float
python3 tools/fluid_probe/run_suite.py --binary .local/fluid_probe/float-avx/bin/wade_fluid_probe --config tools/fluid_probe/runtime_profile.json --threads 4 --output .local/benchmarks/repeat-runtime-physics
python3 tools/fluid_probe/assess.py .local/benchmarks/repeat-runtime-physics
python3 tools/fluid_probe/runtime_bench.py --binary .local/fluid_probe/float-avx/bin/wade_fluid_probe --output .local/benchmarks/repeat-runtime-screen
python3 tools/fluid_probe/runtime_bench.py --binary .local/fluid_probe/float-avx/bin/wade_fluid_probe --config tools/fluid_probe/runtime_profile.json --mode sustained --duration 300 --threads 4 --output .local/benchmarks/repeat-runtime-sustained
python3 tools/fluid_probe/assess_runtime.py .local/benchmarks/repeat-runtime-physics .local/benchmarks/repeat-runtime-sustained
```

`--scalar` disables SIMD for a float build; `--build-dir` reuses an existing
CMake build directory. The recorded investigation reused `.local/fluid_probe/release`.
`build-manifest.json` records commands and source/patch/executable fingerprints.
The runtime profile uses 3 ms, 0.05% pressure and 0.1% divergence tolerances,
and enables 30 Hz native snapshot packing/copying. The defaults remain the
stricter 2 ms / 0.01% experiment. These quality settings are assessed separately.
The suite halves the configured base timestep for temporal refinement.

The recorded five-minute run passes the requested capacity target, while the
stricter overall assessment still exits 1 for recovered deadline debt and the
compression guard. Its JSON keeps `passed: false` and independently records
`capacity_target_passed: true`. See the runtime report before treating these
results as an integrated frame-rate or physical-accuracy guarantee.

Run a subset or an individual configuration:

```sh
python3 tools/fluid_probe/run_suite.py --output .local/benchmarks/fluid-small --cases quiet_low decay_low decay_high driven_low driven_high
OMP_NUM_THREADS=1 .local/fluid_probe/double/bin/wade_fluid_probe tools/fluid_probe/tank.json .local/benchmarks/one-fluid-run
```

Output directories must be new. A completed suite can be resumed with `--resume`
using the same binary hash, configurations, and thread count; more cases may be
added while retaining all previous cases. Incomplete runs are
preserved and require a new destination. Simulations run sequentially. Every run
writes its input, metrics, and summary; selected runs also export particle
snapshots. `manifest.json` records the hardware and executable fingerprint;
`suite.json` collects results and failures. Exit status 1 means an invalid
configuration/state or file error; status 2 means at least one particle escaped.
A failure never becomes an accepted simulation by clipping particles.

Compatible batches can be collected with
`python3 tools/fluid_probe/merge_results.py BATCH_A BATCH_B --output NEW_DIRECTORY`.
It checks the executable fingerprint and case configurations and preserves both
source manifests, including thread counts. Only completed cases are collected;
duplicate cases and batches with failures are rejected.

`assess.py` checks containment, finite state, iteration limits, surface probe
coverage, the applied shaker against independent numerical integration, identical
settling controls, seeded motion above background, and viscosity ordering under
refinement. Its thresholds are coarse feasibility gates, not a validation against
an analytical solution. `test_cli.py` exercises invalid physics and preservation
of existing results without starting a simulation.

Optional plots (install into an isolated environment):

```sh
uv venv .local/fluid_probe/plot-env
uv pip install --python .local/fluid_probe/plot-env/bin/python -r tools/fluid_probe/plot-requirements.txt
.local/fluid_probe/plot-env/bin/python tools/fluid_probe/plot_results.py .local/benchmarks/fluid-physical
```

## Experiment contract

- Coordinates are metres; y points up. Gravity is −9.81 m/s². Density is
  1000 kg/m³. The open rectangular tank is 0.24 × 0.16 m with walls 0.24 m high.
  The initial particle lattice extends toward a nominal 0.08 m fill level.
- DFSPH supplies pressure and divergence solves. The fixed timestep is independent
  of export rate. Pressure and divergence tolerances are each 0.01 percent;
  iteration caps are 200. No adaptive timestep, artificial XSPH smoothing,
  vorticity force, drag, particle clipping, or animated boundaries are used.
- Two layers of static Akinci 2012 boundary particles form the bottom and sides.
  Zero wall viscosity gives a slip-wall experiment; it does not model a calibrated
  no-slip container. Adhesion is zero.
- The Weiler 2018 implicit solver's bulk input is kinematic viscosity ν in m²/s.
  The pinned implementation computes `mu = viscosity * density0` in
  `SPlisHSPlasH/Viscosity/Viscosity_Weiler2018.cpp`. Wall viscosity is an independent
  parameter and is held constant. The viscosity solve's relative tolerance is
  1e-5 with a 200-iteration cap.
- Akinci 2013 surface tension uses a fixed coefficient of 0.05. Its macroscopic
  capillary calibration has not been validated; the coefficient is recorded as
  a solver parameter, not labelled as a measured surface tension in N/m.
- Each run first settles the identical initial lattice for 1.5 s at ν = 0.001
  m²/s. At experiment time zero, only bulk viscosity changes and a uniform
  +x velocity of 0.03 m/s seeds sloshing. The viscosity warm start is cleared.
  Quiet controls have no impulse. All other parameters remain identical within
  each viscosity comparison.
- The virtual container acceleration is vertical:
  `a(t) = A (1 − exp(−t/0.25)) sin(2πft)`, for t ≥ 0.
  The solver receives `g_effective_y = −9.81 − a(t)`. Each substep uses the exact
  average acceleration over that substep. No equivalent boundary translation is
  added. This formulation covers rigid translation, not container rotation.
- Three viscosities (1e-6, 1e-4, 1e-2 m²/s) are compared in quiet, decay, and
  driven conditions. The reference drive is 6 Hz, 6 m/s². The sweep adds 4 and
  8 Hz at 3 and 6 m/s². The initial 12 m/s² exploratory run lost a particle and
  was rejected. A response to this shaker does not by itself establish
  a Faraday instability, its onset threshold, or a real speaker's transfer function.
- The base has 935 particles at diameter 0.013333… m with dt = 0.002 s.
  Low/high pairs repeat at dt = 0.001 s and at diameter 0.01 m with dt = 0.001 s
  (2415 particles). The lattice excludes wall-aligned particle centres, so discrete
  fluid mass changes under spatial refinement; compare viscosity ordering and
  specific energy as well as total energy. This is a coarse feasibility check,
  not a claim of mesh-independent convergence.

## Reading measurements

`metrics.csv` includes kinetic energy, centre of mass, surface probes, density
errors, escape counts, solver iterations, and step time. Times before zero belong
to settling. Density is computed by the solver before its position update;
exported positions/energy are after the update. Positive density error measures
compression; absolute density error also includes free-surface underdensity and
is not equivalent to the pressure solver residual.

The surface estimate takes maximum particle-centre height in each of 12 × 8
fixed physical bins. `surface_rms_m` is the variation across occupied bins;
`surface_mode_m` projects those heights onto the first cosine mode along x.
They are diagnostic particle probes, not a reconstructed continuous interface.
Check occupied bin count and particle images alongside them. Centre-of-mass motion
provides a second observable that does not depend on surface binning.

The quiet low-viscosity control measures background particle motion. Compare
seeded and driven responses with that control before calling energy a wave signal.
Higher viscosity should change decay and forced response beyond that background;
repeat the comparison at finer temporal and spatial resolution. Do not equate
"high viscosity has lower energy" alone with physical validation.

Timings separate solver steps from diagnostics/export and include the settling
stage in the reported simulation/wall ratio. Step quantiles cover only the
experiment. Initialization, compilation, and file closure are outside the timed
loop. Detailed diagnostics scan every particle at every step; optional snapshots
are text exports. That ratio is retained for comparison with phase 1.

Runtime measurements additionally pack float x/y/z/speed plus a uint32 particle ID
(20 bytes per particle) into one preallocated buffer, copy into a second buffer,
and consume a value to prevent the compiler from removing the copy. This happens
at 30 Hz independently of particle CSV export. No snapshot queue grows over time.
The probe reports snapshot-copy cost, frame-work quantiles, inclusive internal
solver timers (the CG timer nests inside nonpressure forces), and resident memory.
It retains timing samples for this finite benchmark; that history is not a
proposed unbounded production buffer.

Paced runs sleep to absolute monotonic deadlines rather than adding a delay after
each frame. `runtime.csv` flushes one-second work/memory/debt windows during the
run. Capacity excludes measured sleep time but includes loop bookkeeping,
diagnostics, and metric export. Brief deadline misses and final debt are reported
separately. Native buffer copying does not measure Dart transfer, GPU upload,
rendering, audio latency, or a zero-copy FFI implementation.

No Dart or Flutter application code is changed by this experiment.
