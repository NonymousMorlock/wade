import 'dart:async';
import 'dart:convert';
import 'dart:developer';

import 'package:flutter/foundation.dart';
import 'package:flutter_recorder/flutter_recorder.dart' as recorder;
import 'package:flutter_soloud/flutter_soloud.dart' as player;
import 'package:wade/audio/pcm_shaker.dart';
import 'package:wade_fluid/wade_fluid.dart';

enum AudioSourceKind { synthetic, microphone, music }

/// Linux source ownership. Native plugin hooks process PCM and publish bounded
/// drive history directly to the solver. The UI polls only diagnostic counters.
class AudioInput {
  final status = ValueNotifier<String>('Synthetic shaker');
  // Retained as the deterministic reference and gain setting. Runtime DSP is
  // native; parity is checked against this implementation by the audio probe.
  final shaker = PcmShaker();
  NativeAudio? _native;
  NativeAudio get _tap => _native ??= NativeAudio();
  AudioSourceKind kind = AudioSourceKind.synthetic;
  final recorder.Recorder _recorder = recorder.Recorder.instance;
  final player.SoLoud _player = player.SoLoud.instance;
  StreamSubscription<recorder.RecorderDeviceNotification>? _device;
  player.AudioSource? _sound;
  player.SoundHandle? _voice;
  Timer? _watchdog;
  bool _closed = false;
  bool _paused = false;
  String _name = '';
  int _lastReport = 0;
  int _startedMicros = 0;
  int _session = 0;
  Completer<void>? _opening;

  Future<void> _open(Future<void> Function() action) async {
    if (_closed || _opening != null) {
      throw StateError('Audio input unavailable');
    }
    final done = Completer<void>();
    _opening = done;
    try {
      await action();
    } finally {
      _opening = null;
      done.complete();
    }
  }

  Future<void> startMicrophone({int deviceID = -1}) =>
      _open(() => _startMicrophone(deviceID: deviceID));

  Future<void> startMusic(String path) => _open(() => _startMusic(path));

  /// Hot restart destroys Dart state without disposing widgets. The native
  /// engines outlive that state, so explicitly release any previous session.
  Future<void> initialize() async {
    if (!kIsWeb && defaultTargetPlatform == TargetPlatform.linux) {
      await stop();
      _tap.stop();
    }
  }

  List<recorder.CaptureDevice> devices() => _recorder.listCaptureDevices();

  Future<void> _startMicrophone({int deviceID = -1}) async {
    await stop();
    _checkPlatform();
    kind = AudioSourceKind.microphone;
    _name = 'Microphone';
    try {
      await _recorder.init(
        deviceID: deviceID,
        format: recorder.PCMFormat.f32le,
        sampleRate: PcmShaker.sampleRate,
      );
      _checkPlatform();
      _tap.attach(
        source: 1,
        engineId: PlatformDispatcher.instance.engineId ?? -1,
        gain: shaker.gain,
      );
      _device = _recorder.deviceNotificationEvents.listen((event) {
        if (event == recorder.RecorderDeviceNotification.rerouted ||
            event == recorder.RecorderDeviceNotification.interruptionBegan ||
            (event == recorder.RecorderDeviceNotification.stopped &&
                !_paused &&
                !_recorder.isStarted)) {
          _interrupted('Microphone interrupted; restart input');
        }
      });
      _recorder
        ..startStreamingData()
        ..start();
      _watch();
    } on Object {
      await stop();
      rethrow;
    }
  }

  Future<void> _startMusic(String path) async {
    await stop();
    _checkPlatform();
    kind = AudioSourceKind.music;
    _name = path.split(RegExp(r'[/\\]')).last;
    try {
      await _player.init(sampleRate: PcmShaker.sampleRate, bufferSize: 512);
      _checkPlatform();
      _sound = await _player.loadFile(path, mode: player.LoadMode.disk);
      _checkPlatform();
      _startMixerStream();
      _voice = _player.play(_sound!);
      _watch();
    } on Object {
      await stop();
      rethrow;
    }
  }

  void _startMixerStream() {
    _tap.attach(
      source: 2,
      engineId: PlatformDispatcher.instance.engineId ?? -1,
      gain: shaker.gain,
    );
  }

