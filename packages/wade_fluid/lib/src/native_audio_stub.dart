import 'package:wade_fluid/src/model.dart';

class NativeAudio {
  new([String? path]) {
    throw UnsupportedError(
      'Native audio is currently available on Linux: $path',
    );
  }

  AudioDiagnostics get stats => throw UnsupportedError('Native audio');
  void attach({
    required int source,
    required int engineId,
    required double gain,
  }) {}
  void reset({required double gain, required bool enabled}) {}
  void stop() {}
  void dispose() {}
}
