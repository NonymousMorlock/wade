// Run at the repository root: dart run tools/fluid_probe/check_worker.dart
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:wade_fluid/wade_fluid.dart';

void require(bool condition, String reason) {
  if (!condition) throw StateError(reason);
}

Future<void> main(List<String> args) async {
  final path = File(
    args.isEmpty
        ? '.local/fluid_probe/flutter/lib/libwade_fluid.so'
        : args.first,
  ).absolute.path;
  var frames = 0;
  const cases = [
    (null, FluidExecution.isolate),
    (1, FluidExecution.isolate),
    (2, FluidExecution.isolate),
    (12, FluidExecution.isolate),
    (null, FluidExecution.nativeThread),
    (5, FluidExecution.nativeThread),
    (5, FluidExecution.nativeThreadRetained),
  ];
  for (final (batchSteps, execution) in cases) {
    // Optional second argument captures the exact-cadence direct lifecycle,
    // including the partial block that is flushed by a clean worker close.
    final trace =
        args.length == 2 &&
            batchSteps == null &&
            execution == FluidExecution.isolate
        ? File(args[1])
        : null;
    final worker = FluidWorker(
      stepsPerBatch: batchSteps,
      execution: execution,
      tracePath: trace?.path,
    );
    var finalBatch = 0;
    final received = <FluidSnapshot>[];
    final errors = <Object>[];
    final sub = worker.snapshots.listen(received.add, onError: errors.add);
    try {
      await worker.start(path);
      await worker.configure(const FluidSettings());
      await worker.setRunning(running: true);
      Future<FluidSnapshot> pull() async {
        final before = received.length;
        worker.requestSnapshot();
        final deadline = DateTime.now().add(const Duration(seconds: 3));
        while (received.length == before && DateTime.now().isBefore(deadline)) {
          await Future<void>.delayed(const Duration(milliseconds: 5));
        }
        require(errors.isEmpty, 'Worker errors: $errors');
        require(received.length > before, 'Snapshot timed out');
        return received.last;
      }

      var live = await pull();
      final settleDeadline = DateTime.now().add(const Duration(seconds: 15));
      while (live.time <= 0 && DateTime.now().isBefore(settleDeadline)) {
        await Future<void>.delayed(const Duration(milliseconds: 50));
        live = await pull();
      }
      require(live.time > 0, 'Common settling did not finish');
      require(
        (live.time - (live.step * .003 - 1.5)).abs() < 1e-12,
        'Batching changed the physical timestep',
      );
      require(
        (batchSteps == null
                ? (live.workerBatches * 100) ~/ 9 == live.step
                : live.workerBatches * batchSteps == live.step) &&
            live.workerWorkMicros > 0 &&
            live.workerWorstWorkMicros > 0 &&
            live.workQuantumMicros ==
                (batchSteps == null ? 33333 : batchSteps * 3000),
        'Worker accounting omitted physical steps between snapshots',
      );
      require(live.particles.lengthInBytes == 18700, 'Incorrect record size');
      require(
        live.execution == execution && live.workerExecutionTid > 0,
        'Missing native execution identity',
      );
      if (execution != FluidExecution.isolate) {
        require(
          live.workerExecutionChanges == 0,
          'Native solver moved away from its owner thread',
        );
      }
      final ids = <int>{};
      for (var i = 0; i < FluidSnapshot.count; i++) {
        final offset = i * FluidSnapshot.stride;
        ids.add(live.particles.getUint32(offset + 16, Endian.host));
        for (var axis = 0; axis < 4; axis++) {
          require(
            live.particles.getFloat32(offset + axis * 4, Endian.host).isFinite,
            'Nonfinite particle',
          );
        }
      }
      require(
        ids.length == FluidSnapshot.count &&
            ids.every((id) => id < FluidSnapshot.count),
        'Particle IDs are not unique',
      );
      // Flooding demand must still produce only one response.
      final before = received.length;
      for (var i = 0; i < 1000; i++) {
        worker.requestSnapshot();
      }
      await Future<void>.delayed(const Duration(milliseconds: 250));
      require(received.length == before + 1, 'Snapshot queue is not bounded');
      await worker.setRunning(running: false);
      final paused = await pull();
      await Future<void>.delayed(const Duration(milliseconds: 200));
      require(
        (await pull()).step == paused.step,
        'Pause advanced physical time',
      );
      // A held packet remains unchanged across subsequent native steps/reset.
      final retained = live.particles.getFloat32(0, Endian.host);
      await worker.configure(
        const FluidSettings(viscosity: .01, acceleration: 0),
      );
      final reset = await pull();
      require(
        reset.step == 0 && reset.time == -1.5,
        'Reset did not recreate world',
      );
      require(
        reset.workerWorkMicros == 0 && reset.workerBatches == 0,
        'Reset retained worker accounting from the previous world',
      );
      require(
        live.particles.getFloat32(0, Endian.host) == retained,
        'Native writes modified an owned Dart snapshot',
      );
      await worker.setRunning(running: true);
      await Future<void>.delayed(const Duration(milliseconds: 150));
      final resumed = await pull();
      require(
        resumed.step > 0 && resumed.step < 100,
        'Resume accumulated pause debt',
      );
      if (trace != null) {
        await worker.setRunning(running: false);
        finalBatch = (await pull()).workerBatches;
      }
      frames += received.length;
    } finally {
      await worker.close();
      await sub.cancel();
    }
    if (trace != null) {
      final rows = (await trace.readAsLines())
          .skip(1)
          .map((line) => line.split(','));
      require(
        rows.first.first == '1' && rows.last.first == '2',
        'Missing trace generation',
      );
      require(
        int.parse(rows.last[1]) == finalBatch && finalBatch > 0,
        'Lost final trace block',
      );
      final size = await trace.length();
      final duplicate = FluidWorker(tracePath: trace.path);
      var refused = false;
      try {
        await duplicate.start(path);
      } on Object catch (error) {
        if (error is! StateError || !error.toString().contains('File exists')) {
          rethrow;
        }
        refused = true;
      } finally {
        await duplicate.close();
      }
      require(
        refused && await trace.length() == size,
        'Existing trace was overwritten',
      );
    }
    require(errors.isEmpty, 'Unexpected shutdown errors: $errors');
  }
  stdout.writeln(
    jsonEncode({'passed': true, 'cycles': cases.length, 'snapshots': frames}),
  );
}
