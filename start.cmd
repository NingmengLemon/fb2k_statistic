@echo off
rem Startup entry: launches the collector without a console window.
rem Uses the virtualenv's pythonw.exe, so nothing stays visible after this script exits.
setlocal
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo pythonw.exe not found, run "uv sync" first>>"%~dp0startup-error.log"
    exit /b 1
)
if not exist "%~dp0config.json" (
    echo config.json not found, copy config.example.json and fill it in>>"%~dp0startup-error.log"
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -c "import fb2k_statistic" >nul 2>&1
if errorlevel 1 (
    echo fb2k_statistic is not importable, run "uv sync" first>>"%~dp0startup-error.log"
    exit /b 1
)

start "" /b "%~dp0.venv\Scripts\pythonw.exe" -m fb2k_statistic run --config "%~dp0config.json" --log-file "%~dp0fb2kstat.log" %*
endlocal
