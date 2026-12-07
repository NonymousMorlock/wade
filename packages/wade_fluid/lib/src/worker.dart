import 'dart:async';
import 'dart:developer';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:wade_fluid/src/bindings.dart';
import 'package:wade_fluid/src/drive.dart';
import 'package:wade_fluid/src/model.dart';
import 'package:wade_fluid/src/native_audio.dart';

/// Owns one isolate, one native world, and at most one snapshot request.
class FluidWorker {
  new({
    this.stepsPerBatch,
    this.tracePath,
    this.coveredAudioCatchUp = false,
    this.nativeAudioWakeDelays = const {},
    this.addWakeDelaysToWait = false,
    int? audioLookbehindMicros,
    this.execution = FluidExecution.isolate,
  }) : _lookbehindOverride = audioLookbehindMicros;

  /// Null retains the 30 Hz cadence (100 substeps per nine deadlines).
  /// An explicit 1–12 steps selects a uniform batch; physics stays at 3 ms.
  final int? stepsPerBatch;

  /// Optional exclusive output file for Linux batch timing diagnostics.
  final String? tracePath;

  /// Allow fully covered native audio batches up to 250 ms late in one epoch.
  final bool coveredAudioCatchUp;

  /// Probe only. Delay the first wake for each one-based physical batch
  /// by the given microseconds from its scheduled start, once per world.
  final Map<int, int> nativeAudioWakeDelays;

  /// Add probe delays to the ordinary timer wait, preserving inherited debt.
  final bool addWakeDelaysToWait;
  final int? _lookbehindOverride;

  /// Default for an unconfigured world. An explicit probe setting applies
  /// across all sources for the lifetime of this worker.
  int get audioLookbehindMicros =>
      _lookbehindOverride ?? FluidSettings.defaultAudioLookbehindMicros;
  final FluidExecution execution;
  final _events = StreamController<FluidSnapshot>.broadcast(sync: true);
  final _port = ReceivePort();
  final _ready = Completer<void>();
  final _commands = <int, Completer<void>>{};
  Isolate? _isolate;
  SendPort? _worker;
  int _serial = 0;
  int _generation = 0;
  bool _pending = false;
  bool _closed = false;
  bool _drivePending = false;
  DriveBlock? _queuedDrive;

  Stream<FluidSnapshot> get snapshots => _events.stream;

  Future<void> start([String? libraryPath]) async {
    final steps = stepsPerBatch;
    if ((steps != null && (steps < 1 || steps > 12)) ||
        nativeAudioWakeDelays.entries.any((e) => e.key < 1 || e.value <= 0) ||
        audioLookbehindMicros < 0 ||
        audioLookbehindMicros > 768000) {
      throw ArgumentError('Invalid fluid worker timing');
    }
    if (!Platform.isLinux) {
      throw UnsupportedError('The fluid prototype currently runs on Linux.');
    }
    final path =
        libraryPath ??
        File(Platform.resolvedExecutable).parent.uri
            .resolve('lib/libwade_fluid.so')
            .toFilePath();
    _port.listen(_receive);
    _isolate = await Isolate.spawn(
      _entry,
      [
        path,
        _port.sendPort,
        stepsPerBatch ?? 0,
        audioLookbehindMicros,
        execution.index,
        tracePath ?? '',
        coveredAudioCatchUp,
        Map<int, int>.of(nativeAudioWakeDelays),
        addWakeDelaysToWait,
      ],
      onError: _port.sendPort,
      onExit: _port.sendPort,
      debugName: 'fluid solver',
    );
    if (_closed) {
      _isolate?.kill();
      throw StateError('Fluid worker closed during startup');
    }
    await _ready.future;
  }

