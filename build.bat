@echo off
setlocal
cd /d "%~dp0"

set "CONFIG=%~1"
if "%CONFIG%"=="" set "CONFIG=Release"

cmake -S . -B build -A x64
if errorlevel 1 goto :fail

cmake --build build --config "%CONFIG%"
if errorlevel 1 goto :fail

if exist "dist\ToyLauncher" rmdir /s /q "dist\ToyLauncher"
python -m packgo main.py --out dist\ToyLauncher --name ToyLauncher --runtime-dlls --assets bin,payload --require-admin --single-instance --force
if errorlevel 1 (
    echo [build] Packaging failed. Make sure python and packgo are available in PATH.
    goto :fail
)
python -c "import pathlib,sys; r=pathlib.Path('.'); d=pathlib.Path('dist/ToyLauncher/core'); req=[r/'payload/runtime.py',r/'payload/safetyhook_c.py',r/'payload/loop_task.py',*sorted((r/'payload/features').glob('*.py'))]; miss=[str(p.relative_to(r)).replace(chr(92),'/') for p in req if not (d/p.relative_to(r)).is_file()]; print('[build] Missing packaged files: '+', '.join(miss)) if miss else None; sys.exit(1 if miss else 0)"
if errorlevel 1 (
    echo [build] Packaged core is incomplete.
    goto :fail
)

if exist build rmdir /s /q build
echo [build] Done: dist\ToyLauncher\ToyLauncher.exe
endlocal
exit /b 0

:fail
if exist build rmdir /s /q build 2>nul
echo [build] Failed.
endlocal
exit /b 1