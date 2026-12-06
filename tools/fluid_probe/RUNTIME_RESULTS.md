# Runtime feasibility

Recorded 5 December 2026 on the same Intel Core i5-8300H Linux machine as the
[physical reference](RESULTS.md). This investigation measures a native Linux
prototype. Flutter transfer and rendering are now measured separately in
[INTEGRATION_RESULTS.md](INTEGRATION_RESULTS.md); microphone input and playback
remain later milestones.

**The requested five-minute capacity target is met.** The selected 935-particle
profile sustained 1.907× compute capacity, with 22.59 ms p95 frame work and at
least 32.6% headroom in every measured second. All 21 repeated physical runs
passed the existing 99 checks. Proceed with a bounded Flutter integration
prototype; this is a capacity decision, not a clean pass of every extra guard.

The stricter assessment remains **failed** on two recorded limits: recovered
deadline debt reached 48.62 ms, and instantaneous mean compression reached 0.1060%
against a 0.1% guard. These remain open in the integration handoff. The assessment
retains `passed: false` and separately reports `capacity_target_passed: true`;
its command exits 1. No threshold was relaxed to hide those failures.

## Sustained measurements and evidence

| Measurement | Selected five-minute result |
| --- | ---: |
| Experiment simulation / wall duration | 300 s / 300.0002 s |
| Capacity including bookkeeping, excluding measured sleep | 1.907× |
| Mean compute headroom | 47.6% |
| Slowest normalized one-second work window | 674.26 ms (32.6% headroom) |
| Frame work p95 / p99 / maximum | 22.59 / 25.31 / 78.38 ms |
| Maximum / final deadline debt | 48.62 / 0 ms |
| Native snapshots | 9,000 at 30 Hz; 18,700 bytes each |
| Snapshot pack + copy p95 / total | 0.00425 ms / 28.89 ms |
| Resident-memory span after ten-second warmup | 1.14 MiB |
| Escaped particles | 0 |
| Maximum post-warmup mean compression | 0.1060% |

Three one-second windows contained debt greater than a display frame; all
recovered. The buffer-copy measurement is tiny relative to solver work, so it
does not justify assuming a cheap Flutter upload without measuring that path.

The low-viscosity late-energy changes versus the historical double reference are
−4.6% / −2.7% for base decay/driven, +13.7% / −5.6% at half timestep, and
+19.9% / −2.3% with finer particles. Every comparison remains inside the 25%
engineering bound, and viscosity ordering survives both refinements. Residual
high-viscosity energies remain sensitive to numerical settings.

The [compact record](runtime_reference_results.json) retains configurations,
fingerprints, summaries, and both assessment statuses. Full evidence is local:

- [Final physical matrix](../../.local/benchmarks/runtime-final-physics/), including configs, metrics, particle snapshots, and all 99 check results.
- [Final sustained run](../../.local/benchmarks/runtime-final-sustained/), including per-second budgets and the conservative failed assessment.
- [Timing and memory plot](../../.local/benchmarks/runtime-final-sustained/plots/sustained.png).
- [Candidate comparison](../../.local/benchmarks/runtime-final-sustained/plots/candidates.png).
- [Physical-reference comparison](../../.local/benchmarks/runtime-final-sustained/plots/physics-comparison.png).
- [Actual particle snapshots](../../.local/benchmarks/runtime-final-physics/plots/particles.png).

Use the [reproduction commands](README.md). Rechecking the documented build
left the measured binary fingerprint unchanged. CLI failure-boundary tests and
the kernel regression passed. The measured executable is also preserved under
`.local/fluid_probe/runtime-bin/`.

## Numerical failure and build

The original scalar-float failure was reproduced under GDB with floating-point
exceptions enabled. The first invalid operation was `powf` inside
`SurfaceTension_Akinci2013::step`, evaluating `AdhesionKernel::W` at its support
edge. The expanded argument `-4r²/h + 6r - 2h` can round negative before the fourth
root. The wall force evaluates the kernel even with adhesion coefficient zero;
multiplication by zero does not remove a NaN.

The [recorded patch](patches/0001-stabilize-adhesion-kernel.patch) evaluates the
algebraically identical `2(h-r)(2r/h-1)` and checks the vector's rounded length
against the support radius. It changes numerical evaluation, not viscosity,
particle positions, or damping. The kernel regression reproduced 663 failures
before the patch. Afterward, 192,048 checks passed in each of float and double
precision, including support edges, zero/outside support, and comparison with
long-double interior values.

The solver remains pinned at `043c373094728d599f4b3999a043fe6520bae662`, with
the patch hash pinned separately. GCC 15.3.1 Release flags are `-O3 -DNDEBUG
-march=native -std=gnu++17 -mavx2 -mfma -fopenmp`, with single precision,
CompactNSearch, and upstream gradient precomputation. No fast-math option was
added. The recorded build reused `.local/fluid_probe/release`; the build script
defaults new SIMD builds to `.local/fluid_probe/float-avx`. Exact commands and
fingerprints are retained in the build manifest.

## Profiling and screening

