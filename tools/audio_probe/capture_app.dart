// Run only with the named isolated loopback source described in README.md.
import 'dart:async';
import 'dart:convert';
import 'dart:developer';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/widgets.dart';
import 'package:flutter_recorder/flutter_recorder.dart' as rec;
import 'package:flutter_soloud/flutter_soloud.dart' as play;

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(
    const Directionality(
      textDirection: TextDirection.ltr,
      child: Center(child: Text('Wade PCM continuity probe')),
    ),
  );
  const root = String.fromEnvironment('WADE_AUDIO_PROBE');
  if (root.isEmpty) {
    throw ArgumentError('WADE_AUDIO_PROBE directory is required');
  }
  final recorder = rec.Recorder.instance;
  final player = play.SoLoud.instance;
  final microphone = BytesBuilder();
  final mixer = BytesBuilder();
  final arrivals = <Map<String, int>>[];
  StreamSubscription<rec.AudioDataContainer>? input;
  StreamSubscription<Uint8List>? output;
  try {
    final devices = recorder.listCaptureDevices();
    final device = devices.singleWhere((d) => d.name == 'Wade PCM capture');
    await recorder.init(
      deviceID: device.id,
      format: rec.PCMFormat.f32le,
      sampleRate: 48000,
    );
    recorder.start();
    // Fail before streaming/saving samples unless the capture is routed to
    // our fixture source. No default-microphone fallback is accepted here.
    final sources = jsonDecode(
      (await Process.run('pactl', ['-f', 'json', 'list', 'sources'])).stdout
          as String,
    ) as List;
    final expected = (sources.singleWhere(
      (dynamic s) => (s as Map<String, dynamic>)['name'] == 'wade_capture',
    ) as Map)['index'];
    final outputs = jsonDecode(
      (await Process.run('pactl', [
            '-f',
            'json',
            'list',
            'source-outputs',
          ])).stdout
          as String,
    ) as List;
    final own = outputs
        .where(
          (dynamic o) =>
              (((o as Map<String, dynamic>)['properties']
                              as Map<String, dynamic>)['application.name']
                          as String? ??
                      '')
                  .contains('[wade]'),
        )
        .toList();
    if (own.length != 1 || (own.single as Map)['source'] != expected) {
      throw StateError('Isolated source route not established: $own');
    }
    void append(BytesBuilder buffer, Uint8List bytes, int source) {
      if (buffer.length + bytes.length > 48000 * 8 * 16) {
        throw StateError('Capture exceeded the fixed test buffer limit');
      }
      arrivals.add({
        'source': source,
        'micros': Timeline.now,
        'bytes': bytes.length,
        'offset': buffer.length,
      });
      buffer.add(bytes);
    }

    input = recorder.uint8ListStream.listen(
      (data) => append(microphone, data.rawData, 1),
    );
    recorder.startStreamingData();
    await player.init(sampleRate: 48000, bufferSize: 512);
    final sound = await player.loadFile(
      '$root/fixture.wav',
      mode: play.LoadMode.disk,
    );
    output = player
        .startMixerOutputStream(bufferSizeBytes: 49152)
        .listen((data) => append(mixer, data, 2));
    final begin = Timeline.now;
    player.play(sound);
    await Future<void>.delayed(const Duration(seconds: 13));
    player.stopMixerOutputStream();
    recorder.stopStreamingData();
    await input.cancel();
    input = null;
    await output.cancel();
    output = null;
    File('$root/microphone.f32le').writeAsBytesSync(microphone.takeBytes());
    File('$root/mixer.f32le').writeAsBytesSync(mixer.takeBytes());
    File('$root/capture.json').writeAsStringSync(
      jsonEncode({
        'play_requested_micros': begin,
        'sample_rate': 48000,
        'capture_channels': 1,
        'mixer_channels': 2,
        'hardware_output_latency_us': player
            .getHardwareOutputLatency()
            .inMicroseconds,
        'arrivals': arrivals,
        'capture_route': own.single,
      }),
    );
    stdout.writeln('WADE_CAPTURE_COMPLETE');
  } finally {
    if (recorder.isInitialized) recorder.deinit();
    if (player.isInitialized) await player.deinitAsync();
    await input?.cancel();
    await output?.cancel();
  }
  exit(0);
}
