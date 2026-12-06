// Opt-in trial entry point; ordinary app entry points keep the 30 Hz worker.
import 'package:wade/app/app.dart';
import 'package:wade/bootstrap.dart';
import 'package:wade_fluid/wade_fluid.dart';

Future<void> main() async {
  await bootstrap(
    () => App(
      worker: FluidWorker(
        stepsPerBatch: const int.fromEnvironment(
          'WADE_BATCH_STEPS',
          defaultValue: 2,
        ),
        audioLookbehindMicros: const int.fromEnvironment(
          'WADE_AUDIO_LOOKBEHIND_US',
          defaultValue: 60000,
        ),
      ),
    ),
  );
}