The instrumented strict double-precision short profile spent about 60% of solver
time in pressure projection, 18% in divergence correction, 14% in nonpressure
forces, and 4% in neighbourhood search. Diagnostics/export were about 0.2% of loop
time. Internal timers are inclusive: the viscosity CG timer nests within
nonpressure forces and must not be added again.

Single precision with SIMD and precomputed gradients supplied the major speedup.
It did not alone provide the desired headroom at the strict reference settings.
All screening runs include 30 Hz native snapshot packing/copying. The following
are three-second experiment capacities, excluding settling and measured sleep,
and including diagnostics/bookkeeping; the original phase-1 0.274× ratio included
settling, so the two ratios are not an exact paired speedup measurement.

| Profile | Compute capacity | Frame-work p95 |
| --- | ---: | ---: |
| Strict 935 particles, 2 ms, one thread (two runs) | 0.36–0.37× | 109–111 ms |
| Strict, two threads (two runs) | 0.68× | 59 ms |
| Strict, four threads (two runs) | 1.10–1.12× | 38–43 ms |
| Strict, eight threads (two runs) | 1.00–1.04× | 48–61 ms |
| Strict, four threads, 3 ms | 1.30× | 32.7 ms |
| Four threads, 2 ms, 0.1% pressure/divergence | 1.68× | 26.0 ms |
| Strict, four threads, 504 particles | 2.15× | 19.8 ms |
| Four threads, 2 ms, 0.05% pressure / 0.1% divergence | 1.59× | 28.2 ms |
| Four threads, 3 ms, 0.05% pressure / 0.1% divergence | 1.89× | 26.0 ms |

Explicit core affinity did not improve average capacity in the tighter trials.
The selected profile leaves affinity at the runtime default. Eight threads and
reduced particle count were not selected.

The first 300-second candidate used 935 particles, 2 ms, and 0.1% pressure and
divergence tolerances. It passed the full 99 physics checks and averaged 1.689×
capacity with a 24.60 ms p95 frame, no escapes, and zero final debt. It was still
rejected by the additional guards: one window took 801.01 ms rather than at most
800 ms; maximum recovered debt was 66.94 ms rather than one frame; measured mean
compression reached 0.1145% rather than at most 0.1%. Its raw results and failed
assessment are preserved under `.local/benchmarks/runtime-sustained/`.

## Selected experiment

[runtime_profile.json](runtime_profile.json) retains the tank, fill, 935 particles,
physical viscosities, slip walls, surface coefficient, 1.5-second common settling,
and seeded/forced controls from phase 1. It uses a 3 ms timestep, pressure tolerance
0.05%, divergence tolerance 0.1%, and unchanged viscosity tolerance 1e-5. The native
snapshot rate is 30 Hz. Four OpenMP threads are used.

The repeat matrix halves this profile's timestep to 1.5 ms, and separately uses
2415 particles at 1 ms. The latter remains a qualitative spatial check: the
discrete mass changes with spacing. Comparisons with the earlier reference also
include changed timestep/tolerances; they do not isolate precision alone.

The supported synthetic shaker range is the tested 4–8 Hz and 3–6 m/s². At 8 Hz,
3 ms still gives more than 40 substeps per cycle. The five-minute case uses
low viscosity, 6 Hz, and 6 m/s². These results do not establish audible-frequency
fluid forcing or a calibrated speaker transfer function. The rejected 12 m/s²
case from phase 1 remains outside the supported scene.

## Acceptance method and limits

`assess_runtime.py` requires the existing 99 physical checks, matching native
binary/settings/thread count, a 300-second paced experiment, 9,000 snapshots,
finite contained state, and no solver cap. Its timing gates require overall
capacity at least 1.25×, p95 frame work at most 26.67 ms, every approximately
one-second work window at most 800 ms per simulated second, final debt no greater
than one simulation step, and maximum debt no greater than one display frame.
Window durations are normalized because 3 ms does not divide one second exactly.

Additional guards require resident-memory span below 8 MiB after warmup, mean
compression at most 0.1% after ten seconds, and all 96 surface bins occupied.
Low-viscosity late energies must stay within 25% of the historical reference in
decay/driven cases at all three resolutions. This is a coarse engineering bound;
high-viscosity residual energies are not subjected to a relative bound near their
numerical floor. Neither this bound nor viscosity ordering establishes continuum
convergence or calibrated capillarity.

Snapshots pack 935 × 20 bytes into a preallocated producer buffer and copy into
a preallocated consumer buffer. The benchmark consumes sampled data, so the copy
cannot be optimized away. This measures native packing/copying, including float
conversion and IDs; it does not yet measure an FFI boundary or GPU upload.
The paced test writes lightweight metrics but disables particle text export.
Initialization, compilation, file closure, and later plotting are outside the
timed experiment. The finite benchmark retains timing history, which accounts
for some resident-memory growth; the two snapshot buffers stay fixed in size.

The next integration must own the solver singleton on one worker, keep the
integer-step simulation clock independent of rendering, use bounded snapshot
buffers, and measure UI frame rate and transfer cost again. The current native
singleton supports one active fluid world per process. No mobile/web performance
or integrated latency claim follows from this Linux measurement.
