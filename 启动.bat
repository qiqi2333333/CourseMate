@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=venv\Scripts\python.exe"
set "PYW=venv\Scripts\pythonw.exe"
if exist "%~dp0tcl_runtime\_tcl_data" set "TCL_LIBRARY=%~dp0tcl_runtime\_tcl_data"
if exist "%~dp0tcl_runtime\_tk_data" set "TK_LIBRARY=%~dp0tcl_runtime\_tk_data"
set "PATH=%~dp0venv\Lib\site-packages;%PATH%"

if not exist "%PY%" (
    echo [Setup] Python venv not found. Creating...
    python -m venv venv
    "%PY%" -m pip install -r requirements.txt
    "%PY%" -m playwright install chromium
) else (
    "%PY%" -c "import sys" >nul 2>nul
    if errorlevel 1 (
        echo [Setup] Rebuilding venv...
        python -m venv --clear venv
        "%PY%" -m pip install -r requirements.txt
        "%PY%" -m playwright install chromium
    )
)

start "" "%PYW%" start.py
exit
