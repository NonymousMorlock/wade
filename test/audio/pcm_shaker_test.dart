import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:wade/audio/pcm_shaker.dart';
import 'package:wade_fluid/wade_fluid.dart';

Uint8List pcm(
  int first,
  int count, {
  int channels = 1,
  double amplitude = .2,
  bool opposite = false,
}) {
  final bytes = Uint8List(count * channels * 4);
  final view = ByteData.sublistView(bytes);
  for (var i = 0; i < count; ++i) {
    final x = amplitude * math.sin(2 * math.pi * 440 * (first + i) / 48000);
    for (var c = 0; c < channels; ++c) {
      view.setFloat32(
        (i * channels + c) * 4,
        opposite && c == 1 ? -x : x,
        Endian.little,
      );
    }
  }
  return bytes;
}

void main() {
  test(
    'sample counts, phase and bin means are independent of PCM chunking',
    () {
      List<double> run(int chunk) {
        final shaker = PcmShaker();
        final result = <double>[];
        for (var offset = 0; offset < 48000;) {
          final count = math.min(chunk, 48000 - offset);
          final block = shaker.process(
            pcm(offset, count),
            channels: 1,
            arrivalMicros:
                1000000 + ((offset + count) * 1000000 / 48000).round(),
          );
          expect(block.startMicros, 1000000 + result.length * 3000);
          result.addAll(block.acceleration);
          offset += count;
        }
        expect(shaker.frames, 48000);
        expect(shaker.resyncs, 0);
        expect(result.length, 333);
        expect(result.every((a) => a.isFinite && a.abs() <= 6), isTrue);
        return result;
      }

      expect(run(2048), run(511));
      final data = run(5760);
      expect(data, run(144));
      expect(data.map((a) => a.abs()).reduce(math.max), greaterThan(2));
    },
  );

  test('silence and opposing stereo channels remove excitation', () {
    for (final opposite in [true, false]) {
      final shaker = PcmShaker();
      final block = shaker.process(
        pcm(
          0,
          2048,
          channels: 2,
          opposite: opposite,
          amplitude: opposite ? .5 : 0,
        ),
        channels: 2,
        arrivalMicros: 1000000,
      );
      expect(block.acceleration.every((a) => a == 0), isTrue);
    }
  });

  test('stalls reset the sample clock and reject corrupt or excessive PCM', () {
    final shaker = PcmShaker();
    final first = shaker.process(
      pcm(0, 2048),
      channels: 1,
      arrivalMicros: 1000000,
    );
    final next = shaker.process(
      pcm(2048, 2048),
      channels: 1,
      arrivalMicros: 1500000,
    );
    expect(next.epoch, isNot(first.epoch));
    expect(shaker.frames, 2048);
    expect(shaker.resyncs, 1);
    expect(
      () => shaker.process(Uint8List(3), channels: 1, arrivalMicros: 1600000),
      throwsArgumentError,
    );
    expect(
      () => shaker.process(pcm(0, 5761), channels: 1, arrivalMicros: 1600000),
      throwsArgumentError,
    );
    final nan = Uint8List(4);
    ByteData.sublistView(nan).setFloat32(0, double.nan, Endian.little);
    expect(
      () => shaker.process(nan, channels: 1, arrivalMicros: 1600000),
      throwsArgumentError,
    );
    expect(shaker.frames, 0);
  });

  test('gain bounds, clipping and silence decay keep forcing finite', () {
    expect(() => PcmShaker(gain: double.nan), throwsArgumentError);
    expect(() => PcmShaker(gain: 11), throwsArgumentError);
    final shaker = PcmShaker(gain: 10);
    var peak = 0.0;
    for (var i = 0; i < 10; ++i) {
      final block = shaker.process(
        pcm(i * 4800, 4800, amplitude: 2),
        channels: 1,
        arrivalMicros: 1000000 + (i + 1) * 100000,
      );
      for (final a in block.acceleration) {
        expect(a.isFinite && a.abs() <= 6, isTrue);
        peak = math.max(peak, a.abs());
      }
    }
    expect(peak, greaterThan(5.9));
    expect(shaker.clipped, greaterThan(0));
    for (var i = 0; i < 10; ++i) {
      shaker.process(
        pcm(0, 4800, amplitude: 0),
        channels: 1,
        arrivalMicros: 2100000 + i * 100000,
      );
    }
    expect(shaker.level, lessThan(.0001));
  });

  test('drive timeline integrates offsets and silences missing portions', () {
    final buffer = DriveBuffer()
      ..add(
        DriveBlock(
          epoch: 1,
          startMicros: 1000,
          acceleration: Float64List.fromList([3, -3]),
        ),
      );
    expect(buffer.mean(1000), 3);
    expect(buffer.mean(2500), 0);
    expect(buffer.mean(5500), -1.5);
    expect(buffer.mean(10000), 0);
    expect(buffer.missingSteps, 2);
    buffer.add(
      DriveBlock(
        epoch: 2,
        startMicros: 10000,
        acceleration: Float64List.fromList([6]),
      ),
    );
    expect(buffer.mean(1000), 0);
    expect(buffer.mean(10000), 6);
    expect(
      () => buffer.add(
        DriveBlock(
          epoch: 2,
          startMicros: 10001,
          acceleration: Float64List.fromList([3]),
        ),
      ),
      throwsArgumentError,
    );
    expect(
      () => buffer.add(
        DriveBlock(
          epoch: 2,
          startMicros: 13000,
          acceleration: Float64List.fromList([double.nan]),
        ),
      ),
      throwsArgumentError,
    );
  });

  test('drive storage evicts old values and retains no more than 768 ms', () {
    final buffer = DriveBuffer();
    for (var i = 0; i < 1000; ++i) {
      buffer.add(
        DriveBlock(
          epoch: 1,
          startMicros: i * 3000,
          acceleration: Float64List.fromList([3]),
        ),
      );
    }
    expect(buffer.mean(0), 0);
    expect(buffer.mean(2997000), 3);
    buffer.clear();
    expect(buffer.mean(2997000), 0);
  });
}
