# Native experiment dependencies

`solver.lock.json` fixes the solver revision and records the external revisions
selected by its CMake configuration. Bundled dependencies are fixed transitively
by the solver revision. Source and notices remain in the local checkout; no
third-party source or binary is vendored into this repository.
The small adhesion-kernel patch under `patches/` modifies SPlisHSPlasH's MIT-licensed
header. Its hash is pinned in the lock file and recorded with each runtime build;
the fetched source retains the upstream license.

| Dependency | Use in this build | License source in fetched tree |
| --- | --- | --- |
| SPlisHSPlasH | Fluid, DFSPH, viscosity, surface tension, boundaries | `LICENSE` (MIT) |
| CompactNSearch | CPU neighbor search, static library | `LICENSE` (MIT); bundled `extern/libmorton/LICENSE` |
| Discregrid | Static dependency of the solver; map and sampling support | `LICENSE` (MIT) |
| GenericParameters | Header-based runtime parameter API | `LICENSE` (MIT) |
| Eigen (bundled) | Matrices and iterative linear algebra | `extern/eigen/COPYING.README`, `COPYING.MPL2`, and individual source notices |
| nlohmann/json (bundled) | Probe configuration and summaries | `extern/json/json.hpp` (MIT notice) |
| Partio (bundled) | Linked through upstream Utilities | `extern/partio/CMakeLists.txt` and source notices (Disney BSD-style terms) |
| zlib (bundled) | Partio dependency | `extern/zlib/src/zlib.h` |
| tinyexpr (bundled) | Upstream animation expression support | `extern/tinyexpr/LICENSE` (zlib) |
| MD5 (bundled) | Upstream cache hashing | `extern/md5/md5.h` and `md5.cpp` (RSA Data Security notice and translation terms) |
| GCC/OpenMP and C++ runtime | Compilation, threading, standard library | Toolchain distribution notices |

The built executable's link command is recorded by CMake in
`BUILD_DIRECTORY/CMakeFiles/wade_fluid_probe.dir/link.txt`. Static archives may include
support that the experiment does not actively exercise; being present in a link
command does not establish that every archive object is used at runtime.

PositionBasedDynamics is declared by upstream CMake but is not a dependency of
this target and is not built. GUI libraries, Python bindings, CUDA neighbor search,
and third-party simulation methods are not built. A product distribution will
need to carry the applicable notices from the exact selected native build.

Matplotlib and NumPy are optional offline plotting tools in a separate local
virtual environment; they are not application or fluid runtime dependencies.
