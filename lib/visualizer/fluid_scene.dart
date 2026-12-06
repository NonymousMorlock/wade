import 'dart:typed_data';

import 'package:flutter_scene/scene.dart';
import 'package:vector_math/vector_math.dart' as vm;
import 'package:wade_fluid/wade_fluid.dart';

/// Retained SI-coordinate diagnostic view. The particles are solver output.
class FluidScene {
  new() {
    scene.add(Node()..addComponent(InstancedMeshComponent(_particles)));
    final rimMaterial = PhysicallyBasedMaterial()
      ..baseColorFactor = vm.Vector4(.16, .23, .3, 1)
      ..roughnessFactor = .7;
    void bar(vm.Vector3 size, vm.Vector3 position) {
      scene.add(
        Node(mesh: Mesh(CuboidGeometry(size), rimMaterial))
          ..position = position,
      );
    }

    // Outside the physical walls, with abutting corners and no coplanar faces.
    bar(vm.Vector3(.248, .004, .168), vm.Vector3(0, -.004, 0));
    for (final y in [0.0, .24]) {
      for (final z in [-.083, .083]) {
        bar(vm.Vector3(.24, .003, .003), vm.Vector3(0, y, z));
      }
      for (final x in [-.123, .123]) {
        bar(vm.Vector3(.003, .003, .169), vm.Vector3(x, y, 0));
      }
    }
    for (final x in [-.123, .123]) {
      for (final z in [-.083, .083]) {
        bar(vm.Vector3(.003, .237, .003), vm.Vector3(x, .12, z));
      }
    }
    for (var i = 0; i < FluidSnapshot.count; i++) {
      _particles.addInstance(vm.Matrix4.identity());
    }
    _particleNode.visible = false;
  }

  final scene = Scene();
  final camera = PerspectiveCamera(
    position: vm.Vector3(.37, .31, -.49),
    target: vm.Vector3(0, .08, 0),
  );
  final _particles = InstancedMesh(
    geometry: IcosphereGeometry(radius: .0055, subdivisions: 1),
    material: PhysicallyBasedMaterial()
      ..baseColorFactor = vm.Vector4(.08, .53, .78, 1)
      ..roughnessFactor = .35
      ..metallicFactor = .05,
  );
  // Kept explicitly so a reset can hide the previous experiment immediately.
  late final Node _particleNode = scene.root.children.first;
  int _lastStep = -1;

  void clear() {
    _lastStep = -1;
    _particleNode.visible = false;
  }

  bool apply(FluidSnapshot snapshot) {
    if (_lastStep == snapshot.step) return false;
    final data = snapshot.particles;
    if (data.lengthInBytes != FluidSnapshot.count * FluidSnapshot.stride) {
      throw StateError('Unexpected particle buffer size');
    }
    _particles.updateInstanceTransforms((transforms) {
      for (var i = 0; i < transforms.length; i++) {
        final offset = i * FluidSnapshot.stride;
        final id = data.getUint32(offset + 16, Endian.host);
        if (id >= transforms.length) throw StateError('Invalid particle ID');
        transforms[id].setTranslationRaw(
          data.getFloat32(offset, Endian.host),
          data.getFloat32(offset + 4, Endian.host),
          data.getFloat32(offset + 8, Endian.host),
        );
      }
    }, recomputeWinding: false);
    _lastStep = snapshot.step;
    _particleNode.visible = true;
    return true;
  }

  void dispose() => scene.dispose();
}