  void _checkPlatform() {
    if (_closed) throw StateError('Audio input closed during startup');
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.linux) {
      throw UnsupportedError(
        'Audio input is currently verified on Linux only.',
      );
    }
  }

  void _watch() {
    _lastReport = Timeline.now;
    _startedMicros = _lastReport;
    _watchdog = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (_paused || _closed) return;
      final stats = _tap.stats;
      if (Timeline.now -
              (stats.lastCallbackMicros == 0
                  ? _startedMicros
                  : stats.lastCallbackMicros) >
          180000) {
        // History naturally expires to zero. Retain the last native timestamp
        // so the callback can count/rebase the gap when PCM returns.
        status.value = '$_name · no PCM · shaker off';
      }
      if (kind == AudioSourceKind.music &&
          _voice != null &&
          !_player.getIsValidVoiceHandle(_voice!)) {
        _interrupted('Track ended; choose Restart track');
        return;
      }
      _report();
    });
    status.value = '$_name · waiting for PCM';
  }

  void _interrupted(String message) {
    if (_closed || kind == AudioSourceKind.synthetic) return;
    setPaused(paused: true);
    status.value = '$message · shaker off';
  }

  void _report() {
    if (_closed || _paused) return;
    final stats = _tap.stats;
    if (stats.invalid > 0) {
      _interrupted('Invalid native PCM; restart input');
      return;
    }
    if (stats.lastCallbackMicros == 0 ||
        Timeline.now - stats.lastCallbackMicros > 180000) {
      return;
    }
    status.value =
        '$_name · 48 kHz PCM · '
        'level ${(stats.level * 100).round()}% · '
        '${stats.frames} frames · ${stats.resyncs} resyncs'
        '${stats.clipped > 0 ? ' · ${stats.clipped} clipped samples' : ''}';
    final now = Timeline.now;
    if (now - _lastReport < 2000000) return;
    if (const bool.fromEnvironment('WADE_MEASURE')) {
      final measurement = {
        'session': _session,
        'source': kind.name,
        'micros': now,
        'transport': 'native',
        'epoch': stats.epoch,
        'frames': stats.frames,
        if (kind == AudioSourceKind.music)
          'playhead_us': position.inMicroseconds,
        'callbacks': stats.callbacks,
        'resyncs': stats.resyncs,
        'invalid_packets': stats.invalid,
        'history_evictions': stats.overwritten,
        'clipped_samples': stats.clipped,
        'level': stats.level,
        'peak_acceleration_m_s2': stats.peak,
        'clock_error_ms': stats.clockErrorMs,
        'native_processing_max_ms': stats.maxProcessingMs,
        'last_native_callback_micros': stats.lastCallbackMicros,
      };
      debugPrint('WADE_AUDIO ${jsonEncode(measurement)}');
    }
    _lastReport = now;
  }

  void setGain(double value) {
    shaker.gain = value;
    _native?.reset(gain: value, enabled: !_paused);
  }

  void setPaused({required bool paused}) {
    if (_closed || kind == AudioSourceKind.synthetic || paused == _paused) {
      return;
    }
    _paused = paused;
    _tap.reset(gain: shaker.gain, enabled: !paused);
    if (_voice != null && _player.getIsValidVoiceHandle(_voice!)) {
      _player.setPause(_voice!, paused);
    }
    if (kind == AudioSourceKind.microphone && _recorder.isInitialized) {
      if (paused) {
        _recorder
          ..stop()
          ..stopStreamingData();
      } else {
        _recorder
          ..startStreamingData()
          ..start();
      }
    }
    status.value = paused ? '$_name · paused' : '$_name · waiting for PCM';
    _startedMicros = Timeline.now;
  }

  /// Restart capture and DSP, so queued pre-seek PCM cannot be relabelled
  /// with the new playhead's sample clock.
  Future<void> seek(Duration position) async {
    if (_voice == null || _sound == null) return;
    _native?.stop();
    if (!_player.getIsValidVoiceHandle(_voice!)) {
      _voice = _player.play(_sound!, paused: true);
    }
    _player.seek(
      _voice!,
      position < _player.getLength(_sound!) ? position : Duration.zero,
    );
    _startMixerStream();
    _tap.reset(gain: shaker.gain, enabled: !_paused);
  }

  Duration get position =>
      _voice == null || !_player.getIsValidVoiceHandle(_voice!)
      ? Duration.zero
      : _player.getPosition(_voice!);

  Future<void> stop() async {
    kind = AudioSourceKind.synthetic;
    _watchdog?.cancel();
    _watchdog = null;
    await _device?.cancel();
    _device = null;
    if (_recorder.isInitialized) _recorder.deinit();
    _native?.stop();
    if (_voice != null && _player.isInitialized) await _player.stop(_voice!);
    _voice = null;
    if (_sound != null && _player.isInitialized) {
      await _player.disposeSource(_sound!);
    }
    _sound = null;
    // isInitialized includes Dart callback/loader state and becomes false on
    // hot restart even while the old native engine is still playing.
    await _player.deinitAsync();
    shaker
      ..reset()
      ..clipped = 0
      ..resyncs = 0;
    _paused = false;
    ++_session;
    if (!_closed) status.value = 'Synthetic shaker';
  }

  Future<void> close() async {
    _closed = true;
    await _opening?.future;
    await stop();
    _native?.dispose();
    _native = null;
    status.dispose();
  }
}
