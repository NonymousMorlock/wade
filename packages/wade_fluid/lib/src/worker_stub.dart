import 'package:wade_fluid/src/drive.dart';
import 'package:wade_fluid/src/model.dart';

class FluidWorker {
  new({
    this.stepsPerBatch,
    this.tracePath,
    this.coveredAudioCatchUp = false,
    this.nativeAudioWakeDelays = const {},
    this.addWakeDelaysToWait = false,
    int? audioLookbehindMicros,
    this.execution = FluidExecution.isolate,
  }) : audioLookbehindMicros =
           audioLookbehindMicros ?? FluidSettings.defaultAudioLookbehindMicros;

  final int? stepsPerBatch;

  /// Optional exclusive output file for Linux batch timing diagnostics.
  final String? tracePath;
  final bool coveredAudioCatchUp;
  final Map<int, int> nativeAudioWakeDelays;

  /// Add probe delays to the ordinary timer wait, preserving inherited debt.
  final bool addWakeDelaysToWait;
  final int audioLookbehindMicros;
  final FluidExecution execution;

  Stream<FluidSnapshot> get snapshots => const Stream.empty();
  Future<void> start([String? path]) => Future.error(
    UnsupportedError('The fluid prototype currently runs on Linux.'),
  );
  Future<void> configure(FluidSettings settings) async {}
  Future<void> setRunning({required bool running}) async {}
  bool pushDrive(DriveBlock block) => false;
  void requestSnapshot() {}
  Future<void> close() async {}
}
