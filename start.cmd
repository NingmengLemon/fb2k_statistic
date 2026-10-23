@echo off
rem Startup entry: launches the collector without a console window.
rem Uses the virtualenv's pythonw.exe, so nothing stays visible after this script exits.
setlocal
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo %date% %time% pythonw.exe not found, run "uv sync" first>>"%~dp0startup-error.log"
    exit /b 1
)

start "" /b "%~dp0.venv\Scripts\pythonw.exe" -m fb2k_statistic run --config "%~dp0config.json" %*
endlocal
