import 'dart:convert';
import 'dart:developer';

import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';
import 'package:wade_fluid/wade_fluid.dart';

/// Bounded ten-second measurement windows, including Flutter's raster thread.
class IntegrationMetrics {
  new() {
    SchedulerBinding.instance.addTimingsCallback(_timings);
  }

  final text = ValueNotifier<String>('Waiting for solver…');
  final _ui = <double>[];
  final _raster = <double>[];
  final _age = <double>[];
  final _transfer = <double>[];
  final _apply = <double>[];
  final _work = <double>[];
  final _copy = <double>[];
  final _debt = <double>[];
  int _start = Timeline.now;
  int _display = Timeline.now;
  int _ticks = 0;
  int _snapshots = 0;
  int _lastStep = -1;
  FluidSnapshot? _firstCounter;
  FluidSnapshot? _lastCounter;
  bool _counterReset = false;

  void _timings(List<FrameTiming> timings) {
    for (final frame in timings) {
      // Prevent growth if a paused/background view stops onTick delivery.
      if (_ui.length >= 1200) break;
      _ui.add(frame.buildDuration.inMicroseconds / 1000);
      _raster.add(frame.rasterDuration.inMicroseconds / 1000);
    }
  }

  final _inputAge = <double>[];
  final _callbackAge = <double>[];

