import 'dart:developer';
import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';
import 'package:wade_fluid/src/model.dart';

final class AudioStats extends Struct implements AudioDiagnostics {
  @override
  @Uint64()
  external int epoch;
  @override
  @Uint64()
  external int frames;
  @override
  @Uint64()
  external int callbacks;
  @override
  @Uint64()
  external int resyncs;
  @override
  @Uint64()
  external int invalid;
  @override
  @Uint64()
  external int clipped;
  @override
  @Uint64()
  external int overwritten;
  @override
  @Int64()
  external int lastCallbackMicros;
  @override
  @Int64()
  external int originMicros;
  @override
  @Double()
  external double level;
  @override
  @Double()
  external double peak;
  @override
  @Double()
  external double maxProcessingMs;
  @override
  @Double()
  external double clockErrorMs;
  @override
  @Uint64()
  external int source;
}

/// One process-wide Linux native audio tap. Each Dart owner releases its own
/// scratch allocation; only the UI owner starts/stops the plugin session.
final class NativeAudio implements Finalizable {
  new([String? path])
    : library = DynamicLibrary.open(
        path ??
            File(Platform.resolvedExecutable).parent.uri
                .resolve('lib/libwade_audio.so')
                .toFilePath(),
      ) {
    _finalizer.attach(this, _stats.cast(), detach: this);
    if (library.lookupFunction<Uint32 Function(), int Function()>(
          'wade_audio_abi',
        )() !=
        1) {
      throw StateError('Unsupported native audio ABI');
    }
  }

  final DynamicLibrary library;
  final Pointer<AudioStats> _stats = calloc<AudioStats>();
  static final _finalizer = NativeFinalizer(calloc.nativeFree);
  bool _disposed = false;
  late final int Function() _now = library
      .lookupFunction<Int64 Function(), int Function()>('wade_audio_now');
  late final int Function(Pointer<Utf8>, int, int, double, int) _attach =
      library.lookupFunction<
        Int32 Function(Pointer<Utf8>, Int32, Int64, Double, Int64),
        int Function(Pointer<Utf8>, int, int, double, int)
      >('wade_audio_attach');
  late final void Function() stop = library
      .lookupFunction<Void Function(), void Function()>('wade_audio_stop');
  late final int Function(double, int) _reset = library
      .lookupFunction<Int32 Function(Double, Int32), int Function(double, int)>(
        'wade_audio_reset',
      );
  late final void Function(Pointer<AudioStats>) _readStats = library
      .lookupFunction<
        Void Function(Pointer<AudioStats>),
        void Function(Pointer<AudioStats>)
      >('wade_audio_stats');
  late final int Function(int, int, Pointer<Double>, Pointer<Int64>) sample =
      library.lookupFunction<
        Int32 Function(Int64, Uint32, Pointer<Double>, Pointer<Int64>),
        int Function(int, int, Pointer<Double>, Pointer<Int64>)
      >('wade_audio_sample');

  void attach({
    required int source,
    required int engineId,
    required double gain,
  }) {
    final plugin = File(Platform.resolvedExecutable).parent.uri.resolve(
      'lib/libflutter_${source == 1 ? 'recorder' : 'soloud'}_plugin.so',
    );
    final path = plugin.toFilePath().toNativeUtf8();
    try {
      // Midpoint calibration shares a clock with the fluid isolate. This does
      // not align with an audio device clock or remove device buffering.
      final before = Timeline.now;
      final native = _now();
      final after = Timeline.now;
      final result = _attach(
        path,
        source,
        engineId,
        gain,
        (before + after) ~/ 2 - native,
      );
      if (result != 0) throw StateError('Native audio hook failed ($result)');
    } finally {
      calloc.free(path);
    }
  }

  void reset({required double gain, required bool enabled}) {
    if (_reset(gain, enabled ? 1 : 0) != 0) {
      throw ArgumentError.value(gain, 'gain', 'Expected finite 1..10');
    }
  }

  /// Borrowed view, overwritten on the next read. Never retain across awaits.
  AudioDiagnostics get stats {
    _readStats(_stats);
    return _stats.ref;
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _finalizer.detach(this);
    calloc.free(_stats);
  }
}
