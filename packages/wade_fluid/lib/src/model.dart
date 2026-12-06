import 'dart:typed_data';

/// Settings in SI units. Changes restart the common settling stage.
class FluidSettings {
  const new({this.viscosity = 1e-6, this.acceleration = 6, this.frequency = 6});

  final double viscosity;
  final double acceleration;
  final double frequency;

  List<double> get values => [viscosity, acceleration, frequency];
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
  });

  static const count = 935;
  static const stride = 20;
  static const dt = .003;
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
