@echo off
rem ============================================================
rem  CafePOS - allow tablets on the shop Wi-Fi to reach the main POS
rem  Right-click this file -> "Run as administrator".
rem ============================================================
net session >nul 2>&1
if errorlevel 1 (
    echo Please right-click this file and choose "Run as administrator".
    pause
    exit /b 1
)

echo Adding Windows Firewall rules (Private network profile only)...
netsh advfirewall firewall delete rule name="CafePOS Main POS (TCP 8090)" >nul 2>&1
netsh advfirewall firewall delete rule name="CafePOS Discovery (UDP 47800)" >nul 2>&1
netsh advfirewall firewall add rule name="CafePOS Main POS (TCP 8090)" dir=in action=allow protocol=TCP localport=8090 profile=private
netsh advfirewall firewall add rule name="CafePOS Discovery (UDP 47800)" dir=in action=allow protocol=UDP localport=47800 profile=private
if errorlevel 1 (
    echo Could not add the firewall rules.
    pause
    exit /b 1
)
echo.
echo Done. Tablets on the same Wi-Fi (Private network) can now reach CafePOS:
echo   HTTP + WebSocket : TCP 8090
echo   Auto-discovery   : UDP 47800
echo.
echo Tip: set the shop Wi-Fi to "Private network" in Windows Settings
echo      (Settings - Network ^& internet - Wi-Fi - your network - Network profile type).
pause
