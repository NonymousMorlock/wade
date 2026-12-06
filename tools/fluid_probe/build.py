#!/usr/bin/env python3
"""Build the pinned Linux solver probe and optional Flutter C ABI."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent


def build(root: Path, jobs: int, precision="double", scalar=False, build_dir=None, bridge=False) -> Path:
    lock = json.loads((HERE / "solver.lock.json").read_text())
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    source = root / "SPlisHSPlasH"
    if not source.exists():
        subprocess.run(["git", "init", str(source)], check=True)
        subprocess.run(["git", "-C", str(source), "remote", "add", "origin", lock["repository"]], check=True)
        subprocess.run(["git", "-C", str(source), "fetch", "--depth", "1", "origin", lock["revision"]], check=True)
        subprocess.run(["git", "-C", str(source), "checkout", "--detach", "FETCH_HEAD"], check=True)
    actual = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if actual != lock["revision"]:
        raise RuntimeError(f"Expected solver {lock['revision']}, found {actual}; use a fresh --root")
    patch = HERE / "patches/0001-stabilize-adhesion-kernel.patch"
    if hashlib.sha256(patch.read_bytes()).hexdigest() != lock["adhesion_patch_sha256"]:
        raise RuntimeError("Adhesion patch does not match solver.lock.json")
    expected = patch.read_text()
    actual_diff = subprocess.check_output(["git", "-C", str(source), "diff", "HEAD", "--"], text=True)
    if not actual_diff:
        subprocess.run(["git", "-C", str(source), "apply", str(patch)], check=True)
        actual_diff = subprocess.check_output(["git", "-C", str(source), "diff", "HEAD", "--"], text=True)
    if actual_diff != expected:
        raise RuntimeError("Solver checkout differs from the pinned revision plus the recorded adhesion patch")
    variant = "flutter" if bridge else "double" if precision == "double" else "float-scalar" if scalar else "float-avx"
    dest = build_dir.resolve() if build_dir else root / variant
    commands = [
        ["cmake", "-S", str(source), "-B", str(dest), "-G", "Unix Makefiles",
         "-DCMAKE_BUILD_TYPE=Release", "-DSPH_LIBS_ONLY=ON", "-DUSE_THIRD_PARTY_METHODS=OFF",
         "-DUSE_PYTHON_BINDINGS=OFF", f"-DUSE_DOUBLE_PRECISION={'ON' if precision == 'double' else 'OFF'}",
         f"-DUSE_AVX={'ON' if precision == 'float' and not scalar else 'OFF'}",
         f"-DUSE_PERFORMANCE_OPTIMIZATION={'ON' if precision == 'float' and not scalar else 'OFF'}",
         f"-DCMAKE_PROJECT_INCLUDE={HERE / 'attach.cmake'}"],
        ["cmake", "--build", str(dest), "--target", "wade_fluid_probe", "wade_adhesion_test", "-j", str(jobs)],
    ]
    if bridge:
        # CXX_FLAGS propagates to the pinned ExternalProject dependencies too.
        commands[0] += ["-DWADE_FLUTTER_BRIDGE=ON", "-DCMAKE_POSITION_INDEPENDENT_CODE=ON",
                        "-DCMAKE_CXX_FLAGS=-fPIC", "-DCMAKE_C_FLAGS=-fPIC"]
        commands[1][commands[1].index("-j"):commands[1].index("-j")] = ["wade_fluid"]
    for name, command in zip(("configure", "build"), commands):
        log = root / f"{name}-{variant}.log"
        print(f"{name}: {log}", flush=True)
        with log.open("w") as stream:
            result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            print(log.read_text()[-8000:])
            result.check_returncode()
    subprocess.run([str(dest / "bin/wade_adhesion_test")], check=True)
    binary = dest / "bin/wade_fluid_probe"
    manifest = {
        "solver_revision": actual, "variant": variant,
        "patch_sha256": hashlib.sha256(patch.read_bytes()).hexdigest(),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "probe_source_sha256": hashlib.sha256((HERE / "probe.cpp").read_bytes()).hexdigest(),
        "world_source_sha256": hashlib.sha256((REPO / "packages/wade_fluid/native/world.h").read_bytes()).hexdigest(),
        "commands": commands}
    if bridge:
        files = list((REPO / "packages/wade_fluid/native").glob("*")) + [
            HERE / "runtime_profile.json", HERE / "target.cmake", HERE / "attach.cmake",
            HERE / "solver.lock.json", patch]
        manifest["bridge"] = {
            "library_sha256": hashlib.sha256((dest / "lib/libwade_fluid.so").read_bytes()).hexdigest(),
            "source_sha256": {str(path.relative_to(REPO)): hashlib.sha256(path.read_bytes()).hexdigest()
                              for path in sorted(files) if path.is_file()}}
    (dest / "build-manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    return binary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO / ".local/fluid_probe")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--precision", choices=("double", "float"), default="double")
    parser.add_argument("--scalar", action="store_true", help="Disable SIMD for single precision")
    parser.add_argument("--build-dir", type=Path, help="Reuse an existing CMake build directory")
    parser.add_argument("--bridge", action="store_true", help="Build the Linux float SIMD C ABI too")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.scalar and args.precision != "float":
        parser.error("--scalar requires --precision float")
    if args.bridge and (args.precision != "float" or args.scalar):
        parser.error("--bridge requires --precision float without --scalar")
    print(build(args.root, args.jobs, args.precision, args.scalar, args.build_dir, args.bridge))
