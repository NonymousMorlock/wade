// Opt-in trial entry point; ordinary app entry points keep the 30 Hz worker.
import 'dart:io';

import 'package:wade/app/app.dart';
import 'package:wade/audio/audio_input.dart';
import 'package:wade/bootstrap.dart';
import 'package:wade_fluid/wade_fluid.dart';

// The Linux runner forwards these arguments, allowing the same AOT build to
// compare modes without rebuilding between trials. Defines remain defaults.
Future<void> main(List<String> arguments) async {
  int setting(String name, int fallback) {
    final values = arguments.where((arg) => arg.startsWith('--$name='));
    return values.isEmpty ? fallback : int.parse(values.single.split('=').last);
  }

  if (arguments.any(
    (arg) =>
        arg != '--covered-catch-up' &&
        arg != '--stall-trial' &&
        arg != '--cluster-trial' &&
        arg != '--trial-loopback' &&
        !arg.startsWith('--trial-music=') &&
        ![
          'steps',
          'lookbehind-us',
          'execution',
        ].any((name) => arg.startsWith('--$name=')),
  )) {
    throw ArgumentError(
      'Expected --steps=0..12, --lookbehind-us=0..768000, --execution=0..2, '
      'optional --covered-catch-up, --stall-trial or --cluster-trial, '
      '--trial-music=PATH or --trial-loopback',
    );
  }
  final steps = setting(
    'steps',
    const int.fromEnvironment('WADE_BATCH_STEPS', defaultValue: 2),
  );
  final lookbehind = setting(
    'lookbehind-us',
    const int.fromEnvironment('WADE_AUDIO_LOOKBEHIND_US', defaultValue: 60000),
  );
  final execution = setting(
    'execution',
    const int.fromEnvironment('WADE_EXECUTION'),
  );
  final cluster = arguments.contains('--cluster-trial');
  final isolated = arguments.contains('--stall-trial');
  if (cluster && isolated) {
    throw ArgumentError('Choose one stall trial');
  }
  if (steps < 0 ||
      steps > 12 ||
      lookbehind < 0 ||
      lookbehind > 768000 ||
      execution < 0 ||
      execution > 2) {
    throw ArgumentError('Invalid scheduling probe arguments');
  }
  final music = arguments.where((arg) => arg.startsWith('--trial-music='));
  final loopback = arguments.contains('--trial-loopback');
  if (music.length > 1 || (music.isNotEmpty && loopback)) {
    throw ArgumentError('Choose one trial audio source');
  }
  final initialAudio = loopback
      ? (kind: AudioSourceKind.microphone, selection: 'Wade PCM capture')
      : music.isNotEmpty
      ? (
          kind: AudioSourceKind.music,
          selection: music.single.substring('--trial-music='.length),
        )
      : null;
  await bootstrap(
    () => App(
      initialAudio: initialAudio,
      worker: FluidWorker(
        coveredAudioCatchUp: arguments.contains('--covered-catch-up'),
        addWakeDelaysToWait: cluster,
        nativeAudioWakeDelays: cluster
            ? const {101: 138000, 105: 138000, 251: 138000, 254: 213000}
            : isolated
            ? const {101: 138000, 176: 213000, 251: 300000}
            : const {},
        tracePath: Platform.environment['WADE_WORKER_TRACE'],
        stepsPerBatch: steps == 0 ? null : steps,
        audioLookbehindMicros: lookbehind,
        execution: FluidExecution.values[execution],
      ),
    ),
  );
}
