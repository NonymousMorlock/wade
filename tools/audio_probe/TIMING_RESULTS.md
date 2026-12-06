# Native audio transport and sustained timing

Follow-up: [worker scheduling investigation](SCHEDULING_RESULTS.md) compares
OpenMP waiting and smaller batches. The 6 ms / 60 ms trial failed integrated
headroom and was not selected as the default; the original cadence/lookbehind
remain, with idle resource release and all-batch accounting added.

6 December 2026. PCM processing now runs through native plugin hooks into a
fixed history read directly by the fluid worker. The UI isolate no longer
receives PCM or forwards acceleration packets. This closes the UI-dependent
queueing problem for the tested Linux adapters. **Phase 4's under-100 ms
audio-to-visible acceptance gate remains open**, as do the earlier strict
deadline/compression guards.

## Implementation and ownership

`native/audio/audio.cpp` is a small C++17 library built/bundled by Linux CMake,
separate from the unchanged solver library. It resolves exports from the already
loaded, pinned recorder 2.0.8/player 5.5.1 DSOs and joins their engine callback
registration. Recorder packets are processed and released with their matching
`delete[]`; mixer tokens are claimed and released synchronously with the player's
allocator. Neither path queues PCM into Dart. No dependency sources were changed.

One process-wide history stores 256 bins: 768 ms / 8192 bytes of bin storage.
Short mutex-protected reads integrate bin overlap for up to 12 physical substeps.
Missing portions contribute zero, and an uncovered final substep has no claimed
source timestamp. Old bins are overwritten; history eviction is not a counter
of lost hardware frames. The original Dart packet path remains a headless
regression interface; the app selects `FluidDrive.nativeAudio`.

The transducer is unchanged: 48 kHz F32LE, mono average, 20 Hz DC blocker,
rectification, 2 Hz envelope, gain/limit, 6 Hz carrier, then 3 ms means bounded
to ±6 m/s². Four chunk sizes (144/511/2048/5760 frames) each matched all 12,000
reference means from the 36 s fixture, with maximum error **4.44 × 10⁻¹⁶ m/s²**.
This preserves the earlier forcing experiment; it does not expand its material
or waveform validation. Native tests also cover stereo cancellation, clipping,
invalid/nonfinite input, disabled input, history eviction, partial overlap,
underflow, timestamps, counted frames/epochs and stall recovery.

Timestamps identify receipt at the native hook. Frame sequences start there,
not at ADC/DAC hardware. Recorder delivery still accumulates 2048 frames before
the hook; music still uses the plugin's 128 ms ring with 4096-byte notifications.
Backend buffering, device clock alignment and loss before these hooks remain
unmeasured. Plugin allocation/locking and the history mutex are not a hard
realtime guarantee.

## Live checks

Both sources were routed through the named isolated `wade_probe` / `wade_capture`
devices, with routing and process ownership saved. No physical microphone PCM
was recorded. The original two-tone fixture supplies the test input.

During a deliberate 750 ms UI-isolate stall, music processed another **35,840**
frames and microphone another **36,864**, each without changing source epoch.
A separate two-second microphone UI stall processed **96,256** more frames,
again without changing epoch. These checks show native input processing continues
while the UI is blocked; they do not prove device continuity or deadline coverage
under arbitrary whole-process/backend stalls.

Pause froze physical time and cleared forcing. Seeking while paused retained
that state. EOF removed excitation, and track restart resumed it. Normal widget
disposal released native audio clients and the solver isolate; recreating the app
created a fresh working world. Hot reload/restart and native client cleanup were
checked. The initial music hook attempt rejected an unsupported fixed-chunk
size; threshold mode corrected it. Its failed log remains saved.

## Sustained profile

Hardware/settings: i5-8300H (4 physical / 8 logical cores), 935 particles, float
SIMD, four OpenMP threads, 3 ms physics, viscosity 10⁻⁶ m²/s, audio gain 4,
1280×720, Impeller OpenGLESSDF, Flutter 3.50.1 / Dart 3.14.0. No owned compiler or
second solver ran alongside these profile populations. A generated 336 s fixture
was used for each source. Microphone capture continued delivering silence after
fixture playback ended; the final complete windows include that tail.

