@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem ============================================================
rem  CafePOS - run the main POS from source on Windows
rem  (the packaged .exe is built with packaging\build_windows.bat)
rem ============================================================

if not exist ".venv\Scripts\python.exe" (
    echo [CafePOS] Creating Python virtual environment .venv ...
    py -3.12 -m venv .venv 2>nul
    if errorlevel 1 python -m venv .venv
    if errorlevel 1 goto :error
)

echo [CafePOS] Installing / checking dependencies ...
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if errorlevel 1 goto :error

echo [CafePOS] Starting server + main POS window ...
echo.
".venv\Scripts\python.exe" run.py --port 8090
exit /b 0

:error
echo.
echo *** CafePOS could not start. Make sure Python 3.11+ is installed (py --version). ***
pause
exit /b 1
