import 'dart:math' as math;
import 'dart:typed_data';

import 'package:wade_fluid/wade_fluid.dart';

/// A virtual transducer, not a calibration of microphone pressure to motion.
/// 48 kHz interleaved F32LE -> mono -> 20 Hz DC blocker -> absolute value ->
/// 2 Hz one-pole envelope -> gain/limit -> 6 Hz carrier -> 3 ms means.
/// The envelope filter has a transition band: the modulated output is NOT a
/// brick-wall 4–8 Hz signal. Transients require their own physical checks.
class PcmShaker {
  new({double gain = 4}) {
    this.gain = gain;
  }

  double _gain = 4;
  double get gain => _gain;
  set gain(double value) {
    if (!value.isFinite || value < 1 || value > 10) {
      throw ArgumentError.value(value, 'gain', 'Expected 1..10');
    }
    _gain = value;
  }

  static const sampleRate = 48000;
  static const samplesPerStep = 144;
  static final double _dcPole = math.exp(-2 * math.pi * 20 / sampleRate);
  static final double _envelopePole = math.exp(-2 * math.pi * 2 / sampleRate);
  int frames = 0;
  int clipped = 0;
  int epoch = 0;
  int resyncs = 0;
  int? _origin;
  int? _lastArrival;
  double _previous = 0;
  double _dc = 0;
  double _envelope = 0;
  double _sum = 0;
  int _binSamples = 0;
  double level = 0;
  double peakAcceleration = 0;
  double clockErrorMs = 0;

  void reset() {
    frames = 0;
    _origin = null;
    _lastArrival = null;
    _previous = 0;
    _dc = 0;
    _envelope = 0;
    _sum = 0;
    _binSamples = 0;
    level = 0;
    peakAcceleration = 0;
  }

  /// The upstream APIs do not expose ADC/DAC timestamps or frame IDs. The
  /// first arrival anchors an ESTIMATE; later blocks advance by sample count.
  /// A 120 ms mapping discrepancy or 180 ms arrival stall starts a new epoch.
  DriveBlock process(
    Uint8List bytes, {
    required int channels,
    required int arrivalMicros,
  }) {
    if (channels < 1 ||
        channels > 2 ||
        bytes.isEmpty ||
        bytes.length % (4 * channels) != 0 ||
        bytes.length ~/ (4 * channels) > 5760) {
      throw ArgumentError('Expected at most 120 ms of 48 kHz F32LE PCM');
    }
    final count = bytes.length ~/ (4 * channels);
    final predictedEnd =
        (_origin ?? arrivalMicros - count * 1000000 ~/ sampleRate) +
        ((frames + count) * 1000000 / sampleRate).round();
    clockErrorMs = (arrivalMicros - predictedEnd) / 1000;
    if (_origin != null &&
        (clockErrorMs.abs() > 120 || arrivalMicros - _lastArrival! > 180000)) {
      reset();
      ++resyncs;
    }
    if (_origin == null) {
      _origin = arrivalMicros - (count * 1000000 / sampleRate).round();
      epoch = _origin!;
    }
    _lastArrival = arrivalMicros;
    final firstBin = frames ~/ samplesPerStep;
    final result = <double>[];
    final data = ByteData.sublistView(bytes);
    // Validate before changing filter state, including samples that cancel
    // during channel conversion.
    for (var i = 0; i < bytes.length; i += 4) {
      if (!data.getFloat32(i, Endian.little).isFinite) {
        reset();
        throw ArgumentError('Non-finite PCM');
      }
    }
    for (var i = 0; i < count; ++i) {
      var mono = 0.0;
      for (var c = 0; c < channels; ++c) {
        final x = data.getFloat32((i * channels + c) * 4, Endian.little);
        if (x.abs() >= 1) ++clipped;
        mono += x.clamp(-1, 1) / channels;
      }
      _dc = mono - _previous + _dcPole * _dc;
      _previous = mono;
      _envelope = (1 - _envelopePole) * _dc.abs() + _envelopePole * _envelope;
      level = (_envelope * gain).clamp(0, 1);
      // Midpoint sample of the carrier, then average the full 3 ms bin.
      final a =
          6 * level * math.sin(2 * math.pi * 6 * (frames + .5) / sampleRate);
      _sum += a;
      ++frames;
      if (++_binSamples == samplesPerStep) {
        final mean = _sum / samplesPerStep;
        result.add(mean);
        peakAcceleration = math.max(peakAcceleration, mean.abs());
        _sum = 0;
        _binSamples = 0;
      }
    }
    return DriveBlock(
      epoch: epoch,
      startMicros: _origin! + firstBin * 3000,
      acceleration: Float64List.fromList(result),
    );
  }
}
