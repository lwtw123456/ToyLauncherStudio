@echo off
setlocal
cd /d "%~dp0"

set "CONFIG=%~1"
if "%CONFIG%"=="" set "CONFIG=Release"

cmake -S . -B build -A x64
if errorlevel 1 goto :fail

cmake --build build --config "%CONFIG%"
if errorlevel 1 goto :fail

set "TARGET=dist\ToyLauncher"
set "STAGE=dist\ToyLauncher.stage"
set "BACKUP=dist\ToyLauncher.old"

if exist "%STAGE%" rmdir /s /q "%STAGE%"
if errorlevel 1 (
    echo [build] Unable to clean staging directory.
    goto :fail
)

python -m packgo main.py --out "%STAGE%" --name ToyLauncher --runtime-dlls --assets bin,payload --require-admin --single-instance --force
if errorlevel 1 (
    echo [build] Packaging failed. Make sure python and packgo are available in PATH.
    goto :fail
)
python -c "import pathlib,sys; r=pathlib.Path('.'); d=pathlib.Path(r'dist/ToyLauncher.stage/core'); req=[r/'payload/runtime.py',r/'payload/safetyhook_c.py',r/'payload/loop_task.py',*sorted((r/'payload/features').glob('*.py'))]; miss=[str(p.relative_to(r)).replace(chr(92),'/') for p in req if not (d/p.relative_to(r)).is_file()]; print('[build] Missing packaged files: '+', '.join(miss)) if miss else None; sys.exit(1 if miss else 0)"
if errorlevel 1 (
    echo [build] Packaged core is incomplete.
    goto :fail
)

if exist "%BACKUP%" rmdir /s /q "%BACKUP%"
if errorlevel 1 (
    echo [build] Unable to remove old backup directory.
    goto :fail
)
if exist "%TARGET%" (
    move "%TARGET%" "%BACKUP%" >nul
    if errorlevel 1 (
        echo [build] Unable to replace existing release directory.
        goto :fail
    )
)
move "%STAGE%" "%TARGET%" >nul
if errorlevel 1 (
    if exist "%BACKUP%" move "%BACKUP%" "%TARGET%" >nul
    echo [build] Unable to move staged release into place.
    goto :fail
)
if exist "%BACKUP%" rmdir /s /q "%BACKUP%" 2>nul

if exist build rmdir /s /q build
echo [build] Done: dist\ToyLauncher\ToyLauncher.exe
endlocal
exit /b 0

:fail
if exist "%STAGE%" rmdir /s /q "%STAGE%" 2>nul
if exist build rmdir /s /q build 2>nul
echo [build] Failed.
endlocal
exit /b 1