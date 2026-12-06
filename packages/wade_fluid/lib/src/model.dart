import 'dart:typed_data';

enum FluidDrive { synthetic, audio }

/// Settings in SI units. Changes restart the common settling stage.
class FluidSettings {
  const new({
    this.viscosity = 1e-6,
    this.acceleration = 6,
    this.frequency = 6,
    this.drive = FluidDrive.synthetic,
  });

  final FluidDrive drive;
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
    this.missingDriveSteps = 0,
  });

  static const count = 935;
  static const stride = 20;
  static const dt = .003;

  /// Estimated source-bin midpoint (arrival-anchored, no hardware timestamp).
  final int driveTimeMicros;
  final int driveClockResyncs;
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
