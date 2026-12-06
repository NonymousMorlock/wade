import 'package:wade_fluid/src/drive.dart';
import 'package:wade_fluid/src/model.dart';

class FluidWorker {
  new({this.stepsPerBatch, this.audioLookbehindMicros = 80000});

  final int? stepsPerBatch;
  final int audioLookbehindMicros;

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
