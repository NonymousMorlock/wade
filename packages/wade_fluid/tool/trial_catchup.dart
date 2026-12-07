// Exercise the ordinary worker and native DSOs with repeatable 48 kHz PCM.
import 'dart:async';
import 'dart:convert';
import 'dart:developer';
import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';
import 'package:wade_fluid/src/native_audio.dart';
import 'package:wade_fluid/wade_fluid.dart' hide NativeAudio;

Future<void> main(List<String> args) async {
  if (args.length != 3 || !{'reset', 'covered', 'expiry'}.contains(args[2])) {
    throw ArgumentError(
      'Expected NEW_DIRECTORY LIB_DIRECTORY reset|covered|expiry',
    );
  }
  final root = Directory(args[0]);
  if (root.existsSync()) throw StateError('Trial directory exists');
  root.createSync(recursive: true);
  final lib = Directory(args[1]).absolute.path;
  final expiry = args[2] == 'expiry';
  final worker = FluidWorker(
    audioLookbehindMicros: expiry ? 620000 : 80000,
    coveredAudioCatchUp: args[2] != 'reset',
    tracePath: '${root.path}/batches.csv',
    nativeAudioWakeDelays: expiry
        ? const {101: 165000}
        : const {
            101: 138000,
            176: 213000,
            251: 300000,
            326: 180000,
            401: 180000,
          },
  );
  final tap = NativeAudio('$lib/libwade_audio.so');
  final packet = calloc<Float>(480);
  for (var i = 0; i < 480; ++i) {
    packet[i] = i % 48 < 24 ? 0.125 : -0.125;
  }
  final feed = tap.library
      .lookupFunction<
        Int32 Function(Pointer<Float>, Uint32, Uint32, Int64),
        int Function(Pointer<Float>, int, int, int)
      >('wade_audio_probe');
  final epochs = <int, int>{};
  var origin = 0;
  var delivered = 0;
  void newEpoch(int start) {
    tap.reset(gain: 4, enabled: true);
    origin = start;
    delivered = start;
    epochs[tap.stats.epoch] = start;
  }

  void produce() {
    final now = Timeline.now;
    while (delivered + 10000 <= now) {
      delivered += 10000;
      if (feed(packet, 480, 1, delivered) != 0) {
        throw StateError('Probe PCM rejected');
      }
    }
  }

  final frames = File('${root.path}/frames.csv').openWrite()
    ..writeln(
      'frame,step,energy,compression,drive,missing,resyncs,retained,skipped_us',
    );
  final particles = File('${root.path}/particles.bin').openWrite();
  final done = Completer<void>();
  var lastFrame = 0;
  final sub = worker.snapshots.listen(
    (s) {
      if (s.workerBatches <= lastFrame) return;
      lastFrame = s.workerBatches;
      particles.add(
        s.particles.buffer.asUint8List(
          s.particles.offsetInBytes,
          s.particles.lengthInBytes,
        ),
      );
      frames.writeln(
        [
          lastFrame,
          s.step,
          s.energy,
          s.compression,
          s.driveAcceleration,
          s.missingDriveSteps,
          s.driveClockResyncs,
          s.retainedLateBatches,
          s.driveClockSkippedMicros,
        ].join(','),
      );
      if (lastFrame == 325 || lastFrame == 400) {
        // The next wake is delayed. Refill the new epoch before that wake.
        // At 326 only a suffix is covered. At 401 the whole request is covered
        // by the new epoch, which must still force a rebase.
        final request = s.driveTimeMicros + 1500;
        newEpoch(request + (lastFrame == 325 ? 9000 : -90000));
        produce();
      }
      if (lastFrame >= (expiry ? 120 : 430) && !done.isCompleted) {
        done.complete();
      }
    },
    onError: (Object e, StackTrace st) {
      if (!done.isCompleted) done.completeError(e, st);
    },
  );
  Timer? pulse;
  try {
    await worker.start('$lib/libwade_fluid.so');
    // The explicit worker timing must take precedence over a source default.
    await worker.configure(
      const FluidSettings(
        drive: FluidDrive.nativeAudio,
        audioLookbehindMicros: 60000,
      ),
    );
    newEpoch(Timeline.now - (expiry ? 900000 : 300000));
    produce();
    pulse = Timer.periodic(const Duration(milliseconds: 5), (_) {
      produce();
      worker.requestSnapshot();
    });
    await worker.setRunning(running: true);
    await done.future.timeout(const Duration(seconds: 60));
    await worker.setRunning(running: false);
    File('${root.path}/epochs.json').writeAsStringSync(
      jsonEncode({
        'policy': args[2],
        'origins_us': epochs.map((k, v) => MapEntry('$k', v)),
        'packet_frames': 480,
        'last_delivery_us': delivered,
        'source_origin_us': origin,
      }),
    );
  } finally {
    pulse?.cancel();
    await worker.close();
    await sub.cancel();
    await frames.close();
    await particles.close();
    tap
      ..stop()
      ..dispose();
    calloc.free(packet);
  }
}
