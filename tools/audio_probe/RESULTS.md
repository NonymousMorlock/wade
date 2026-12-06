# Linux audio integration results

This is the initial Dart PCM prototype report. The subsequent bounded native
transport and five-minute-per-source measurements are recorded in
[TIMING_RESULTS.md](TIMING_RESULTS.md); the original evidence below is retained.

6 December 2026. A working microphone/music prototype is implemented. Its
under-100 ms input-to-visible latency gate remains **open**. All motion still
comes from the same viscous fluid solver. The explicit virtual transducer maps
audio level to a bounded 6 Hz container acceleration; it is not a calibrated
speaker model and does not preserve the original audible carrier phase.

## What changed

- ABI 2 accepts one acceleration mean per 3 ms substep, validates the whole block
  before stepping, and ignores external forcing during common settling.
- Microphone input uses `flutter_recorder` 2.0.8 F32LE PCM. Music uses
  `flutter_soloud` 5.5.1's actual master mixer stream, not visualization packets.
- A continuous filter/carrier produces 3 ms means independently of PCM chunking.
  Gain 1/4/10 is selectable, with a ±6 m/s² limit. The envelope's transition band
  produces sidebands outside the original sinusoidal 4–8 Hz test band.
- Application storage is bounded: one drive packet in flight, at most 144 ms
  coalesced, and 768 ms in the worker. Missing intervals contribute zero.
- Pause, source switch, track restart, seek, interruption, startup failure and
  disposal have explicit ownership. BLoC handles controls; drive/particle packets
  bypass state emissions. Device capture is opt-in.
- A scheduled audio frame over 120 ms late rebases the input clock. Every physical
  substep is retained; lost wall time is not simulated. The resync is counted.

The complete conversion and timing contract is in [README.md](README.md).
Normal disposal was verified to remove the worker isolate and capture stream,
and the app recreated its world successfully afterwards. Hot reload passed.
Active microphone and music hot restarts both released their native devices.
The startup/teardown cleanup for that last finding was added after profiling;
`post-measurement-changes.json` records its two source hashes and checks. Solver,
DSP, queue clock and per-frame snapshot/render code were unchanged.

## PCM delivery evidence

A generated 12 s stereo fixture with a deterministic broadband pilot was played
into an isolated PipeWire sink and captured through a named loopback input. The
probe verified routing before saving any PCM. It compared all **576,000 source
frames** in each mixer channel and the mono recorder stream, after alignment
and fitted gain. The residuals are consistent with float rounding:

| Path | Fitted gain | Maximum sample error | Normalized RMS error |
| --- | ---: | ---: | ---: |
| Mixer left | 0.7071067691 | 1.49 × 10⁻⁸ | 2.69 × 10⁻⁸ |
| Mixer right | 0.7071067691 | 1.49 × 10⁻⁸ | 2.69 × 10⁻⁸ |
| Recorder mono | 0.7071067692 | 2.95 × 10⁻⁸ | 4.05 × 10⁻⁸ |

The recorder delivered 310 chunks of 2,048 frames; callback interval p95 was
43.28 ms and maximum 178.81 ms. The mixer delivered 1,172 chunks of 512 frames;
interval p95 was 11.21 ms and maximum 15.80 ms. The complete fixture remained
continuous despite delivery jitter in this controlled run. Startup offsets
between recordings are not hardware latency. The backend returned zero from its
hardware-latency query; this is not evidence of zero physical latency.

Raw PCM, callback offsets/times, routing and the assessment are under
`.local/audio/continuity`. Scientific PNG/SVG plots are in `.local/audio/plots`.
The saved [reference data](reference_results.json) retains compact evidence.

## Physical and boundary checks

The original 36 s fixture alternates silence, steady tone, smooth level modulation
and abrupt transitions. At default gain 4 its peak 3 ms mean was 4.358 m/s².
A Hann spectrum of this complete fixture placed 0.2214% of acceleration power
outside 4–8 Hz. That finite-window ratio is not a bandwidth guarantee.
All three viscosity runs retained 935 particles, finite state, containment and
iteration guards. Invalid external blocks containing NaN, infinity or values
outside ±6 were rejected before taking any step.

