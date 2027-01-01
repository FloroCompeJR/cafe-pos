@echo off
setlocal EnableExtensions
cd /d "%~dp0\.."

echo ============================================================
echo  CafePOS - Windows build (PyInstaller one-folder .exe)
echo ============================================================
echo.

rem ---- 1. Python virtual environment
if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating virtual environment .venv ...
    py -3.12 -m venv .venv 2>nul
    if errorlevel 1 python -m venv .venv
    if errorlevel 1 goto :error
) else (
    echo [1/4] Using existing .venv
)
call ".venv\Scripts\activate.bat"

rem ---- 2. Dependencies
echo [2/4] Installing dependencies ...
python -m pip install --upgrade pip
if errorlevel 1 goto :error
python -m pip install -r requirements.txt -r requirements-dev.txt
if errorlevel 1 goto :error

rem ---- 3. Automated tests (headless API + sync tests)
echo [3/4] Running test suite ...
python -m pytest -q
if errorlevel 1 goto :error

rem ---- 4. Build the executable
echo [4/4] Building with PyInstaller ...
python -m PyInstaller --noconfirm --clean packaging\cafepos.spec
if errorlevel 1 goto :error
copy /y packaging\WINDOWS_README.txt dist\CafePOS\README.txt >nul
copy /y packaging\allow_firewall.bat dist\CafePOS\allow_firewall.bat >nul
copy /y LICENSE dist\CafePOS\LICENSE.txt >nul
copy /y THIRD_PARTY_LICENSES.md dist\CafePOS\THIRD_PARTY_LICENSES.md >nul

echo.
echo ============================================================
echo  BUILD OK
echo  Executable : dist\CafePOS\CafePOS.exe
echo  Folder     : dist\CafePOS\   (copy the WHOLE folder to run portable)
echo.
echo  First run on the shop PC: right-click packaging\allow_firewall.bat
echo  and choose "Run as administrator" so tablets can connect.
echo ============================================================
exit /b 0

:error
echo.
echo *** BUILD FAILED - see the messages above. ***
exit /b 1
