import 'dart:typed_data';

/// Owned substep means, each covering [startMicros] + i * 3000 us.
class DriveBlock {
  const new({
    required this.epoch,
    required this.startMicros,
    required this.acceleration,
  });

  final int epoch;
  final int startMicros;
  final Float64List acceleration;
}

/// A bounded timeline. Missing/stale input supplies zero, never a held sample.
class DriveBuffer {
  static const capacity = 256;
  final _times = Int64List(capacity);
  final _values = Float64List(capacity);
  int _write = 0;
  int _count = 0;
  int? _epoch;
  int? _end;
  int missingSteps = 0;
  bool lastCovered = false;

  void clear() {
    _write = 0;
    _count = 0;
    _epoch = null;
    _end = null;
    missingSteps = 0;
    lastCovered = false;
  }

  void add(DriveBlock block) {
    if (block.acceleration.isEmpty ||
        block.acceleration.length > 48 ||
        block.acceleration.any((a) => !a.isFinite || a.abs() > 6)) {
      throw ArgumentError('Invalid acceleration block');
    }
    if (_epoch != block.epoch) {
      final missing = missingSteps;
      clear();
      missingSteps = missing;
    }
    _epoch = block.epoch;
    if (_end != null && block.startMicros < _end!) {
      throw ArgumentError('Overlapping or reordered acceleration block');
    }
    for (var i = 0; i < block.acceleration.length; ++i) {
      _times[_write] = block.startMicros + i * 3000;
      _values[_write] = block.acceleration[i];
      _write = (_write + 1) % capacity;
      _count = (_count + 1).clamp(0, capacity);
    }
    _end = block.startMicros + block.acceleration.length * 3000;
  }

  /// Integrate the overlap of source bins with one solver substep. Uncovered
  /// portions contribute zero, so a partially missing step never extrapolates.
  double mean(int startMicros) {
    var integral = 0.0;
    var covered = 0;
    for (var n = 0; n < _count; ++n) {
      final i = (_write - 1 - n) % capacity;
      final time = _times[i];
      if (time + 3000 <= startMicros) break;
      final left = time > startMicros ? time : startMicros;
      final right = time + 3000 < startMicros + 3000
          ? time + 3000
          : startMicros + 3000;
      if (right > left) {
        integral += _values[i] * (right - left);
        covered += right - left;
      }
    }
    lastCovered = covered == 3000;
    if (!lastCovered) ++missingSteps;
    return integral / 3000;
  }
}