| Kinematic viscosity (m²/s) | Final kinetic energy (J) | Maximum sampled mean compression |
| ---: | ---: | ---: |
| 0.000001 | 0.00836917 | 0.06515% |
| 0.0001 | 0.00119314 | 0.04727% |
| 0.01 | 0.00000367603 | 0.04598% |

Compression here is sampled after each block of at most 12 steps. These cases do
not replace the earlier per-step 21-case assessment, establish arbitrary waveform
accuracy, or validate every gain/device. Their wall times overlapped compilation
and debug checks and are not capacity evidence. The existing synthetic ABI
regression again completed 12 create/destroy cycles and repeated its prior
3 s energy exactly: 0.012731651509570868 J (within the probe comparison tolerance).

The input tests cover chunk independence, sample accounting, stereo cancellation,
silence, clipping/gain limits, corrupt PCM, stall epochs, bounded history,
substep overlap integration and ownership. The native worker check accepted only
five 12-step packets from 1,000 immediate offers (one in flight + 48 queued
values), kept the steady producer loss-free when tested alone, froze on pause,
cleared on reset and supplied zero after input stopped. A separate controlled
400 ms process-group stall verified explicit clock recovery. An earlier run
alongside the profile solver failed its zero-loss producer assertion; that log
is preserved as contended evidence rather than relabelled as a pass.

## Runtime decision and remaining gates

An exploratory profile exposed recovered debt up to 771.438 ms and input-bin age
p95 up to 695.514 ms. This motivated the explicit clock rebase. That exploratory
log remains in `.local/audio/profile-before-clock-rebase.log`; an exact source
snapshot was not retained for that exploratory run. Final profile provenance is
recorded separately in `.local/audio/manifest.json`.

The final profile summary below is generated from complete ten-second windows
bracketed by active input reports. It excludes the first metric end after each
input epoch and preserves raw startup, controls, EOF and overload observations.
These are short prototype profiles, not another five-minute audio soak.

| Source | Complete windows | Observed time | Mean displayed fps | Input-bin age p95 range (estimate) | Worst UI/raster p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| music | 3 | 30.03 s | 29.966 | 113.58–113.74 ms | 1.379/2.305 ms |
| microphone | 4 | 40.07 s | 29.973 | 87.15–122.55 ms | 1.791/3.311 ms |

Both source sessions reported zero rejected drive packets, source resyncs and clipped samples. Missing-drive counts still include initial buffer fill and uncovered substeps; zero queue rejection does not establish deadline coverage. The complete raw log is retained, including silence after the loopback fixture ends.

The 80 ms lookbehind and approximately 55 ms half-rise of the 2 Hz envelope
already consume more than 100 ms before unknown hardware delay and physical
liquid response. The displayed/measured input-bin age is an **arrival-based
estimate**, excluding filter delay, device delay and fluid response. Do not call
it input-to-visible latency. Neither plugin's public stream supplies hardware
sample IDs or ADC/DAC timestamps; loss inside a backend cannot be diagnosed from
arrival counters alone. Upstream native-to-Dart callback allocation is also not
proven bounded under an arbitrary UI stall.

Next work is to move input processing closer to the native callback, expose
sample sequence/timestamps and bounded delivery, measure the full audible-input
to rendered-response path, and choose a tested latency/bandwidth tradeoff. Repeat
sustained audio profiling and numerical forcing/refinement checks before stronger
claims. The earlier strict runtime jitter/compression failures remain open.
Surface reconstruction and mobile/web expansion remain later milestones.

## Saved verification

`.local/audio` holds raw logs, source/build hashes, original generated WAV/PCM,
owned input/output recordings of the coded fixture, native metrics, profile
windows, and PNG/SVG plots. `final-audio-active-debug.png` shows live controlled
capture, while `final-music-ended-profile.png` and
`final-microphone-silence-profile.png` show removal of excitation after the
fixture ends. Earlier exploratory captures are labelled in the provenance note.
Analysis, all seven Flutter tests and scoped BLoC lint pass. The final startup
cleanup was rechecked after the measurements; the compact reference records its
source differences rather than attributing earlier timings to an identical tree.

One hot restart after a concurrent native-asset test build failed to prepare the
root isolate. A fresh isolated launch and repeated restarts succeeded; the cause
was not isolated. A separate direct VM control injection during paint triggered
a scheduling assertion in the test harness; queuing controls on the event loop
corrected it. Those logs remain available. Neither exploratory failure is hidden
by the passing isolated checks.