  void _receive(dynamic message) {
    if (message is SendPort) {
      _worker = message;
      _ready.complete();
    } else if (message is List && message.first == 'ack') {
      _commands.remove(message[1])?.complete();
    } else if (message is List && message.first == 'driveAck') {
      _drivePending = false;
      final queued = _queuedDrive;
      _queuedDrive = null;
      if (queued != null && !_closed) _sendDrive(queued);
    } else if (message is List && message.first == 'frame') {
      _pending = false;
      if (_closed || message[1] != _generation) return;
      final bytes = (message[2] as TransferableTypedData).materialize();
      _events.add(
        FluidSnapshot(
          particles: bytes.asByteData(),
          step: message[3] as int,
          time: message[4] as double,
          settling: message[5] as bool,
          energy: message[6] as double,
          compression: message[7] as double,
          debtMs: message[8] as double,
          workMs: message[9] as double,
          copyMs: message[10] as double,
          sampleMicros: message[11] as int,
          sentMicros: message[12] as int,
          receivedMicros: Timeline.now,
          driveAcceleration: message[13] as double,
          missingDriveSteps: message[14] as int,
          driveTimeMicros: message[15] as int,
          driveClockResyncs: message[16] as int,
          driveClockSkippedMicros: message[31] as int,
          coveredAudioCatchUp: coveredAudioCatchUp,
          retainedLateBatches: message[30] as int,
          driveCallbackMicros: message[17] as int,
          driveSourceFrame: message[18] as int,
          driveEpoch: message[19] as int,
          workerWorkMicros: message[20] as int,
          workerBatches: message[21] as int,
          workerWorstWorkMicros: message[22] as int,
          workerWorstDebtMicros: message[23] as int,
          workerWorstWakeMicros: message[24] as int,
          workQuantumMicros: message[25] as int,
          audioLookbehindMicros: message[26] as int,
          execution: execution,
          workerCallerChanges: message[27] as int,
          workerExecutionChanges: message[28] as int,
          workerExecutionTid: message[29] as int,
        ),
      );
    } else if (!_closed) {
      final error = StateError('Fluid worker stopped: $message');
      if (!_ready.isCompleted) _ready.completeError(error);
      for (final command in _commands.values) {
        command.completeError(error);
      }
      _commands.clear();
      _events.addError(error);
    }
  }

  Future<void> _command(String name, [List<double>? settings]) {
    if (_closed || _worker == null) {
      return Future.error(StateError('Fluid worker is unavailable'));
    }
    if (_commands.isNotEmpty) {
      return Future.error(
        StateError('A fluid control command is still pending'),
      );
    }
    final id = ++_serial;
    final done = Completer<void>();
    _commands[id] = done;
    _worker!.send([name, id, settings]);
    return done.future;
  }

  Future<void> configure(FluidSettings settings) async {
    final lookbehind = _lookbehindOverride ?? settings.audioLookbehindMicros;
    if (lookbehind < 0 || lookbehind > 768000) {
      throw RangeError.range(lookbehind, 0, 768000, 'audioLookbehindMicros');
    }
    ++_generation;
    _queuedDrive = null;
    await _command('reset', [...settings.values, lookbehind.toDouble()]);
  }

  Future<void> setRunning({required bool running}) =>
      _command(running ? 'resume' : 'pause');

  /// One packet in flight plus at most 144 ms coalesced locally. Faster audio
  /// callbacks must not lose every other block while native stepping is busy.
  bool pushDrive(DriveBlock block) {
    if (_closed || _worker == null) return false;
    if (block.acceleration.isEmpty) return true;
    if (block.acceleration.length > 48 ||
        block.acceleration.any((a) => !a.isFinite || a.abs() > 6)) {
      throw ArgumentError('Invalid drive block');
    }
    if (_drivePending) {
      final queued = _queuedDrive;
      if (queued == null) {
        _queuedDrive = DriveBlock(
          epoch: block.epoch,
          startMicros: block.startMicros,
          acceleration: Float64List.fromList(block.acceleration),
        );
      } else {
        if (queued.epoch != block.epoch ||
            queued.startMicros + queued.acceleration.length * 3000 !=
                block.startMicros ||
            queued.acceleration.length + block.acceleration.length > 48) {
          return false;
        }
        _queuedDrive = DriveBlock(
          epoch: queued.epoch,
          startMicros: queued.startMicros,
          acceleration: Float64List.fromList([
            ...queued.acceleration,
            ...block.acceleration,
          ]),
        );
      }
    } else {
      _sendDrive(block);
    }
    return true;
  }

  void _sendDrive(DriveBlock block) {
    _drivePending = true;
    _worker!.send([
      'drive',
      _generation,
      block.epoch,
      block.startMicros,
      Float64List.fromList(block.acceleration),
    ]);
  }

