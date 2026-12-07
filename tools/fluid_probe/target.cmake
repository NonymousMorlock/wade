add_executable(wade_fluid_probe "${CMAKE_CURRENT_LIST_DIR}/probe.cpp")
add_executable(wade_adhesion_test "${CMAKE_CURRENT_LIST_DIR}/test_adhesion.cpp")
target_include_directories(wade_adhesion_test PRIVATE "${PROJECT_SOURCE_DIR}" "${PROJECT_SOURCE_DIR}/extern/eigen")
target_link_libraries(wade_fluid_probe PRIVATE SPlisHSPlasH)
file(READ "${CMAKE_CURRENT_LIST_DIR}/solver.lock.json" WADE_SOLVER_LOCK)
string(JSON WADE_SOLVER_REVISION GET "${WADE_SOLVER_LOCK}" revision)
target_compile_definitions(wade_fluid_probe PRIVATE
  WADE_SOLVER_REVISION="${WADE_SOLVER_REVISION}")
file(SHA256 "${CMAKE_CURRENT_LIST_DIR}/patches/0001-stabilize-adhesion-kernel.patch" WADE_PATCH_SHA256)
target_compile_definitions(wade_fluid_probe PRIVATE WADE_PATCH_SHA256="${WADE_PATCH_SHA256}")
set_target_properties(wade_fluid_probe PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
  RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}/bin")
set_target_properties(wade_adhesion_test PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
  RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}/bin")

if(WADE_FLUTTER_BRIDGE)
  set(WADE_NATIVE "${CMAKE_CURRENT_LIST_DIR}/../../packages/wade_fluid/native")
  file(READ "${CMAKE_CURRENT_LIST_DIR}/runtime_profile.json" WADE_RUNTIME_CONFIG)
  configure_file("${WADE_NATIVE}/runtime_config.h.in" "${CMAKE_BINARY_DIR}/runtime_config.h" @ONLY)
  add_library(wade_fluid SHARED "${WADE_NATIVE}/bridge.cpp")
  find_package(Threads REQUIRED)
  target_include_directories(wade_fluid PRIVATE "${CMAKE_BINARY_DIR}")
  target_link_libraries(wade_fluid PRIVATE SPlisHSPlasH Threads::Threads)
  # Hide the solver's C++ symbols from the Flutter process. Keep only the C ABI.
  target_link_options(wade_fluid PRIVATE "-Wl,--version-script=${WADE_NATIVE}/exports.map")
  set_property(TARGET wade_fluid APPEND PROPERTY LINK_DEPENDS "${WADE_NATIVE}/exports.map")
endif()

# Explicit probe target only. Link the same solver archive as the app and
# intercept just its references to GCC's parallel region and barrier calls.
if(WADE_FLUTTER_BRIDGE)
  foreach(probe IN ITEMS wade_phase_probe wade_member_probe)
    add_library(${probe} SHARED EXCLUDE_FROM_ALL "${WADE_NATIVE}/bridge.cpp")
    target_include_directories(${probe} PRIVATE "${CMAKE_BINARY_DIR}" "${CMAKE_CURRENT_LIST_DIR}")
    target_compile_definitions(${probe} PRIVATE WADE_PHASE_PROBE)
    target_link_libraries(${probe} PRIVATE SPlisHSPlasH Threads::Threads crypto)
    target_link_options(${probe} PRIVATE "-Wl,--version-script=${WADE_NATIVE}/exports.map"
      "-Wl,--wrap=GOMP_parallel,--wrap=GOMP_barrier,--wrap=GOMP_loop_end")
    set_property(TARGET ${probe} APPEND PROPERTY LINK_DEPENDS "${WADE_NATIVE}/exports.map")
  endforeach()
  target_compile_definitions(wade_member_probe PRIVATE WADE_MEMBER_PROBE)
endif()
