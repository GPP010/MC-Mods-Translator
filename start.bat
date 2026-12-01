@echo off
setlocal enabledelayedexpansion

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
set "PYTHONPATH=%SCRIPT_DIR%\src;%PYTHONPATH%"

set "PYTHON_CMD="
if exist "%SCRIPT_DIR%\.venv\Scripts\python.exe" (
    set "PYTHON_CMD=%SCRIPT_DIR%\.venv\Scripts\python.exe"
) else (
    where py >nul 2>nul
    if !errorlevel! equ 0 (
        set "PYTHON_CMD=py -3"
    ) else (
        where python >nul 2>nul
        if !errorlevel! equ 0 (
            set "PYTHON_CMD=python"
        ) else (
            where python3 >nul 2>nul
            if !errorlevel! equ 0 (
                set "PYTHON_CMD=python3"
            )
        )
    )
)

if "%PYTHON_CMD%"=="" (
    echo Error: se necesita Python 3.9+ en el PATH para ejecutar MC-Mods-Transformer.
    pause
    exit /b 1
)

if "%~1"=="" (
    %PYTHON_CMD% -m mc_migrator ui
) else (
    %PYTHON_CMD% -m mc_migrator %*
)
endlocal
