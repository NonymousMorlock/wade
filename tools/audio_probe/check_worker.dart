import 'dart:async';
import 'dart:convert';
import 'dart:developer';
import 'dart:io';
import 'dart:typed_data';

import 'package:wade_fluid/wade_fluid.dart';

void require(bool condition, String reason) {
  if (!condition) throw StateError(reason);
}

Future<void> main(List<String> arguments) async {
  final worker = FluidWorker();
  final errors = <Object>[];
  FluidSnapshot? latest;
  final sub = worker.snapshots.listen(
    (frame) => latest = frame,
    onError: errors.add,
  );
  Timer? producer;
  Timer? consumer;
  try {
    await worker.start(
      File('.local/fluid_probe/flutter/lib/libwade_fluid.so').absolute.path,
    );
    await worker.configure(const FluidSettings(drive: FluidDrive.audio));
    await worker.setRunning(running: true);
    consumer = Timer.periodic(
      const Duration(milliseconds: 20),
      (_) => worker.requestSnapshot(),
    );
    final base = Timeline.now - 36000;
    var packet = 0;
    var rejected = 0;
    void push() {
      final values = Float64List(12)..fillRange(0, 12, 3);
      if (!worker.pushDrive(
        DriveBlock(
          epoch: 1,
          startMicros: base + packet++ * 36000,
          acceleration: values,
        ),
      )) {
        ++rejected;
      }
      values.fillRange(0, 12, -6); // Mutation must not affect worker ownership.
    }

    push();
    producer = Timer.periodic(const Duration(milliseconds: 36), (_) => push());
    await Future<void>.delayed(const Duration(seconds: 3));
    require(latest != null && latest!.time > 0, 'No active audio-driven world');
    require(
      (latest!.driveAcceleration - 3).abs() < 1e-10,
      'Substep forcing missing, or caller mutation crossed the boundary',
    );
    require(rejected == 0, 'Steady producer lost $rejected packets');
    producer.cancel();
    producer = null;
    await Future<void>.delayed(const Duration(milliseconds: 350));
    require(
      latest!.driveAcceleration == 0,
      'Stale input was held instead of zero',
    );
    final missing = latest!.missingDriveSteps;
    await Future<void>.delayed(const Duration(milliseconds: 120));
    require(latest!.missingDriveSteps > missing, 'Underruns are not counted');
    if (arguments.contains('--forced-stall')) {
      final skippedBeforeStall = latest!.driveClockSkippedMicros;
      stdout.writeln('WADE_WORKER_STALL_READY');
      await Future<void>.delayed(const Duration(milliseconds: 600));
      require(
        latest!.driveClockResyncs > 0,
        'Worker chased stale time after a forced stall',
      );
      require(
        latest!.debtMs < 120,
        'Audio clock did not recover after forced stall',
      );
      require(
        latest!.driveClockSkippedMicros - skippedBeforeStall > 120000,
        'Forced rebase did not report skipped input time',
      );
    }
    var accepted = 0;
    final now = Timeline.now;
    for (var i = 0; i < 1000; ++i) {
      if (worker.pushDrive(
        DriveBlock(
          epoch: 2,
          startMicros: now + i * 36000,
          acceleration: Float64List(12),
        ),
      )) {
        ++accepted;
      }
    }
    // One 12-step packet in flight + 48 coalesced steps. No await permits
    // acknowledgements to alter this population while the flood is submitted.
    require(accepted == 5, 'Drive demand is not bounded: accepted=$accepted');
    await worker.setRunning(running: false);
    final pausedStep = latest!.step;
    await Future<void>.delayed(const Duration(milliseconds: 200));
    require(latest!.step >= pausedStep, 'Invalid step counter');
    final frozen = latest!.step;
    await Future<void>.delayed(const Duration(milliseconds: 150));
    require(latest!.step == frozen, 'Pause advanced physical time');
    await worker.configure(const FluidSettings(drive: FluidDrive.audio));
    await Future<void>.delayed(const Duration(milliseconds: 100));
    require(
      latest!.step == 0 && latest!.driveAcceleration == 0,
      'Reset reused audio forcing or physical state',
    );
    require(latest!.driveClockSkippedMicros == 0, 'Reset kept skipped time');
    require(latest!.audioLookbehindMicros == 80000, 'Wrong default history');
    await worker.configure(
      const FluidSettings(
        drive: FluidDrive.audio,
        audioLookbehindMicros: 60000,
      ),
    );
    await Future<void>.delayed(const Duration(milliseconds: 100));
    require(latest!.audioLookbehindMicros == 60000, 'Ignored source history');
    await worker.configure(const FluidSettings(drive: FluidDrive.audio));
    await Future<void>.delayed(const Duration(milliseconds: 100));
    require(latest!.audioLookbehindMicros == 80000, 'Reused previous history');
    require(errors.isEmpty, 'Worker errors: $errors');
    stdout.writeln(
      jsonEncode({
        'passed': true,
        'steady_rejected': rejected,
        'flood_accepted_of_1000': accepted,
        'stall_acceleration_m_s2': 0,
        'ownership_pause_reset': true,
        'forced_stall_recovered': arguments.contains('--forced-stall'),
      }),
    );
  } finally {
    producer?.cancel();
    consumer?.cancel();
    await worker.close();
    await sub.cancel();
  }
}