  void requestSnapshot() {
    if (_closed || _pending || _worker == null) return;
    _pending = true;
    _worker!.send(['frame', _generation]);
  }

  Future<void> close() async {
    if (_closed) return;
    try {
      if (_commands.isNotEmpty) {
        await Future.wait(_commands.values.map((command) => command.future));
      }
      if (_worker != null) {
        await _command('close').timeout(const Duration(seconds: 5));
      }
    } finally {
      _closed = true;
      _port.close();
      _isolate?.kill();
      _isolate = null;
      await _events.close();
    }
  }
}

// All FFI, allocations, stepping and explicit destruction happen here.
void _entry(List<Object> arguments) {
  final output = arguments[1] as SendPort;
  final batchSteps = arguments[2] as int;
  final quantumMicros = batchSteps == 0 ? 33333 : batchSteps * 3000;
  var lookbehindMicros = arguments[3] as int;
  final port = ReceivePort();
  final binding = Bindings(arguments[0] as String);
  final engine = _Engine(binding, FluidExecution.values[arguments[4] as int]);
  final path = arguments[5] as String;
  final catchUp = arguments[6] as bool;
  final wakeDelays = arguments[7] as Map<int, int>;
  final additive = arguments[8] as bool;
  final trace = path.isEmpty
      ? null
      : _BatchTrace(path, inputs: catchUp || wakeDelays.isNotEmpty);
  var lastDelayedFrame = 0;
  final drive = DriveBuffer();
  NativeAudio? nativeAudio;
  var audio = false;
  var useNativeAudio = false;
  var nativeMissing = 0;
  var driveCallbackMicros = 0;
  var driveSourceFrame = 0;
  var driveEpoch = 0;
  var generation = 0;
  var driveAcceleration = 0.0;
  var driveTimeMicros = 0;
  var driveClockResyncs = 0;
  var driveClockSkippedMicros = 0;
  var retainedLateBatches = 0;
  var running = false;
  var alive = true;
  var frame = 0;
  var baseline = 0;
  var sampleMicros = Timeline.now;
  var debtMs = 0.0;
  var workMs = 0.0;
  var copyMs = 0.0;
  var totalWorkMicros = 0;
  var worstWorkMicros = 0;
  var worstDebtMicros = 0;
  var worstWakeMicros = 0;
  Timer? timer;

  int elapsed(int batches) => batchSteps == 0
      ? (batches * 1000000 / 30).round()
      : batches * quantumMicros;

  void schedule() {
    final begin = baseline + elapsed(frame);
    final deadline = baseline + elapsed(frame + 1);
    final armed = Timeline.now;
    final next = frame + 1;
    final injection = useNativeAudio && lastDelayedFrame != next
        ? wakeDelays[next] ?? 0
        : 0;
    final wait = begin - armed;
    final delay = Duration(
      microseconds: additive
          ? wait.clamp(0, quantumMicros + 1) + injection
          : (wait + injection).clamp(0, quantumMicros + 1 + injection),
    );
    timer = Timer(delay, () {
      if (!alive || !running) return;
      final woke = Timeline.now;
      final wakeMicros = (woke - begin).clamp(0, 1 << 62);
      if (wakeMicros > worstWakeMicros) worstWakeMicros = wakeMicros;
      try {
        if (injection > 0) lastDelayedFrame = next;
        final before = Timeline.now;
        final target = batchSteps == 0 ? (next * 100) ~/ 9 : next * batchSteps;
        final previous = batchSteps == 0
            ? (frame * 100) ~/ 9
            : frame * batchSteps;
        final count = target - previous;
        final request = baseline + previous * 3000 - lookbehindMicros;
        final late = audio && wakeMicros > 120000;
        final priorEpoch = driveEpoch;
        var missing = -1;
        if (useNativeAudio &&
            (!late || (catchUp && wakeMicros <= 250000 && priorEpoch != 0))) {
          missing = nativeAudio!.sample(
            request,
            count,
            engine.drive,
            engine.driveMetadata,
          );
          if (missing < 0) throw StateError('Native audio sampling failed');
        }
        // The native tap clears its entire history on an epoch change. Both
        // coverage and epoch come from the same locked read as the forces.
        if (late && (missing != 0 || engine.driveMetadata[3] != priorEpoch)) {
          final rebased = Timeline.now;
          trace?.record(
            generation,
            frame,
            0,
            begin,
            deadline,
            armed,
            woke,
            rebased,
            rebased,
            rebased,
            rebased,
            injection: injection,
            request: request,
            priorEpoch: priorEpoch,
            missing: missing,
            metadata: missing < 0 ? null : engine.driveMetadata,
          );
          baseline = rebased - elapsed(frame);
          driveClockSkippedMicros += rebased - begin;
          ++driveClockResyncs;
          schedule();
          return;
        }
        frame = next;
        if (useNativeAudio) {
          nativeMissing += missing;
          driveAcceleration = engine.drive[target - previous - 1];
          driveTimeMicros = engine.driveMetadata[0];
          driveCallbackMicros = engine.driveMetadata[1];
          driveSourceFrame = engine.driveMetadata[2];
          driveEpoch = engine.driveMetadata[3];
        } else if (audio) {
          for (var i = 0; i < target - previous; ++i) {
            // Lookbehind absorbs block delivery; uncovered input is neutral,
            // never a stale sample hold. This is separate from batch size.
            engine.drive[i] = drive.mean(
              baseline + (previous + i) * 3000 - lookbehindMicros,
            );
          }
          driveAcceleration = engine.drive[target - previous - 1];
          driveTimeMicros = drive.lastCovered
              ? baseline + (target - 1) * 3000 - lookbehindMicros + 1500
              : 0;
        }
        final advanceStart = trace == null ? 0 : Timeline.now;
        engine.advance(target - previous, audio: audio, timing: trace?.native);
        final copyStart = Timeline.now;
        engine.copy();
        sampleMicros = Timeline.now;
        copyMs = (sampleMicros - copyStart) / 1000;
        workMs = (sampleMicros - before) / 1000;
        final workMicros = sampleMicros - before;
        if (late) ++retainedLateBatches;
        final debtMicros = (sampleMicros - deadline).clamp(0, 1 << 62);
        totalWorkMicros += workMicros;
        if (workMicros > worstWorkMicros) worstWorkMicros = workMicros;
        if (debtMicros > worstDebtMicros) worstDebtMicros = debtMicros;
        debtMs = debtMicros / 1000;
        trace?.record(
          generation,
          frame,
          target - previous,
          begin,
          deadline,
          armed,
          woke,
          before,
          advanceStart,
          copyStart,
          sampleMicros,
          injection: injection,
          request: request,
          priorEpoch: priorEpoch,
          missing: missing,
          metadata: useNativeAudio ? engine.driveMetadata : null,
          drive: useNativeAudio ? engine.drive : null,
        );
        schedule();
      } on Object catch (error, stack) {
        running = false;
        output.send(['error', '$error', '$stack']);
      }
    });
  }

  port.listen((dynamic raw) {
    final message = raw as List;
    final command = message[0];
    final id = message[1];
    try {
      if (command == 'drive') {
        if (id == generation && audio && !useNativeAudio && running) {
          drive.add(
            DriveBlock(
              epoch: message[2] as int,
              startMicros: message[3] as int,
              acceleration: message[4] as Float64List,
            ),
          );
        }
        output.send(['driveAck']);
        return;
      }
      if (command == 'frame') {
        if (engine.handle == nullptr) {
          throw StateError('Configure the fluid before requesting a snapshot');
        }
        final info = engine.info.ref;
        final sendStart = trace == null ? 0 : Timeline.now;
        output.send([
          'frame',
          id,
          TransferableTypedData.fromList([engine.bytes]),
          info.step,
          info.time,
          info.settling != 0,
          info.energy,
          info.compression,
          debtMs,
          workMs,
          copyMs,
          sampleMicros,
          Timeline.now,
          driveAcceleration,
          if (useNativeAudio) nativeMissing else drive.missingSteps,
          driveTimeMicros,
          driveClockResyncs,
          driveCallbackMicros,
          driveSourceFrame,
          driveEpoch,
          totalWorkMicros,
          frame,
          worstWorkMicros,
          worstDebtMicros,
          worstWakeMicros,
          quantumMicros,
          lookbehindMicros,
          engine.threadStats[1],
          engine.threadStats[2],
          engine.threadStats[4],
          retainedLateBatches,
          driveClockSkippedMicros,
        ]);
        if (trace != null) trace.transferMicros += Timeline.now - sendStart;
        return;
      }
      timer?.cancel();
      if (command == 'reset') {
        final settings = (message[2] as List).cast<double>();
        lookbehindMicros = settings[4].toInt();
        audio = settings[3] != 0;
        useNativeAudio = settings[3] == 2;
        if (useNativeAudio) {
          nativeAudio ??= NativeAudio(
            File(arguments[0] as String).parent.uri
                .resolve('libwade_audio.so')
                .toFilePath(),
          );
        }
        ++generation;
        lastDelayedFrame = 0;
        if (trace != null) trace.transferMicros = 0;
        nativeMissing = 0;
        driveCallbackMicros = driveSourceFrame = driveEpoch = 0;
        driveClockResyncs = 0;
        driveClockSkippedMicros = 0;
        retainedLateBatches = 0;
        drive.clear();
        driveAcceleration = 0;
        driveTimeMicros = 0;
        engine.reset(settings);
        frame = 0;
        totalWorkMicros = worstWorkMicros = worstDebtMicros = worstWakeMicros =
            0;
        workMs = copyMs = 0;
        engine.copy();
        sampleMicros = Timeline.now;
        debtMs = 0;
      } else if (command == 'resume') {
        running = true;
      } else if (command == 'pause') {
        running = false;
        drive.clear();
        driveAcceleration = 0;
        driveTimeMicros = 0;
        driveCallbackMicros = driveSourceFrame = driveEpoch = 0;
      } else if (command == 'close') {
        alive = false;
        running = false;
        engine.dispose();
        nativeAudio?.dispose();
        trace?.close();
        output.send(['ack', id]);
        port.close();
        return;
      }
      // Rebase after controls/pause, preserving physical time and step count.
      baseline = Timeline.now - elapsed(frame);
      if (running) schedule();
      output.send(['ack', id]);
    } on Object catch (error, stack) {
      running = false;
      output.send(['error', '$error', '$stack']);
    }
  });
  output.send(port.sendPort);
}

