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
python -m packgo main.py --out dist\ToyLauncher --name ToyLauncher --runtime-dlls --assets bin --require-admin --single-instance --force
if errorlevel 1 (
    echo [build] Packaging failed. Make sure python and packgo are available in PATH.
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