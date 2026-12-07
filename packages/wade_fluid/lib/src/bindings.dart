import 'dart:ffi';

final class NativeSnapshot extends Struct {
  @Uint64()
  external int step;
  @Double()
  external double time;
  @Double()
  external double energy;
  @Double()
  external double compression;
  @Uint32()
  external int count;
  @Uint32()
  external int settling;
  @Uint32()
  external int escaped;
  @Uint32()
  external int pressureIterations;
}

class Bindings {
  new(String path) : library = DynamicLibrary.open(path) {
    if (library.lookupFunction<Uint32 Function(), int Function()>(
          'wade_abi_version',
        )() !=
        2) {
      throw StateError('Unsupported fluid ABI');
    }
  }

  final DynamicLibrary library;
  late final Pointer<Void> Function(double, double, double, int)
  createExecution = library
      .lookupFunction<
        Pointer<Void> Function(Double, Double, Double, Uint32),
        Pointer<Void> Function(double, double, double, int)
      >('wade_create_execution');
  late final int Function(Pointer<Void>, Pointer<Uint64>, int) threadStats =
      library.lookupFunction<
        Int32 Function(Pointer<Void>, Pointer<Uint64>, Uint32),
        int Function(Pointer<Void>, Pointer<Uint64>, int)
      >('wade_thread_stats');
  late final Pointer<Void> Function(double, double, double) create = library
      .lookupFunction<
        Pointer<Void> Function(Double, Double, Double),
        Pointer<Void> Function(double, double, double)
      >('wade_create');
  late final int Function(Pointer<Void>, int) advance = library
      .lookupFunction<
        Int32 Function(Pointer<Void>, Uint32),
        int Function(Pointer<Void>, int)
      >('wade_advance');
  late final int Function(Pointer<Void>, int, Pointer<Double>) advanceDriven =
      library.lookupFunction<
        Int32 Function(Pointer<Void>, Uint32, Pointer<Double>),
        int Function(Pointer<Void>, int, Pointer<Double>)
      >('wade_advance_driven');
  late final int Function(
    Pointer<Void>,
    int,
    Pointer<Double>,
    Pointer<Int64>,
    int,
  )
  advanceTimed = library
      .lookupFunction<
        Int32 Function(
          Pointer<Void>,
          Uint32,
          Pointer<Double>,
          Pointer<Int64>,
          Uint32,
        ),
        int Function(Pointer<Void>, int, Pointer<Double>, Pointer<Int64>, int)
      >('wade_advance_timed');
  late final int Function(
    Pointer<Void>,
    Pointer<NativeSnapshot>,
    Pointer<Uint8>,
    int,
  )
  snapshot = library
      .lookupFunction<
        Int32 Function(
          Pointer<Void>,
          Pointer<NativeSnapshot>,
          Pointer<Uint8>,
          Uint32,
        ),
        int Function(
          Pointer<Void>,
          Pointer<NativeSnapshot>,
          Pointer<Uint8>,
          int,
        )
      >('wade_snapshot');
  late final Pointer<NativeFunction<Void Function(Pointer<Void>)>>
  destroyPointer = library.lookup<NativeFunction<Void Function(Pointer<Void>)>>(
    'wade_destroy',
  );
  late final void Function(Pointer<Void>) destroy = destroyPointer
      .asFunction<void Function(Pointer<Void>)>();
}