final class _Engine implements Finalizable {
  new(this.binding, this.execution)
    : _finalizer = NativeFinalizer(binding.destroyPointer) {
    _memoryFinalizer
      ..attach(this, info.cast(), detach: _infoToken)
      ..attach(this, buffer.cast(), detach: _bufferToken)
      ..attach(this, drive.cast(), detach: _driveToken);
    _memoryFinalizer.attach(this, driveMetadata.cast(), detach: _metadataToken);
    _memoryFinalizer.attach(this, threadStats.cast(), detach: _statsToken);
  }

  final Bindings binding;
  final FluidExecution execution;
  final NativeFinalizer _finalizer;
  static final _memoryFinalizer = NativeFinalizer(calloc.nativeFree);
  final _infoToken = Object();
  final _bufferToken = Object();
  final _driveToken = Object();
  final _metadataToken = Object();
  final _statsToken = Object();
  final Pointer<Uint64> threadStats = calloc<Uint64>(6);
  final Pointer<Double> drive = calloc<Double>(12);
  final Pointer<Int64> driveMetadata = calloc<Int64>(4);
  Pointer<Void> handle = nullptr;
  final Pointer<NativeSnapshot> info = calloc<NativeSnapshot>();
  final Pointer<Uint8> buffer = calloc<Uint8>(
    FluidSnapshot.count * FluidSnapshot.stride,
  );
  late final Uint8List bytes = buffer.asTypedList(
    FluidSnapshot.count * FluidSnapshot.stride,
  );

