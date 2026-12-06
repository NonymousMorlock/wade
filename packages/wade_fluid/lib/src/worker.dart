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
      [path, _port.sendPort],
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
          driveCallbackMicros: message[17] as int,
          driveSourceFrame: message[18] as int,
          driveEpoch: message[19] as int,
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
    ++_generation;
    _queuedDrive = null;
    await _command('reset', settings.values);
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
  final port = ReceivePort();
  final binding = Bindings(arguments[0] as String);
  final engine = _Engine(binding);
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
  var running = false;
  var alive = true;
  var frame = 0;
  var baseline = 0;
  var sampleMicros = Timeline.now;
  var debtMs = 0.0;
  var workMs = 0.0;
  var copyMs = 0.0;
  Timer? timer;

  void schedule() {
    final deadline = baseline + ((frame + 1) * 1000000 / 30).round();
    final begin = baseline + (frame * 1000000 / 30).round();
    final delay = Duration(
      microseconds: (begin - Timeline.now).clamp(0, 33334),
    );
    timer = Timer(delay, () {
      if (!alive || !running) return;
      if (audio && Timeline.now - begin > 120000) {
        // Preserve every physical substep, but stop chasing stale wall-clock
        // input after overload. Report this explicit clock discontinuity;
        // lost wall time is not simulated or hidden as catch-up.
        baseline = Timeline.now - (frame * 1000000 / 30).round();
        ++driveClockResyncs;
        schedule();
        return;
      }
      try {
        final before = Timeline.now;
        ++frame;
        // Integer substeps, alternating 11/11/11/11/11/11/11/11/12.
        final target = (frame * 100) ~/ 9;
        final previous = ((frame - 1) * 100) ~/ 9;
        if (useNativeAudio) {
          final missing = nativeAudio!.sample(
            baseline + previous * 3000 - 80000,
            target - previous,
            engine.drive,
            engine.driveMetadata,
          );
          if (missing < 0) throw StateError('Native audio sampling failed');
          nativeMissing += missing;
          driveAcceleration = engine.drive[target - previous - 1];
          driveTimeMicros = engine.driveMetadata[0];
          driveCallbackMicros = engine.driveMetadata[1];
          driveSourceFrame = engine.driveMetadata[2];
          driveEpoch = engine.driveMetadata[3];
        } else if (audio) {
          for (var i = 0; i < target - previous; ++i) {
            // Fixed 80 ms lookbehind absorbs block delivery and one worker
            // quantum. A miss is neutral forcing, never stale sample hold.
            engine.drive[i] = drive.mean(
              baseline + (previous + i) * 3000 - 80000,
            );
          }
          driveAcceleration = engine.drive[target - previous - 1];
          driveTimeMicros = drive.lastCovered
              ? baseline + (target - 1) * 3000 - 80000 + 1500
              : 0;
        }
        engine.advance(target - previous, audio: audio);
        final copyStart = Timeline.now;
        engine.copy();
        sampleMicros = Timeline.now;
        copyMs = (sampleMicros - copyStart) / 1000;
        workMs = (sampleMicros - before) / 1000;
        debtMs = ((sampleMicros - deadline) / 1000).clamp(0, double.infinity);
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
        ]);
        return;
      }
      timer?.cancel();
      if (command == 'reset') {
        final settings = (message[2] as List).cast<double>();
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
        nativeMissing = 0;
        driveCallbackMicros = driveSourceFrame = driveEpoch = 0;
        driveClockResyncs = 0;
        drive.clear();
        driveAcceleration = 0;
        driveTimeMicros = 0;
        engine.reset(settings);
        frame = 0;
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
        output.send(['ack', id]);
        port.close();
        return;
      }
      // Rebase after controls/pause, preserving physical time and step count.
      baseline = Timeline.now - (frame * 1000000 / 30).round();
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
  new(this.binding) : _finalizer = NativeFinalizer(binding.destroyPointer) {
    _memoryFinalizer
      ..attach(this, info.cast(), detach: _infoToken)
      ..attach(this, buffer.cast(), detach: _bufferToken)
      ..attach(this, drive.cast(), detach: _driveToken);
    _memoryFinalizer.attach(this, driveMetadata.cast(), detach: _metadataToken);
  }

  final Bindings binding;
  final NativeFinalizer _finalizer;
  static final _memoryFinalizer = NativeFinalizer(calloc.nativeFree);
  final _infoToken = Object();
  final _bufferToken = Object();
  final _driveToken = Object();
  final _metadataToken = Object();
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
    handle = binding.create(settings[0], settings[1], settings[2]);
    if (handle == nullptr) {
      throw StateError('Cannot create fluid world; check the native console');
    }
    _finalizer.attach(this, handle, detach: this);
  }

  void advance(int steps, {required bool audio}) {
    if ((audio
            ? binding.advanceDriven(handle, steps, drive)
            : binding.advance(handle, steps)) !=
        0) {
      throw StateError('Native fluid step failed; check the native console');
    }
  }

  void copy() {
    if (binding.snapshot(handle, info, buffer, FluidSnapshot.count) != 0 ||
        info.ref.count != FluidSnapshot.count ||
        info.ref.escaped != 0) {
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
      ..detach(_metadataToken);
    calloc
      ..free(info)
      ..free(buffer)
      ..free(drive)
      ..free(driveMetadata);
  }
}
