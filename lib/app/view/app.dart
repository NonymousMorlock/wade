import 'dart:async';
import 'dart:developer';

import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:flutter_scene/scene.dart';
import 'package:material_ui/material_ui.dart';
import 'package:wade/l10n/l10n.dart';
import 'package:wade/simulation/experiment_cubit.dart';
import 'package:wade/visualizer/fluid_scene.dart';
import 'package:wade/visualizer/integration_metrics.dart';
import 'package:wade_fluid/wade_fluid.dart';

class const App({super.key}) extends StatefulWidget {
  @override
  State<App> createState() => _AppState();
}

class _AppState extends State<App> {
  FluidScene? _view;
  FluidSnapshot? _latest;
  late final _experiment = ExperimentCubit(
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
    _lifecycleSubscription = _experiment.stream.listen((_) => _syncLifecycle());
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
    if (_experiment.state.busy || _experiment.state.error != null) return;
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
    await Scene.initializeStaticResources();
    if (!mounted) return;
    _view = FluidScene();
    await Scene.preload();
    if (!mounted) return;
    await _experiment.initialize();
    if (mounted) debugPrint('Wade fluid: scene and native worker ready.');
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
                          enabled: !state.busy && state.error == null,
                          onChanged: (value) => _reset(
                            FluidSettings(
                              viscosity: value,
                              acceleration: state.settings.acceleration,
                              frequency: state.settings.frequency,
                            ),
                          ),
                        ),
                        _Setting(
                          label: 'Shaker frequency',
                          value: state.settings.frequency,
                          choices: {4: '4 Hz', 6: '6 Hz', 8: '8 Hz'},
                          enabled: !state.busy && state.error == null,
                          onChanged: (value) => _reset(
                            FluidSettings(
                              viscosity: state.settings.viscosity,
                              acceleration: state.settings.acceleration,
                              frequency: value,
                            ),
                          ),
                        ),
                        _Setting(
                          label: 'Acceleration',
                          value: state.settings.acceleration,
                          choices: {0: 'Off', 3: '3 m/s²', 6: '6 m/s²'},
                          enabled: !state.busy && state.error == null,
                          onChanged: (value) => _reset(
                            FluidSettings(
                              viscosity: state.settings.viscosity,
                              acceleration: value,
                              frequency: state.settings.frequency,
                            ),
                          ),
                        ),
                        FilledButton.icon(
                          onPressed: state.busy || state.error != null
                              ? null
                              : _experiment.toggle,
                          icon: Icon(
                            state.running ? Icons.pause : Icons.play_arrow,
                          ),
                          label: Text(state.running ? 'Pause' : 'Start'),
                        ),
                        OutlinedButton.icon(
                          onPressed: state.busy || state.error != null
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
                const Padding(
                  padding: EdgeInsets.symmetric(horizontal: 20),
                  child: Text(
                    '935 simulated particles · 24 × 16 cm tank · '
                    '3 ms fixed step\n'
                    'Synthetic shaker · changes restart settling',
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
