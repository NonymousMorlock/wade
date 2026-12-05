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
