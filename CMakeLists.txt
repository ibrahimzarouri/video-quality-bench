cmake_minimum_required(VERSION 3.16)
project(video_quality_bench C CXX)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "Build type" FORCE)
endif()

option(VQB_OPENMP "Process frames in parallel with OpenMP" ON)
option(VQB_NATIVE "Compile with -O3 -march=native" OFF)
option(VQB_GPROF  "Compile with -pg for gprof profiling" OFF)

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
  add_compile_options(-Wall -Wextra)
  if(VQB_NATIVE)
    add_compile_options(-O3 -march=native)
  endif()
  if(VQB_GPROF)
    add_compile_options(-pg -fno-omit-frame-pointer -fno-inline-functions)
    add_link_options(-pg)
    if(MINGW)
      # With ASLR the recorded addresses do not match the symbols in the .exe
      # and gprof shows an empty profile.
      add_link_options(-Wl,--disable-dynamicbase,--disable-high-entropy-va)
    endif()
  endif()
endif()

# Metrics library (C)
add_library(metrics src/metrics.c)
target_include_directories(metrics PUBLIC include)
if(NOT MSVC)
  target_link_libraries(metrics PUBLIC m)
endif()

# Command-line tool (C++)
add_executable(vqb src/main.cpp)
target_link_libraries(vqb PRIVATE metrics)

if(VQB_OPENMP)
  find_package(OpenMP COMPONENTS CXX)
  if(OpenMP_CXX_FOUND AND MINGW)
    # FindOpenMP links libgomp.dll.a by full path, which defeats -static below.
    # Passing -fopenmp to the linker lets GCC pick the static libgomp.
    target_compile_options(vqb PRIVATE ${OpenMP_CXX_FLAGS})
    target_link_options(vqb PRIVATE ${OpenMP_CXX_FLAGS})
  elseif(OpenMP_CXX_FOUND)
    target_link_libraries(vqb PRIVATE OpenMP::OpenMP_CXX)
  else()
    message(WARNING "OpenMP not found: vqb will process frames on one thread")
  endif()
endif()

# Tests
enable_testing()
add_executable(test_metrics tests/test_metrics.cpp)
target_link_libraries(test_metrics PRIVATE metrics)
add_test(NAME test_metrics COMMAND test_metrics)

# MinGW: link the GCC runtime statically so the .exe files run without the
# compiler's DLLs on PATH.
if(MINGW)
  target_link_options(vqb PRIVATE -static)
  target_link_options(test_metrics PRIVATE -static)
endif()
