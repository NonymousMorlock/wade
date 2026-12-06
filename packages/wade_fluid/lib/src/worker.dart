import 'dart:async';
import 'dart:developer';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:wade_fluid/src/bindings.dart';
import 'package:wade_fluid/src/model.dart';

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
    await _command('reset', settings.values);
  }

  Future<void> setRunning({required bool running}) =>
      _command(running ? 'resume' : 'pause');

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
    timer = Timer(
      Duration(microseconds: (begin - Timeline.now).clamp(0, 33334)),
      () {
        if (!alive || !running) return;
        try {
          final before = Timeline.now;
          ++frame;
          // Integer substeps, alternating 11/11/11/11/11/11/11/11/12.
          final target = (frame * 100) ~/ 9;
          final previous = ((frame - 1) * 100) ~/ 9;
          engine.advance(target - previous);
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
      },
    );
  }

  port.listen((dynamic raw) {
    final message = raw as List;
    final command = message[0];
    final id = message[1];
    try {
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
        ]);
        return;
      }
      timer?.cancel();
      if (command == 'reset') {
        engine.reset((message[2] as List).cast<double>());
        frame = 0;
        engine.copy();
        sampleMicros = Timeline.now;
        debtMs = 0;
      } else if (command == 'resume') {
        running = true;
      } else if (command == 'pause') {
        running = false;
      } else if (command == 'close') {
        alive = false;
        running = false;
        engine.dispose();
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
      ..attach(this, buffer.cast(), detach: _bufferToken);
  }

  final Bindings binding;
  final NativeFinalizer _finalizer;
  static final _memoryFinalizer = NativeFinalizer(calloc.nativeFree);
  final _infoToken = Object();
  final _bufferToken = Object();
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

  void advance(int steps) {
    if (binding.advance(handle, steps) != 0) {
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
      ..detach(_bufferToken);
    calloc
      ..free(info)
      ..free(buffer);
  }
}
