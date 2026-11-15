@echo off
REM ============================================================
REM  ATC Voice Chatbot - launcher
REM  1. activates the conda environment (env folder)
REM  2. generates the scenario from live traffic
REM  3. starts BlueSky with the plugins
REM  4. starts the chatbot UI in the browser (http://127.0.0.1:8050)
REM ============================================================
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
set "ENV=%ROOT%env"

if not exist "%ENV%\python.exe" (
    echo [!] Python environment not found: %ENV%
    pause
    exit /b 1
)

REM Activate the conda environment (works without the conda command too)
set "CONDA_PREFIX=%ENV%"
set "PATH=%ENV%;%ENV%\Library\mingw-w64\bin;%ENV%\Library\usr\bin;%ENV%\Library\bin;%ENV%\Scripts;%ENV%\bin;%PATH%"
set "PYTHONIOENCODING=utf-8"

cd /d "%ROOT%"
python launcher.py

echo.
pause