The summary requires at least 300 s of complete steady windows in one uninterrupted
source epoch **per source**. Active input reports bracket every selected window;
the first window and common settling are excluded. The complete raw log, including
startup, file-picker activity, EOF and subsequent silence, is retained.

| Source | Windows / time | Mean displayed fps | Estimated input-bin age p95 | Native receipt → Scene p95 | Worker clock rebases |
| --- | ---: | ---: | ---: | ---: | ---: |
| Music | 32 / 320.40 s | 29.982 | 85.97–186.41 ms | 83.94–178.29 ms | 7 |
| Microphone | 35 / 350.58 s | 29.999 | 91.79–123.31 ms | 85.48–112.16 ms | 4 |

Both sources reported zero native input-clock resyncs, invalid packets and clipped
samples. After startup, music added zero uncovered substeps; microphone added
one. The initial missing counts were 27/14 respectively. Native DSP/history work
reported maximum 0.604 ms for music and 1.592 ms for microphone, including history
lock wait but excluding plugin packet allocation/claim/free and device buffering.

Worst window UI/raster p95 were **2.754/16.863 ms** for music and
**1.819/12.767 ms** for microphone. Worst worker p95 reached **38.867/31.124 ms**;
maximum recovered debt reached **217.190/197.091 ms**. Displayed fps alone therefore
does not establish realtime physical-clock fidelity or uniform 20% headroom.
Rebases preserve physical substeps but discard lost wall time explicitly. No
cause for the observed host/worker jitter was isolated in this run.

RSS sampling is partial: the first monitor session was terminated, then restarted.
The plot leaves that gap unmeasured; these samples are not a continuous five-minute
memory test or proof of leak freedom. The input-history bound is structural and
was independently exercised by the native probe.

## Decision and provenance

The native adapter provides bounded application history and traceable delivery
timestamps independently of the UI. It is not a latency acceptance result.
Native receipt-to-Scene excludes upstream device/buffering delay, envelope delay,
liquid response and display presentation. The unchanged 80 ms lookbehind and
approximately 55 ms envelope half-rise already exceed the full 100 ms budget.
Do not silently relax the target or equate source-bin estimates with hardware
timestamps.

Next: investigate worker scheduling/thread wait behaviour, test smaller work
quanta and input buffers, then select a faster transducer response only with
forcing/refinement checks. Measure full audible-input-to-rendered-response timing
against an explicit response threshold and controlled hardware clock/reference.
Surface reconstruction remains later work.

The [native reference](native_timing_reference.json) records source/build hashes,
all selected windows and checks. Raw evidence, original fixtures, PNG/SVG plots and screenshots are under
`.local/audio_timing`. `music-profile-start.png` is active music;
`music-ended-profile.png` shows EOF; `mic-sustained-profile.png` shows active
controlled capture. They were inspected alongside console output.

One post-profile runtime file changed: the UI watchdog now retains the last native
timestamp so PCM drought recovery is counted at the callback, and microphone
pause stops the device before clearing its stream buffer. DSP, native binary,
worker scheduling, snapshots and rendering are unchanged. The healthy measured
source epochs were constant, so the removed drought reset did not run there.
`post-measurement-changes.json` distinguishes measured/final hashes and the final
runtime verification; analysis-script extensions are recorded separately.

The compiled `check_runtime.dart` probe passed an 800 ms mixer-capture drought
while playback continued: the watchdog preserved evidence, and resumed input
incremented native resyncs from 0 to 1. It also verified the named microphone
route, pause/resume and native client release. A preceding attempt to inject an
FFI lookup through VM evaluation terminated the debug process with a Dart kernel
metadata assertion (`:Eval` in the stack); its log remains in `debug-final.log`.
The compiled probe uses the same exported plugin functions without VM injection.
All seven Flutter tests, analysis, native bridge/worker regressions and scoped
BLoC lint pass. The final ordinary app also restarted during active music
playback, released its native audio clients and reported no runtime errors.
