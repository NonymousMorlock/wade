import 'dart:async';

import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:wade_fluid/wade_fluid.dart';

class ExperimentState {
  const new({
    this.settings = const FluidSettings(),
    this.running = false,
    this.busy = true,
    this.error,
  });

  final FluidSettings settings;
  final bool running;
  final bool busy;
  final String? error;
}

/// Controls cross the isolate boundary. Particle packets bypass BLoC state.
class ExperimentCubit extends Cubit<ExperimentState> {
  new({required void Function(FluidSnapshot?) onSnapshot, FluidWorker? worker})
    : _worker = worker ?? FluidWorker(),
      _onSnapshot = onSnapshot,
      super(const ExperimentState()) {
    _subscription = _worker.snapshots.listen(
      onSnapshot,
      onError: (Object error, StackTrace stack) => _fail(error),
    );
  }

  final FluidWorker _worker;
  late final StreamSubscription<FluidSnapshot> _subscription;
  final void Function(FluidSnapshot?) _onSnapshot;
  bool _ready = false;

  Future<void> initialize() async {
    try {
      await _worker.start();
      await _worker.configure(state.settings);
      await _worker.setRunning(running: true);
      _ready = true;
      if (!isClosed) {
        emit(
          ExperimentState(settings: state.settings, running: true, busy: false),
        );
      }
    } on Object catch (error) {
      _fail(error);
    }
  }

  void pushDrive(DriveBlock block, void Function() onRejected) {
    if (!_ready || !_worker.pushDrive(block)) onRejected();
  }

  void requestSnapshot() {
    if (_ready && !state.busy && state.error == null) _worker.requestSnapshot();
  }

  Future<void> toggle() async {
    if (state.busy || state.error != null) return;
    final running = !state.running;
    emit(ExperimentState(settings: state.settings, running: state.running));
    try {
      await _worker.setRunning(running: running);
      if (!isClosed) {
        emit(
          ExperimentState(
            settings: state.settings,
            running: running,
            busy: false,
          ),
        );
      }
    } on Object catch (error) {
      _fail(error);
    }
  }

  Future<void> reset(FluidSettings settings) async {
    if (state.busy || state.error != null) return;
    final running = state.running;
    emit(ExperimentState(settings: settings, running: running));
    _onSnapshot(null);
    try {
      await _worker.configure(settings);
      if (!isClosed) {
        emit(
          ExperimentState(settings: settings, running: running, busy: false),
        );
      }
    } on Object catch (error) {
      _fail(error);
    }
  }

  void _fail(Object error) {
    if (!isClosed) {
      emit(
        ExperimentState(settings: state.settings, busy: false, error: '$error'),
      );
    }
  }

  @override
  Future<void> close() async {
    await _subscription.cancel();
    await _worker.close();
    await super.close();
  }
}
