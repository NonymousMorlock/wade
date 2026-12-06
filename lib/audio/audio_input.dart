import 'dart:async';
import 'dart:convert';
import 'dart:developer';

import 'package:flutter/foundation.dart';
import 'package:flutter_recorder/flutter_recorder.dart' as recorder;
import 'package:flutter_soloud/flutter_soloud.dart' as player;
import 'package:wade/audio/pcm_shaker.dart';
import 'package:wade_fluid/wade_fluid.dart';

enum AudioSourceKind { synthetic, microphone, music }

/// Linux source ownership and timing estimates. PCM is consumed synchronously;
/// only the small owned acceleration block crosses into the fluid worker.
class AudioInput {
  new({required this.onDrive});

  final void Function(DriveBlock, void Function()) onDrive;
  final status = ValueNotifier<String>('Synthetic shaker');
  final shaker = PcmShaker();
  AudioSourceKind kind = AudioSourceKind.synthetic;
  final recorder.Recorder _recorder = recorder.Recorder.instance;
  final player.SoLoud _player = player.SoLoud.instance;
  StreamSubscription<dynamic>? _pcm;
  StreamSubscription<recorder.RecorderDeviceNotification>? _device;
  player.AudioSource? _sound;
  player.SoundHandle? _voice;
  Timer? _watchdog;
  bool _closed = false;
  bool _paused = false;
  bool _stalled = false;
  String _name = '';
  int _lastArrival = 0;
  int _lastReport = 0;
  int _callbacks = 0;
  int _dropped = 0;
  double _maxProcessingMs = 0;
  final _processing = <double>[];
  final _intervals = <double>[];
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
    if (!kIsWeb && defaultTargetPlatform == TargetPlatform.linux) await stop();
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
      _pcm = _recorder.uint8ListStream.listen(
        (data) => _receive(data.rawData, 1),
        onError: _error,
        onDone: () => _interrupted('Microphone stream ended'),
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
    _pcm = _player
        .startMixerOutputStream(
          // 128 ms ring; 512 stereo F32 frames per notification (10.67 ms).
          bufferSizeBytes: 49152,
        )
        .listen(
          (data) => _receive(data, 2),
          onError: _error,
          onDone: () => _interrupted('Playback capture ended'),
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
    _lastArrival = Timeline.now;
    _lastReport = _lastArrival;
    _watchdog = Timer.periodic(const Duration(milliseconds: 250), (_) {
      if (_paused || _closed) return;
      if (Timeline.now - _lastArrival > 180000) {
        if (!_stalled) {
          shaker.reset();
          ++shaker.resyncs;
        }
        _stalled = true;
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

  void _receive(Uint8List bytes, int channels) {
    if (_closed || _paused || kind == AudioSourceKind.synthetic) return;
    final now = Timeline.now;
    try {
      final block = shaker.process(
        bytes,
        channels: channels,
        arrivalMicros: now,
      );
      if (_callbacks > 0 && _intervals.length < 1200) {
        _intervals.add((now - _lastArrival) / 1000);
      }
      _lastArrival = now;
      _stalled = false;
      ++_callbacks;
      onDrive(block, () => _dropped += block.acceleration.length);
      final elapsed = (Timeline.now - now) / 1000;
      if (_processing.length < 1200) _processing.add(elapsed);
      if (elapsed > _maxProcessingMs) _maxProcessingMs = elapsed;
    } on Object catch (error) {
      _error(error);
    }
  }

  void _error(Object error) => _interrupted('Audio input failed: $error');

  void _interrupted(String message) {
    if (_closed || kind == AudioSourceKind.synthetic) return;
    setPaused(paused: true);
    status.value = '$message · shaker off';
  }

  void _report() {
    if (_closed || _paused || _stalled) return;
    status.value =
        '$_name · 48 kHz PCM · '
        'level ${(shaker.level * 100).round()}% · '
        '${shaker.frames} frames · ${shaker.resyncs} resyncs · '
        '$_dropped dropped drive steps'
        '${shaker.clipped > 0 ? ' · ${shaker.clipped} clipped samples' : ''}';
    final now = Timeline.now;
    if (now - _lastReport < 2000000) return;
    if (const bool.fromEnvironment('WADE_MEASURE')) {
      double p95(List<double> values) {
        if (values.isEmpty) return 0;
        final sorted = [...values]..sort();
        return sorted[((sorted.length - 1) * .95).ceil()];
      }

      final measurement = {
        'session': _session,
        'source': kind.name,
        'micros': now,
        'frames': shaker.frames,
        'callbacks': _callbacks,
        'resyncs': shaker.resyncs,
        'dropped_drive_steps': _dropped,
        'clipped_samples': shaker.clipped,
        'level': shaker.level,
        'peak_acceleration_m_s2': shaker.peakAcceleration,
        'clock_error_ms': shaker.clockErrorMs,
        'processing_p95_ms': p95(_processing),
        'processing_max_ms': _maxProcessingMs,
        'arrival_interval_p95_ms': p95(_intervals),
      };
      debugPrint('WADE_AUDIO ${jsonEncode(measurement)}');
    }
    _lastReport = now;
    _processing.clear();
    _intervals.clear();
  }

  void setGain(double value) {
    shaker.gain = value;
    shaker.reset();
  }

  void setPaused({required bool paused}) {
    if (_closed || kind == AudioSourceKind.synthetic || paused == _paused) {
      return;
    }
    _paused = paused;
    shaker.reset();
    if (_voice != null && _player.getIsValidVoiceHandle(_voice!)) {
      _player.setPause(_voice!, paused);
    }
    if (kind == AudioSourceKind.microphone && _recorder.isInitialized) {
      if (paused) {
        _recorder
          ..stopStreamingData()
          ..stop();
      } else {
        _recorder
          ..startStreamingData()
          ..start();
      }
    }
    _lastArrival = Timeline.now;
    status.value = paused ? '$_name · paused' : '$_name · waiting for PCM';
  }

  /// Restart capture and DSP, so queued pre-seek PCM cannot be relabelled
  /// with the new playhead's sample clock.
  Future<void> seek(Duration position) async {
    if (_voice == null || _sound == null) return;
    _player.stopMixerOutputStream();
    await _pcm?.cancel();
    if (!_player.getIsValidVoiceHandle(_voice!)) {
      _voice = _player.play(_sound!, paused: true);
    }
    _player.seek(
      _voice!,
      position < _player.getLength(_sound!) ? position : Duration.zero,
    );
    shaker.reset();
    _startMixerStream();
    _lastArrival = Timeline.now;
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
    if (_player.isInitialized) _player.stopMixerOutputStream();
    await _pcm?.cancel();
    _pcm = null;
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
    _stalled = false;
    _callbacks = 0;
    _dropped = 0;
    _maxProcessingMs = 0;
    _processing.clear();
    _intervals.clear();
    ++_session;
    if (!_closed) status.value = 'Synthetic shaker';
  }

  Future<void> close() async {
    _closed = true;
    await _opening?.future;
    await stop();
    status.dispose();
  }
}
