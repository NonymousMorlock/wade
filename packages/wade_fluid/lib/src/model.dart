import 'dart:typed_data';

enum FluidDrive { synthetic, audio, nativeAudio }

/// Scheduling probes; ordinary applications retain isolate execution.
enum FluidExecution { isolate, nativeThread, nativeThreadRetained }

/// Native hook counters; frame counts begin at the adapter, not at the device.
abstract interface class AudioDiagnostics {
  int get epoch;
  int get frames;
  int get callbacks;
  int get resyncs;
  int get invalid;
  int get clipped;
  int get overwritten;
  int get lastCallbackMicros;
  int get originMicros;
  double get level;
  double get peak;
  double get maxProcessingMs;
  double get clockErrorMs;
  int get source;
}

/// Settings in SI units. Changes restart the common settling stage.
class FluidSettings {
  const new({
    this.viscosity = 1e-6,
    this.acceleration = 6,
    this.frequency = 6,
    this.drive = FluidDrive.synthetic,
    this.audioLookbehindMicros = defaultAudioLookbehindMicros,
  });

  static const defaultAudioLookbehindMicros = 80000;
  final FluidDrive drive;
  final int audioLookbehindMicros;
  final double viscosity;
  final double acceleration;
  final double frequency;

  List<double> get values => [
    viscosity,
    acceleration,
    frequency,
    drive.index.toDouble(),
  ];
}

/// An owned copy. The mixed particle record is x/y/z/speed float32 + uint32 ID.
class FluidSnapshot {
  const new({
    required this.particles,
    required this.step,
    required this.time,
    required this.settling,
    required this.energy,
    required this.compression,
    required this.debtMs,
    required this.workMs,
    required this.copyMs,
    required this.sampleMicros,
    required this.sentMicros,
    required this.receivedMicros,
    this.driveAcceleration = 0,
    this.driveTimeMicros = 0,
    this.driveClockResyncs = 0,
    this.driveClockSkippedMicros = 0,
    this.coveredAudioCatchUp = false,
    this.retainedLateBatches = 0,
    this.missingDriveSteps = 0,
    this.driveCallbackMicros = 0,
    this.driveSourceFrame = 0,
    this.driveEpoch = 0,
    this.workerWorkMicros = 0,
    this.workerBatches = 0,
    this.workerWorstWorkMicros = 0,
    this.workerWorstDebtMicros = 0,
    this.workerWorstWakeMicros = 0,
    this.workQuantumMicros = 33333,
    this.audioLookbehindMicros = 80000,
    this.execution = FluidExecution.isolate,
    this.workerCallerChanges = 0,
    this.workerExecutionChanges = 0,
    this.workerExecutionTid = 0,
  });

  static const count = 935;
  static const stride = 20;
  static const dt = .003;

  /// Estimated source-bin midpoint (arrival-anchored, no hardware timestamp).
  final int driveTimeMicros;

  /// Native hook delivery (not hardware time), and its counted source frame.
  final int driveCallbackMicros;
  final int driveSourceFrame;
  final int driveEpoch;
  final int driveClockResyncs;

  /// Input time skipped by late-wake rebases since the last world reset.
  final int driveClockSkippedMicros;
  final bool coveredAudioCatchUp;

  /// Fully covered batches completed after wakes over 120 ms late since reset.
  final int retainedLateBatches;

  /// Cumulative since world reset, covering every batch, including those
  /// between display snapshots. Work includes native audio sampling and copy.
  final int workerWorkMicros;
  final int workerBatches;
  final int workerWorstWorkMicros;
  final int workerWorstDebtMicros;
  final int workerWorstWakeMicros;
  final int workQuantumMicros;
  final int audioLookbehindMicros;
  final FluidExecution execution;
  final int workerCallerChanges;
  final int workerExecutionChanges;
  final int workerExecutionTid;
  final double driveAcceleration;
  final int missingDriveSteps;
  final ByteData particles;
  final int step;
  final double time;
  final bool settling;
  final double energy;
  final double compression;
  final double debtMs;
  final double workMs;
  final double copyMs;
  final int sampleMicros;
  final int sentMicros;
  final int receivedMicros;
}
