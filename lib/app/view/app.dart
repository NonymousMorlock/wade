import 'package:flutter_scene/scene.dart';
import 'package:material_ui/material_ui.dart';
import 'package:vector_math/vector_math.dart' as vm;
import 'package:wade/l10n/l10n.dart';

class const App({super.key}) extends StatefulWidget {
  @override
  State<App> createState() => _AppState();
}

class _AppState extends State<App> {
  Scene? _scene;
  final _camera = PerspectiveCamera(position: vm.Vector3(3, 2, -5));
  late final Future<void> _ready = _initialize();
  Node? _cube;

  Future<void> _initialize() async {
    await Scene.initializeStaticResources();
    if (!mounted) return;

    final scene = Scene();
    _scene = scene;
    final cube = Node(
      mesh: Mesh(
        CuboidGeometry(vm.Vector3.all(1.5)),
        PhysicallyBasedMaterial(),
      ),
    );
    _cube = cube;
    scene.add(cube);
    await Scene.preload();
    if (mounted) debugPrint('Wade scene: resources ready.');
  }

  @override
  void dispose() {
    _scene?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: ThemeData.dark(useMaterial3: true),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(
        appBar: AppBar(title: const Text('Wade rendering baseline')),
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
            return SceneView(
              _scene!,
              camera: _camera,
              maxFrameRate: 30,
              onTick: (elapsed, _) {
                _cube?.rotation = vm.Quaternion.axisAngle(
                  vm.Vector3(0, 1, 0),
                  elapsed.inMicroseconds / Duration.microsecondsPerSecond * 0.3,
                );
              },
            );
          },
        ),
      ),
    );
  }
}
