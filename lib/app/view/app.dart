import 'dart:async';
import 'dart:developer';

import 'package:file_selector/file_selector.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:flutter_scene/scene.dart';
import 'package:material_ui/material_ui.dart';
import 'package:wade/audio/audio_input.dart';
import 'package:wade/l10n/l10n.dart';
import 'package:wade/simulation/experiment_cubit.dart';
import 'package:wade/visualizer/fluid_scene.dart';
import 'package:wade/visualizer/integration_metrics.dart';
import 'package:wade_fluid/wade_fluid.dart';

class const App({
  super.key,

  /// Optional probe worker. This app owns and closes it with its state.
  final FluidWorker? worker,

  /// Optional input selected by a profiling run at startup.
  final ({AudioSourceKind kind, String selection})? initialAudio,
}) extends StatefulWidget {
  @override
  State<App> createState() => _AppState();
}

class _AppState extends State<App> {
  late final _audio = AudioInput();
  bool _audioBusy = false;
  String? _audioError;
  FluidScene? _view;
  FluidSnapshot? _latest;
  late final _experiment = ExperimentCubit(
    worker: widget.worker,
    onSnapshot: (snapshot) => _latest = snapshot,
  );
  late final _metrics = IntegrationMetrics();
  late final Future<void> _ready = _initialize();
  FluidSnapshot? _received;
  bool _backgroundPaused = false;
  bool _hidden = false;
  late final AppLifecycleListener _lifecycle;
  late final StreamSubscription<ExperimentState> _lifecycleSubscription;

  @override
  void initState() {
    super.initState();
    _lifecycleSubscription = _experiment.stream.listen((state) {
      _audio.setPaused(paused: !state.running);
      _syncLifecycle();
    });
    _lifecycle = AppLifecycleListener(
      onHide: () {
        _hidden = true;
        _syncLifecycle();
      },
      onResume: () {
        _hidden = false;
        _syncLifecycle();
      },
    );
  }

  void _syncLifecycle() {
    // A visibility change can arrive while a control acknowledgement is in
    // flight. Reconcile again when that operation emits its completed state.
    if (_audioBusy ||
        _experiment.state.busy ||
        _experiment.state.error != null) {
      return;
    }
    if (_hidden && _experiment.state.running) {
      _backgroundPaused = true;
      unawaited(_experiment.toggle());
    } else if (!_hidden && _backgroundPaused) {
      _backgroundPaused = false;
      if (!_experiment.state.running) {
        unawaited(_experiment.toggle());
      }
    }
  }

  Future<void> _initialize() async {
    await _audio.initialize();
    if (!mounted) return;
    await Scene.initializeStaticResources();
    if (!mounted) return;
    _view = FluidScene();
    await Scene.preload();
    if (!mounted) return;
    await _experiment.initialize();
    if (!mounted) return;
    final initial = widget.initialAudio;
    if (initial != null) {
      final device = initial.kind == AudioSourceKind.microphone
          ? _audio.devices().singleWhere((d) => d.name == initial.selection)
          : null;
      await _selectSource(
        initial.kind,
        path: initial.selection,
        deviceID: device?.id ?? -1,
      );
    }
    if (mounted) debugPrint('Wade fluid: scene and native worker ready.');
  }

  Future<void> _selectSource(
    AudioSourceKind kind, {
    String? path,
    int deviceID = -1,
  }) async {
    if (_audioBusy ||
        _experiment.state.busy ||
        _experiment.state.error != null) {
      return;
    }
    setState(() {
      _audioBusy = true;
      _audioError = null;
    });
    final wasRunning = _experiment.state.running;
    try {
      if (wasRunning) await _experiment.toggle();
      if (!mounted) return;
      switch (kind) {
        case AudioSourceKind.synthetic:
          await _audio.stop();
        case AudioSourceKind.microphone:
          await _audio.startMicrophone(deviceID: deviceID);
        case AudioSourceKind.music:
          await _audio.startMusic(path!);
      }
      if (!mounted) return;
      _audio.setPaused(paused: true);
      final settings = _experiment.state.settings;
      _view?.clear();
      _received = null;
      await _experiment.reset(
        FluidSettings(
          viscosity: settings.viscosity,
          acceleration: settings.acceleration,
          frequency: settings.frequency,
          audioLookbehindMicros: kind == AudioSourceKind.music
              ? 60000
              : FluidSettings.defaultAudioLookbehindMicros,
          drive: kind == AudioSourceKind.synthetic
              ? FluidDrive.synthetic
              : FluidDrive.nativeAudio,
        ),
      );
      if (wasRunning) {
        if (_hidden) {
          _backgroundPaused = true;
        } else {
          await _experiment.toggle();
        }
      }
    } on Object catch (error) {
      if (mounted) {
        await _audio.stop();
        if (mounted) {
          _audio.status.value = 'Input unavailable · choose a source';
          setState(() => _audioError = '$error');
        }
      }
    } finally {
      if (mounted) {
        setState(() => _audioBusy = false);
        _syncLifecycle();
      }
    }
  }

