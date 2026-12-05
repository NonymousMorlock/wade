# Inject our target after the upstream project has defined its libraries and
# compile options. Keep the pinned solver checkout unmodified.
if(PROJECT_NAME STREQUAL "SPlisHSPlasH")
  cmake_language(EVAL CODE
    "cmake_language(DEFER CALL include \"${CMAKE_CURRENT_LIST_DIR}/target.cmake\")")
endif()