  void tick(FluidSnapshot? snapshot, double applyMs) {
    final now = Timeline.now;
    ++_ticks;
    if (snapshot != null) {
      if (const bool.fromEnvironment('WADE_TRACE_SCENE')) {
        debugPrintSynchronously(
          'WADE_SCENE_TICK $now,${snapshot.workerBatches},'
          '${snapshot.sampleMicros},${snapshot.driveCallbackMicros},'
          '${snapshot.driveEpoch}',
        );
      }
      final previous = _lastCounter;
      if (previous != null &&
          (snapshot.step < previous.step ||
              snapshot.workerWorkMicros < previous.workerWorkMicros)) {
        _counterReset = true;
      }
      _firstCounter ??= snapshot;
      _lastCounter = snapshot;
      if (_age.length < 1200) _age.add((now - snapshot.sampleMicros) / 1000);
      if (_lastStep != snapshot.step && _work.length < 1200) {
        ++_snapshots;
        _lastStep = snapshot.step;
        _apply.add(applyMs);
        _work.add(snapshot.workMs);
        _copy.add(snapshot.copyMs);
        _debt.add(snapshot.debtMs);
        if (snapshot.driveTimeMicros != 0) {
          _inputAge.add((now - snapshot.driveTimeMicros) / 1000);
        }
        if (snapshot.driveCallbackMicros != 0) {
          _callbackAge.add((now - snapshot.driveCallbackMicros) / 1000);
        }
      }
    }
    final seconds = (now - _start) / 1e6;
    if (now - _display >= 500000 && snapshot != null) {
      _display = now;
      text.value =
          '${snapshot.settling ? 'Settling' : 'Simulation'} '
          '${snapshot.time.toStringAsFixed(2)} s  ·  '
          '${(_ticks / seconds).toStringAsFixed(1)} fps  ·  '
          'snapshot age ${_age.last.toStringAsFixed(0)} ms\n'
          'Worker ${snapshot.workMs.toStringAsFixed(1)} ms / '
          '${(snapshot.workQuantumMicros / 1000).toStringAsFixed(1)} ms  ·  '
          'debt ${snapshot.debtMs.toStringAsFixed(1)} ms  ·  '
          'compression ${(snapshot.compression * 100).toStringAsFixed(3)}%\n'
          'Audio acceleration ${snapshot.driveAcceleration.toStringAsFixed(2)} m/s² · '
          '${snapshot.missingDriveSteps} missing drive steps · '
          '${snapshot.driveClockResyncs} worker clock resyncs';
    }
    if (seconds >= 10) {
      if (const bool.fromEnvironment('WADE_MEASURE')) {
        final first = _firstCounter;
        final last = _lastCounter;
        final complete =
            !_counterReset &&
            first != null &&
            last != null &&
            last.step > first.step;
        final workFraction = complete
            ? (last.workerWorkMicros - first.workerWorkMicros) /
                  ((last.step - first.step) * 3000)
            : null;
        final report = {
          'seconds': seconds,
          'worker_sample_us': snapshot?.sampleMicros,
          'worker_batch': snapshot?.workerBatches,
          'scene_fps': _ticks / seconds,
          'snapshot_hz': _snapshots / seconds,
          'simulation_s': snapshot?.time,
          'drive_acceleration_m_s2': snapshot?.driveAcceleration,
          'missing_drive_steps': snapshot?.missingDriveSteps,
          'drive_clock_resyncs': snapshot?.driveClockResyncs,
          'drive_clock_skipped_us': snapshot?.driveClockSkippedMicros,
          'covered_audio_catch_up': snapshot?.coveredAudioCatchUp,
          'retained_late_batches': snapshot?.retainedLateBatches,
          'native_delivery_to_scene_max_ms': _percentile(_callbackAge, 1),
          'input_bin_age_estimate_p95_ms': _percentile(_inputAge, .95),
          'native_delivery_to_scene_p95_ms': _percentile(_callbackAge, .95),
          'drive_source_frame': snapshot?.driveSourceFrame,
          'drive_epoch': snapshot?.driveEpoch,
          'ui_p95_ms': _percentile(_ui, .95),
          'raster_p95_ms': _percentile(_raster, .95),
          'snapshot_age_p95_ms': _percentile(_age, .95),
          'transfer_p95_ms': _percentile(_transfer, .95),
          'apply_p95_ms': _percentile(_apply, .95),
          'worker_p95_ms': _percentile(_work, .95),
          'worker_quantum_ms': snapshot == null
              ? null
              : snapshot.workQuantumMicros / 1000,
          'audio_lookbehind_ms': snapshot == null
              ? null
              : snapshot.audioLookbehindMicros / 1000,
          'worker_execution': snapshot?.execution.name,
          'worker_caller_changes': snapshot?.workerCallerChanges,
          'worker_execution_changes': snapshot?.workerExecutionChanges,
          'worker_execution_tid': snapshot?.workerExecutionTid,
          'worker_accounting_complete': complete,
          'worker_all_batches': complete
              ? last.workerBatches - first.workerBatches
              : null,
          'worker_work_fraction': workFraction,
          'worker_headroom': workFraction == null ? null : 1 - workFraction,
          'worker_worst_work_ms': snapshot == null
              ? null
              : snapshot.workerWorstWorkMicros / 1000,
          'worker_worst_debt_ms': snapshot == null
              ? null
              : snapshot.workerWorstDebtMicros / 1000,
          'worker_worst_wake_ms': snapshot == null
              ? null
              : snapshot.workerWorstWakeMicros / 1000,
          'native_copy_p95_ms': _percentile(_copy, .95),
          'debt_max_ms': _percentile(_debt, 1),
          'frame_count': _ui.length,
        };
        debugPrint('WADE_METRICS ${jsonEncode(report)}');
      }
      for (final list in [
        _ui,
        _raster,
        _age,
        _transfer,
        _apply,
        _work,
        _copy,
        _debt,
        _inputAge,
        _callbackAge,
      ]) {
        list.clear();
      }
      _start = now;
      _ticks = 0;
      _snapshots = 0;
      _firstCounter = _lastCounter = null;
      _counterReset = false;
    }
  }

  void received(FluidSnapshot snapshot) {
    if (_transfer.length < 1200) {
      _transfer.add((snapshot.receivedMicros - snapshot.sentMicros) / 1000);
    }
  }

  double? _percentile(List<double> values, double q) {
    if (values.isEmpty) return null;
    final sorted = [...values]..sort();
    return sorted[((sorted.length - 1) * q).round()];
  }

  void dispose() {
    SchedulerBinding.instance.removeTimingsCallback(_timings);
    text.dispose();
  }
}