  void reset(List<double> settings) {
    _destroy();
    handle = binding.createExecution(
      settings[0],
      settings[1],
      settings[2],
      execution.index,
    );
    if (handle == nullptr) {
      throw StateError('Cannot create fluid world; check the native console');
    }
    _finalizer.attach(this, handle, detach: this);
  }

  void advance(int steps, {required bool audio, Pointer<Int64>? timing}) {
    final status = timing != null
        ? binding.advanceTimed(
            handle,
            steps,
            audio ? drive : nullptr,
            timing,
            4,
          )
        : audio
        ? binding.advanceDriven(handle, steps, drive)
        : binding.advance(handle, steps);
    if (status != 0) {
      throw StateError('Native fluid step failed; check the native console');
    }
  }

  void copy() {
    if (binding.snapshot(handle, info, buffer, FluidSnapshot.count) != 0 ||
        info.ref.count != FluidSnapshot.count ||
        info.ref.escaped != 0 ||
        binding.threadStats(handle, threadStats, 6) != 0) {
      throw StateError('Invalid native snapshot');
    }
  }

  void _destroy() {
    _finalizer.detach(this);
    binding.destroy(handle);
    handle = nullptr;
  }

  void dispose() {
    _destroy();
    _memoryFinalizer
      ..detach(_infoToken)
      ..detach(_bufferToken)
      ..detach(_driveToken)
      ..detach(_metadataToken)
      ..detach(_statsToken);
    calloc
      ..free(info)
      ..free(buffer)
      ..free(drive)
      ..free(driveMetadata)
      ..free(threadStats);
  }
}

