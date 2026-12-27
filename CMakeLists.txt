cmake_minimum_required(VERSION 3.20)

project(ToyLauncherStudioNative LANGUAGES C CXX)

if(NOT WIN32 OR NOT MSVC)
    message(FATAL_ERROR "ToyLauncherStudio native targets require Windows and MSVC")
endif()
if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
    message(FATAL_ERROR "ToyLauncherStudio native targets require a 64-bit toolchain")
endif()

set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

set(TOY_BIN_DIR "${CMAKE_SOURCE_DIR}/bin")
set(TOY_LIB_DIR "${CMAKE_BINARY_DIR}/lib")
set(TOY_PDB_DIR "${CMAKE_BINARY_DIR}/pdb")
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${TOY_BIN_DIR}")
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY "${TOY_LIB_DIR}")
set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY "${TOY_LIB_DIR}")
set(CMAKE_PDB_OUTPUT_DIRECTORY "${TOY_PDB_DIR}")
foreach(_config DEBUG RELEASE RELWITHDEBINFO MINSIZEREL)
    set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_${_config} "${TOY_BIN_DIR}")
    set(CMAKE_LIBRARY_OUTPUT_DIRECTORY_${_config} "${TOY_LIB_DIR}")
    set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY_${_config} "${TOY_LIB_DIR}")
    set(CMAKE_PDB_OUTPUT_DIRECTORY_${_config} "${TOY_PDB_DIR}")
endforeach()

add_library(safetyhook STATIC
    third_party/safetyhook/safetyhook.cpp
    third_party/safetyhook/Zydis.c
)
target_include_directories(safetyhook PUBLIC third_party/safetyhook)
target_compile_options(safetyhook PRIVATE
    "$<$<COMPILE_LANGUAGE:CXX>:/O2;/EHsc;/utf-8;/W3;/std:c++latest>"
    "$<$<COMPILE_LANGUAGE:C>:/O1;/utf-8;/W0>"
)

add_library(safetyhook_c SHARED native/safetyhook_c.cpp)
target_include_directories(safetyhook_c PRIVATE native)
target_compile_definitions(safetyhook_c PRIVATE SH_BUILD_DLL)
target_compile_options(safetyhook_c PRIVATE /O2 /EHsc /utf-8 /W3 /std:c++latest)
target_link_libraries(safetyhook_c PRIVATE safetyhook)

add_library(python_bootstrap SHARED native/python_bootstrap.cpp native/native_av.cpp)
target_compile_options(python_bootstrap PRIVATE /O2 /EHsc /utf-8 /W3 /std:c++latest)