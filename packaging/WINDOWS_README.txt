CafePOS — Coffee Shop Point of Sale (Windows main POS)
======================================================

QUICK START
1. Keep this whole folder together (CafePOS.exe + _internal\ + allow_firewall.bat).
2. Right-click "allow_firewall.bat" (in this folder) and choose "Run as administrator"
   once, so tablets on the shop Wi-Fi can connect. (Or run the netsh commands below.)
3. Double-click CafePOS.exe.
   - The main POS window opens at http://127.0.0.1:8090/?mode=pos
   - The console window shows the LAN addresses for tablets, e.g.
       http://192.168.1.20:8090/?mode=tablet
4. Sign in with the demo staff PINs and change them in Admin -> Staff:
       Admin 1234 | Manager 2468 | Cashier 1111 | Barista 2222 | Server 3333

FIREWALL (run in an administrator Command Prompt if you did not use the .bat)
  netsh advfirewall firewall add rule name="CafePOS Main POS (TCP 8090)" dir=in action=allow protocol=TCP localport=8090 profile=private
  netsh advfirewall firewall add rule name="CafePOS Discovery (UDP 47800)" dir=in action=allow protocol=UDP localport=47800 profile=private
Also set the shop Wi-Fi network profile to "Private" in Windows Settings.

DATA & BACKUPS
  The database is stored in %LOCALAPPDATA%\CafePOS\cafepos.db
  To keep data inside a folder you choose, start with:  CafePOS.exe --data-dir D:\CafePOS\data
  Back up by closing CafePOS and copying that folder.

TABLETS
  Install artifacts\CafePOS-Tablet-vX.Y.Z.apk on each Android tablet (Android 8+).
  On the main POS: Admin -> Devices & pairing -> Generate pairing code.
  On the tablet: open CafePOS Tablet -> find / type this PC's address -> enter code -> pair -> staff PIN.
  The tablet auto-discovers the PC via UDP broadcast on port 47800; if your router blocks
  broadcasts, type the address manually (http://<pc-ip>:8090).

USEFUL COMMAND-LINE FLAGS
  CafePOS.exe --port 8090 --data-dir <folder> --no-window --no-discovery --no-seed --version

LICENSE
  CafePOS is proprietary software: (c) 2027 Floro Compe Jr., All rights reserved.
  See LICENSE.txt in this folder. Third-party components (noVNC MPL-2.0, FastAPI MIT, ...)
  are listed in THIRD_PARTY_LICENSES.md. The same information is shown in the app:
  About -> Open-source licenses (or run: CafePOS.exe --about).

Full documentation, release notes and new versions:
  https://github.com/FloroCompeJR/cafe-pos