// Store 32 events at a time (about one second at the retained cadence).
// Flush each rebase immediately. Slow file writes appear in the following
// event's inherited lateness. A forced exit can lose only the trailing block.
final class _BatchTrace implements Finalizable {
  factory(String path, {required bool inputs}) {
    final file = File(path)..createSync(exclusive: true);
    final stream = file.openSync(mode: FileMode.writeOnly);
    try {
      final inputColumns = inputs
          ? [
              'injection_us',
              'request_us',
              'prior_epoch',
              'missing',
              'epoch',
              'callback_us',
              for (var i = 0; i < 12; ++i) 'drive_bits_$i',
            ]
          : const <String>[];
      stream.writeStringSync(
        'generation,frame,steps,begin_us,deadline_us,armed_us,woke_us,'
        'before_us,advance_us,copy_us,done_us,solver_ns,solver_cpu_ns,'
        'release_ns,release_cpu_ns,transfer_us,previous_trace_us'
        "${inputColumns.isEmpty ? '' : ',${inputColumns.join(',')}'}\n",
      );
      return _BatchTrace._(stream, inputs);
    } on Object {
      stream.closeSync();
      rethrow;
    }
  }

  new _(this.stream, this.inputs) {
    _finalizer.attach(this, native.cast(), detach: this);
  }

  static final _finalizer = NativeFinalizer(calloc.nativeFree);
  final RandomAccessFile stream;
  final bool inputs;
  final Pointer<Int64> native = calloc<Int64>(4);
  final buffer = StringBuffer();
  int rows = 0;
  int transferMicros = 0;
  int previousTraceMicros = 0;

  void record(
    int generation,
    int frame,
    int steps,
    int begin,
    int deadline,
    int armed,
    int woke,
    int before,
    int advance,
    int copy,
    int done, {
    required int injection,
    required int request,
    required int priorEpoch,
    required int missing,
    required Pointer<Int64>? metadata,
    Pointer<Double>? drive,
  }) {
    final start = Timeline.now;
    buffer.writeln(
      [
        generation,
        frame,
        steps,
        begin,
        deadline,
        armed,
        woke,
        before,
        advance,
        copy,
        done,
        if (steps == 0) ...const [0, 0, 0, 0] else
          for (var i = 0; i < 4; i++) native[i],
        transferMicros,
        previousTraceMicros,
        if (inputs) ...[
          injection,
          request,
          priorEpoch,
          missing,
          metadata?[3] ?? 0,
          metadata?[1] ?? 0,
          for (var i = 0; i < 12; ++i)
            if (i < steps && drive != null) drive.cast<Int64>()[i] else 0,
        ],
      ].join(','),
    );
    transferMicros = 0;
    if (++rows == 32 || steps == 0) flush();
    previousTraceMicros = Timeline.now - start;
  }

  void flush() {
    stream.writeStringSync(buffer.toString());
    rows = 0;
    buffer.clear();
  }

  void close() {
    try {
      flush();
    } finally {
      _finalizer.detach(this);
      calloc.free(native);
      stream.closeSync();
    }
  }
}
