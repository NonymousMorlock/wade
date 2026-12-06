import 'dart:async';
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:wade/audio/audio_input.dart';
import 'package:wade_fluid/wade_fluid.dart';

void require(bool condition, String reason) {
  if (!condition) throw StateError(reason);
}

bool ownedClient(Map<String, Object?> client) {
  final properties = client['properties']! as Map<String, Object?>;
  return '${properties['application.process.id']}' == '$pid';
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  const root = String.fromEnvironment('WADE_AUDIO_PROBE');
  if (root.isEmpty) {
    throw ArgumentError('Set WADE_AUDIO_PROBE to the fixture directory');
  }
  final input = AudioInput();
  final tap = NativeAudio();
  runApp(
    MaterialApp(
      home: Scaffold(
        body: Center(
          child: ValueListenableBuilder<String>(
            valueListenable: input.status,
            builder: (_, value, _) => Text(value),
          ),
        ),
      ),
    ),
  );
  var code = 1;
  var inputClosed = false;
  try {
    await input.initialize();
    await input.startMusic('$root/fixture.wav');
    await Future<void>.delayed(const Duration(seconds: 3));
    final plugin = DynamicLibrary.open(
      File(Platform.resolvedExecutable).parent.uri
          .resolve('lib/libflutter_soloud_plugin.so')
          .toFilePath(),
    );
    final stop = plugin.lookupFunction<Void Function(), void Function()>(
      'stopMixerCapture',
    );
    final start = plugin
        .lookupFunction<
          Int32 Function(Int32, Int32, Int32, Int32, Int32, Int32),
          int Function(int, int, int, int, int, int)
        >('startMixerCapture');
    stop();
    final frames = tap.stats.frames;
    final epoch = tap.stats.epoch;
    final resyncs = tap.stats.resyncs;
    require(frames > 48000, 'Music did not deliver native PCM');
    await Future<void>.delayed(const Duration(milliseconds: 800));
    require(
      input.status.value.contains('no PCM'),
      'Watchdog missed PCM drought',
    );
    require(
      tap.stats.epoch == epoch && tap.stats.frames == frames,
      'Watchdog erased the timestamp/frame evidence during a drought',
    );
    require(start(0, 48000, 2, 49152, 4096, 0) == 0, 'Mixer restart rejected');
    await Future<void>.delayed(const Duration(milliseconds: 800));
    final recovered = tap.stats.resyncs;
    require(
      recovered == resyncs + 1 && tap.stats.epoch > epoch,
      'Returning native PCM did not count/rebase its gap',
    );
    require(
      !input.status.value.contains('no PCM') && tap.stats.frames > 0,
      'Input did not recover from drought',
    );

    final device = input.devices().firstWhere(
      (d) => d.name == 'Wade PCM capture',
    );
    await input.startMicrophone(deviceID: device.id);
    // Refuse to accept a fallback to any other capture route.
    Future<List<Map<String, Object?>>> pactl(String object) async {
      final result = await Process.run('pactl', ['-f', 'json', 'list', object]);
      require(result.exitCode == 0, 'pactl failed: ${result.stderr}');
      return (jsonDecode(result.stdout as String) as List<dynamic>)
          .cast<Map<String, Object?>>();
    }

    final sources = await pactl('sources');
    final outputs = await pactl('source-outputs');
    final clients = await pactl('clients');
    final source = sources.singleWhere((s) => s['name'] == 'wade_capture');
    final clientIds = clients
        .where(ownedClient)
        .map((c) => '${c['index']}')
        .toSet();
    require(
      outputs.any(
        (o) =>
            o['source'] == source['index'] &&
            clientIds.contains('${o['client']}'),
      ),
      'Wrong microphone route',
    );
    await Future<void>.delayed(const Duration(milliseconds: 200));
    require(tap.stats.frames > 0, 'Named microphone produced no PCM');
    input.setPaused(paused: true);
    await Future<void>.delayed(const Duration(milliseconds: 200));
    require(tap.stats.frames == 0, 'Paused microphone retained forcing');
    input.setPaused(paused: false);
    await Future<void>.delayed(const Duration(milliseconds: 200));
    require(tap.stats.frames > 0, 'Microphone did not resume');
    await input.close();
    inputClosed = true;
    final remaining = (await pactl('clients')).where(ownedClient).toList();
    require(remaining.isEmpty, 'Audio client survived disposal');
    final result = {
      'passed': true,
      'music_frames_before_gap': frames,
      'epoch_before_gap': epoch,
      'resyncs_before_gap': resyncs,
      'resyncs_after_gap': recovered,
      'gap_ms': 800,
      'watchdog_preserves_gap_evidence': true,
      'verified_named_microphone_route': true,
      'microphone_pause_resume': true,
      'dispose_releases_audio_clients': true,
    };
    File('$root/final-runtime-check.json').writeAsStringSync(
      '${const JsonEncoder.withIndent('  ').convert(result)}\n',
    );
    debugPrint('WADE_NATIVE_RUNTIME ${jsonEncode(result)}');
    code = 0;
  } on Object catch (error, stack) {
    debugPrint('WADE_NATIVE_RUNTIME_FAILED $error\n$stack');
  } finally {
    if (!inputClosed) await input.close();
    tap.dispose();
  }
  exit(code);
}