  Future<void> _openMusic() async {
    try {
      final file = await openFile(
        acceptedTypeGroups: [
          const XTypeGroup(
            label: 'Audio',
            extensions: ['wav', 'mp3', 'ogg', 'flac', 'opus'],
          ),
        ],
      );
      if (file != null && mounted) {
        await _selectSource(AudioSourceKind.music, path: file.path);
      }
    } on Object catch (error) {
      if (mounted) setState(() => _audioError = '$error');
    }
  }

  Future<void> _chooseMicrophone(BuildContext context) async {
    try {
      final devices = _audio.devices();
      final id = await showDialog<int>(
        context: context,
        builder: (context) => SimpleDialog(
          title: const Text('Microphone input'),
          children: [
            for (final device in devices)
              SimpleDialogOption(
                onPressed: () => Navigator.pop(context, device.id),
                child: Text(device.name),
              ),
            if (devices.isEmpty)
              const Padding(
                padding: EdgeInsets.all(24),
                child: Text('No capture devices available.'),
              ),
          ],
        ),
      );
      if (id != null && mounted) {
        await _selectSource(AudioSourceKind.microphone, deviceID: id);
      }
    } on Object catch (error) {
      if (mounted) setState(() => _audioError = '$error');
    }
  }

  Future<void> _seekMusic(Duration position) async {
    if (_audioBusy ||
        _experiment.state.busy ||
        _experiment.state.error != null) {
      return;
    }
    setState(() => _audioBusy = true);
    final running = _experiment.state.running;
    try {
      if (running) await _experiment.toggle();
      await _audio.seek(position);
      if (running) {
        if (_hidden) {
          _backgroundPaused = true;
        } else {
          await _experiment.toggle();
        }
      }
    } on Object catch (error) {
      if (mounted) setState(() => _audioError = '$error');
    } finally {
      if (mounted) {
        setState(() => _audioBusy = false);
        _syncLifecycle();
      }
    }
  }

  void _reset(FluidSettings settings) {
    _view?.clear();
    _received = null;
    unawaited(_experiment.reset(settings));
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    unawaited(_lifecycleSubscription.cancel());
    _metrics.dispose();
    _view?.dispose();
    unawaited(_audio.close());
    unawaited(_experiment.close());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: ThemeData.dark(useMaterial3: true)
          .copyWith(scaffoldBackgroundColor: const Color(0xFF101820)),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(
        appBar: AppBar(title: const Text('Wade fluid experiment')),
        body: FutureBuilder<void>(
          future: _ready,
          builder: (context, snapshot) {
            if (snapshot.hasError) {
              return Center(
                child: SelectableText(
                  'Scene initialization failed:\n${snapshot.error}',
                ),
              );
            }
            if (snapshot.connectionState != ConnectionState.done) {
              return const Center(child: CircularProgressIndicator());
            }
            final view = _view!;
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                BlocBuilder<ExperimentCubit, ExperimentState>(
                  bloc: _experiment,
                  builder: (context, state) => Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 20,
                      vertical: 8,
                    ),
                    child: Wrap(
                      spacing: 24,
                      runSpacing: 12,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        _Setting(
                          label: 'Viscosity (m²/s)',
                          value: state.settings.viscosity,
                          choices: {
                            1e-6: '0.000001',
                            1e-4: '0.0001',
                            .01: '0.01',
                          },
                          enabled:
                              !_audioBusy &&
                              _audioError == null &&
                              !state.busy &&
                              state.error == null,
                          onChanged: (value) => _reset(
                            FluidSettings(
                              drive: state.settings.drive,
                              audioLookbehindMicros:
                                  state.settings.audioLookbehindMicros,
                              viscosity: value,
                              acceleration: state.settings.acceleration,
                              frequency: state.settings.frequency,
                            ),
                          ),
                        ),
                        _Setting(
                          label: 'Synthetic frequency',
                          value: state.settings.frequency,
                          choices: {4: '4 Hz', 6: '6 Hz', 8: '8 Hz'},
                          enabled:
                              !_audioBusy &&
                              !state.busy &&
                              state.error == null &&
                              state.settings.drive == FluidDrive.synthetic,
                          onChanged: (value) => _reset(
                            FluidSettings(
                              viscosity: state.settings.viscosity,
                              acceleration: state.settings.acceleration,
                              frequency: value,
                            ),
                          ),
                        ),
                        _Setting(
                          label: 'Synthetic acceleration',
                          value: state.settings.acceleration,
                          choices: {0: 'Off', 3: '3 m/s²', 6: '6 m/s²'},
                          enabled:
                              !_audioBusy &&
                              !state.busy &&
                              state.error == null &&
                              state.settings.drive == FluidDrive.synthetic,
                          onChanged: (value) => _reset(
                            FluidSettings(
                              viscosity: state.settings.viscosity,
                              acceleration: value,
                              frequency: state.settings.frequency,
                            ),
                          ),
                        ),
                        FilledButton.icon(
                          onPressed:
                              _audioBusy ||
                                  _audioError != null ||
                                  state.busy ||
                                  state.error != null
                              ? null
                              : _experiment.toggle,
                          icon: Icon(
                            state.running ? Icons.pause : Icons.play_arrow,
                          ),
                          label: Text(state.running ? 'Pause' : 'Start'),
                        ),
                        OutlinedButton.icon(
                          onPressed:
                              _audioBusy ||
                                  _audioError != null ||
                                  state.busy ||
                                  state.error != null
                              ? null
                              : () => _reset(state.settings),
                          icon: const Icon(Icons.restart_alt),
                          label: const Text('Reset'),
                        ),
                        if (state.error != null) SelectableText(state.error!),
                      ],
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 20,
                    vertical: 8,
                  ),
                  child: BlocBuilder<ExperimentCubit, ExperimentState>(
                    bloc: _experiment,
                    builder: (context, state) => Wrap(
                      spacing: 12,
                      runSpacing: 8,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        OutlinedButton(
                          onPressed:
                              _audioBusy || state.busy || state.error != null
                              ? null
                              : () => _selectSource(AudioSourceKind.synthetic),
                          child: const Text('Synthetic'),
                        ),
                        OutlinedButton(
                          onPressed:
                              _audioBusy || state.busy || state.error != null
                              ? null
                              : () => _chooseMicrophone(context),
                          child: const Text('Microphone…'),
                        ),
                        OutlinedButton(
                          onPressed:
                              _audioBusy || state.busy || state.error != null
                              ? null
                              : _openMusic,
                          child: const Text('Open music…'),
                        ),
                        if (_audio.kind != AudioSourceKind.synthetic)
                          _Setting(
                            label: 'Audio gain',
                            value: _audio.shaker.gain,
                            choices: {1: '1×', 4: '4×', 10: '10×'},
                            enabled: !_audioBusy && !state.busy,
                            onChanged: (value) =>
                                setState(() => _audio.setGain(value)),
                          ),
                        if (_audio.kind == AudioSourceKind.music) ...[
                          TextButton(
                            onPressed:
                                _audioBusy || state.busy || state.error != null
                                ? null
                                : () => _seekMusic(Duration.zero),
                            child: const Text('Restart track'),
                          ),
                          TextButton(
                            onPressed:
                                _audioBusy || state.busy || state.error != null
                                ? null
                                : () => _seekMusic(
                                    _audio.position +
                                        const Duration(seconds: 10),
                                  ),
                            child: const Text('Seek +10 s'),
                          ),
                        ],
                        ValueListenableBuilder<String>(
                          valueListenable: _audio.status,
                          builder: (_, text, _) => Text(text),
                        ),
                        if (_audioError != null) Text(_audioError!),
                      ],
                    ),
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.symmetric(horizontal: 20),
                  child: Text(
                    '935 particles · 3 ms fixed step · audio level → 6 Hz virtual shaker (≤6 m/s²)',
                  ),
                ),
                Expanded(
                  child: SceneView(
                    view.scene,
                    camera: view.camera,
                    maxFrameRate: 30,
                    onTick: (_, _) {
                      final snapshot = _latest;
                      final before = Timeline.now;
                      if (snapshot != null) {
                        if (!identical(_received, snapshot)) {
                          _received = snapshot;
                          _metrics.received(snapshot);
                        }
                        view.apply(snapshot);
                      }
                      _metrics.tick(snapshot, (Timeline.now - before) / 1000);
                      _experiment.requestSnapshot();
                    },
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.all(20),
                  child: ValueListenableBuilder<String>(
                    valueListenable: _metrics.text,
                    builder: (_, text, _) => Text(text),
                  ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

class const _Setting({
  required final String label,
  required final double value,
  required final Map<double, String> choices,
  required final bool enabled,
  required final ValueChanged<double> onChanged,
}) extends StatelessWidget {
  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    mainAxisSize: MainAxisSize.min,
    children: [
      Text(label, style: Theme.of(context).textTheme.labelSmall),
      DropdownButton<double>(
        value: value,
        items: [
          for (final entry in choices.entries)
            DropdownMenuItem(value: entry.key, child: Text(entry.value)),
        ],
        onChanged: enabled
            ? (value) {
                if (value != null) onChanged(value);
              }
            : null,
      ),
    ],
  );
}
