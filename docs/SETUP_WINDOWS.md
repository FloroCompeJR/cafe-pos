# CafePOS — Windows setup, firewall & Android pairing

Everything below assumes the shop has a normal Wi-Fi router and the PC + tablets are on the **same network**. No internet is needed at runtime.

---

## 1. What you need

| Item | Notes |
|---|---|
| Windows 10/11 PC (64-bit) | The **main POS host**: server, database, printing, reports. Any i5/Ryzen 3 with 8 GB RAM is plenty. Connect it to the router by Ethernet if possible. |
| Android tablets (2+) | Android 8.0+ (API 26). Wi-Fi must stay connected to the shop router. |
| Wi-Fi router | 2.4 GHz or 5 GHz; **client isolation / guest network must be OFF**. |
| Optional printers | ESC/POS thermal printers: Wi-Fi/Ethernet (port 9100) or USB shared as a Windows printer queue. A normal A4 printer works through the browser print dialog. |
| Python 3.11+ | Only needed to run from source or build the exe (3.12 recommended on Windows). |

---

## 2. Prepare the network

1. **Same subnet** — PC and tablets all get `192.168.x.x` addresses from the same router (or the PC uses a static IP). Avoid "Guest Wi-Fi" and AP/client isolation features.
2. **Set the PC's network profile to Private** — Windows blocks inbound LAN traffic on Public networks:
   *Settings → Network & internet → Wi-Fi/Ethernet → your network → Network profile type → Private.*
3. **Give the PC a fixed address** so tablets always find it:
   - Best: add a **DHCP reservation** for the PC's MAC address in the router admin page.
   - Or set a static IP on the PC (e.g. `192.168.1.20`, gateway `192.168.1.1`).
4. Find the PC's IP: open Command Prompt → `ipconfig` → note **IPv4 Address** under the Wi-Fi/Ethernet adapter (e.g. `192.168.1.20`).

---

## 3. Install the main POS on the Windows PC

### Option A — run from source (quickest)

1. Install Python 3.12 (64-bit) from python.org — tick **“Add python.exe to PATH”**.
2. Copy the `cafe-pos` folder to the PC (e.g. `C:\CafePOS\cafe-pos`).
3. Double-click **`START_WINDOWS.bat`**.
   It creates `.venv`, installs `requirements.txt`, starts the server and opens the main POS window at `http://127.0.0.1:8090/?mode=pos`.
4. Keep the black console window open — it shows the LAN address for tablets, e.g.:

   ```
   ================================================================
     CafePOS 1.0.0 — Coffee Shop Point of Sale
     Main POS (this PC):   http://127.0.0.1:8090/?mode=pos
     Tablets on your Wi-Fi: http://192.168.1.20:8090/?mode=tablet
     Data folder:          C:\CafePOS\cafe-pos\data
     Auto-discovery UDP:   port 47800
   ================================================================
   ```

The database lives in the project's `data\` folder (`cafepos.db`).

### Option B — build a standalone `CafePOS.exe`

On the Windows PC with Python 3.12 installed:

```bat
cd C:\CafePOS\cafe-pos
packaging\build_windows.bat
```

This creates the venv, runs the test suite and builds with PyInstaller. Output:

```
dist\CafePOS\CafePOS.exe
dist\CafePOS\_internal\...
```

Copy the **whole `dist\CafePOS` folder** (portable, no Python needed) to e.g. `C:\CafePOS\app\`. Double-click `CafePOS.exe`.

- Data for the packaged exe is stored in `%LOCALAPPDATA%\CafePOS\cafepos.db`.
- To keep data inside a folder you control, make a shortcut with: `CafePOS.exe --data-dir D:\CafePOS\data`.
- Optional: create a shortcut in `shell:startup` so the POS starts with Windows. Add `--no-window` if you only want the server without opening the UI.
- The console window shows the LAN URLs and stays as a simple status/log window.

Useful flags for `run.py` / `CafePOS.exe`: `--port 8090`, `--data-dir <folder>`, `--no-window`, `--no-discovery`, `--no-seed`, `--version`.

### First-run check

- Open `http://127.0.0.1:8090/?mode=pos` on the PC (done automatically by the launcher).
- Sign in with **Admin PIN `1234`**.
- Go to **Admin → Staff** and change/add staff PINs (Admin, Manager, Cashier, Server, Barista) before going live.
- Go to **Admin → Menu & modifiers / Tables** to adjust the seed menu and floor plan.

---

## 4. Windows Firewall

Tablets need two inbound ports on the **Private** profile:

| Port | Protocol | Purpose |
|---|---|---|
| `8090` | TCP | Web UI, REST API, WebSocket realtime sync |
| `47800` | UDP | Auto-discovery (tablet broadcast → main POS reply) |

### Easiest: run the script as administrator

Right-click **`packaging\allow_firewall.bat`** → **Run as administrator**. It adds:

```
CafePOS Main POS (TCP 8090)      TCP  in  allow  profile=private
CafePOS Discovery (UDP 47800)    UDP  in  allow  profile=private
```

### Manual commands (admin Command Prompt / PowerShell)

```bat
netsh advfirewall firewall add rule name="CafePOS Main POS (TCP 8090)" dir=in action=allow protocol=TCP localport=8090 profile=private
netsh advfirewall firewall add rule name="CafePOS Discovery (UDP 47800)" dir=in action=allow protocol=UDP localport=47800 profile=private
```

- If you use a third-party firewall (Kaspersky, Avast, etc.), also allow `python.exe` / `CafePOS.exe` on private networks, or temporarily disable it to diagnose.
- Windows may show a "Windows Security Alert" the first time `CafePOS.exe`/Python starts — tick **Private networks** and **Allow access**.
- Do **not** create public-profile or router port-forward rules; this system is for the shop LAN only.

### Quick connectivity test from the PC

```bat
curl http://192.168.1.20:8090/api/health
```

It should return `{"ok":true,"app":"CafePOS",...}`. If localhost works but the LAN IP does not, the firewall or network profile is the problem.

---

## 5. Android tablets — install & pair

### 5.1 Install the APK

The ready APK is in the repo at **`artifacts\CafePOS-Tablet-v1.0.0.apk`** (built from `android/`).

- **Copy the APK** to the tablet (USB cable, Google Drive, local file share…) and tap it. Android will ask to allow *Install unknown apps* for the file manager/browser — allow it, then Install.
- Or with USB debugging enabled: `adb install -r artifacts\CafePOS-Tablet-v1.0.0.apk`.
- App name on the tablet: **CafePOS Tablet** (coffee-cup icon).

To rebuild the APK after changing the web UI (needs JDK 17+ and Android SDK):

```bash
./scripts/sync_android_assets.sh
cd android && ./gradlew assembleRelease
# -> android/app/build/outputs/apk/release/app-release.apk
```

### 5.2 Generate a pairing code on the main POS

1. On the PC main POS sign in as **Admin** or **Manager**.
2. Open **⚙️ Admin → 📱 Devices & pairing**.
3. Type the tablet name (e.g. `Tablet-1`, `Patio`) — or leave it blank to auto-name `Tablet-N`.
4. Choose **📱 Order tablet** or **📺 KDS display (bar/kitchen screen)**.
5. Press **Generate pairing code**. A 6-digit code appears (e.g. `482913`), valid for **10 minutes**, one-time use.
   More than one code can be visible at once — each pending tablet shows its own code.

### 5.3 Pair the tablet

1. Connect the tablet to the **same Wi-Fi** as the PC.
2. Open **CafePOS Tablet**.
3. On "Connect this device" tap **🔍 Find main POS on Wi-Fi**. The app UDP-broadcasts on every interface and lists servers such as:
   `Brew & Bean Cafe — 192.168.1.20:8090 · v1.0.0` → tap **Connect**.
4. If discovery finds nothing (router blocks broadcast), type the address shown on the PC console into **Main POS address** — e.g. `192.168.1.20:8090` (the app adds `http://` and defaults the port to 8090) → **Connect**.
5. Enter the **6-digit pairing code** and confirm/adjust the device name → **Pair this device**.
   On success the tablet stores its device token; the login screen shows the device chip `📱 Tablet-1`.
6. Tap a staff name (or skip) and enter the staff PIN, e.g. **Server `3333`** for order taking or **Barista `2222`** for KDS.

Repeat for the second tablet using a fresh code (`Tablet-2`).

### 5.4 Dedicated bar/kitchen display (optional)

- Pair the device as **KDS display** (kind `kds`) and sign in with the Barista PIN `2222`. Its navigation only shows **Bar / Kitchen** and the device can mark tickets ready/served.
- A normal tablet signed in as a Barista/Manager can also open the **Bar / Kitchen** tab; the **`?mode=kds`** URL parameter (browser) opens it as the default tab.

### 5.5 What if pairing / discovery fails?

| Symptom | Fix |
|---|---|
| "No server found automatically" | Tablet and PC on different Wi-Fi/subnet, or router has AP/client isolation / guest network. Put both on the same SSID or use manual address entry. |
| Manual connect says "Could not reach a CafePOS server" | Wrong IP/port, server not running, firewall blocking TCP 8090, or network profile is Public. Test `http://IP:8090/api/health` in the tablet browser. |
| "Pairing code is invalid or has expired" | Codes are one-time and last 10 minutes. Generate a fresh code on the main POS. |
| Tablet says "no longer paired" | The device was revoked/deleted in Admin → Devices, or the main POS database was reset. Generate a new code and pair again (on the login screen use **Switch device / re-pair** first). |
| Discovery works but orders don't update live | Wi-Fi sleeping / power saving or IP changed. Give the PC a fixed IP; keep the tablet's Wi-Fi always-on; the app auto-reconnects and shows Online/Offline in the header. |

### 5.6 Browser on a tablet (alternative)

Any modern browser on the tablet can open `http://192.168.1.20:8090/?mode=tablet` and pair the same way. The native app is still recommended: it bundles the UI locally so it opens and queues actions even when the server is unreachable at launch.

---

## 6. Printers

Recommended setup: one **receipt/bill** printer at the cashier, one **bar** printer (tickets) and optionally one **kitchen** printer. Configure in **Admin → 🏪 Shop & printers** and press **Save**. Use **Test print** on each card.

### A. Network thermal printer (Wi-Fi / Ethernet, ESC/POS, usually port 9100)

1. Give the printer a fixed IP in the router (DHCP reservation), e.g. `192.168.1.50`.
2. Printer card → **Mode: Network thermal printer (TCP 9100)**, Host `192.168.1.50`, Port `9100`, paper width `32` (58 mm) or `42`–`48` (80 mm).
3. Save → **Test print**. The job is sent directly by the server: status shows `printed` or `failed` with the error (in the printer's test result toast / Print jobs).
4. Receipts also pulse the cash drawer pin (`ESC p`) on network/Windows printers.

The PC must be able to reach the printer IP (same router). For printers that only support vendor SDKs/Bluetooth, use the Windows queue or browser mode instead.

### B. USB printer via a Windows printer queue

1. Install the printer in Windows (Settings → Bluetooth & devices → Printers & scanners) and note its queue name (e.g. `POS-80`). The generic/ESC-POS driver is fine.
2. Printer card → **Mode: Windows printer queue (USB)**, **Windows printer name** = `POS-80`, width 42 (80 mm) or 32 (58 mm).
3. Save → **Test print**.

### C. Browser fallback (any printer, PDF, no driver setup)

1. Leave **Mode: Browser preview (fallback)** (the default; other modes also fall back here only for jobs left pending).
2. When a ticket/bill/receipt is created, the main POS window shows a print popup with a 58/80 mm preview as soon as no other dialog is open (or when you click the **🖨️ badge** in the top bar).
3. Press **🖨️ Print** → your system print dialog opens → choose the receipt printer (set paper size 80 mm / 58 mm, margins minimal) or *Microsoft Print to PDF* / *Save as PDF*.
4. **Skip** marks the job skipped; **Mark failed** records a failure note.

Print jobs are stored in SQLite, so a pending job is never lost if the main POS window was closed. A failed network print never blocks a ticket — it still appears on the KDS and can be reprinted there (KDS → **Reprint ticket**) or the bill from the floor (**Request bill** again). Every reprint is a new job and is written to the audit log.

---

## 7. Daily operation

- **Opening:** start `CafePOS.exe` (or `START_WINDOWS.bat`), sign in, check the Online badge and the Devices page (tablets show Online).
- **Service:** Floor → tap table → open/guests → add items from the menu → options modal → **Add to bill** → **Send to Bar / Kitchen** → bar/kitchen marks **Ready** → **Served** → **Request bill** → **Checkout** (discount, cash/card/GCash, change) → receipt prints. Floor shows the table available again.
- **Closing:** Reports → pick today → check the X-reading → **Close day (Z)**. Export JSON/CSVs if wanted. The Z archive is immutable.
- **Backup:** close the app and copy the data folder (`data\` or `%LOCALAPPDATA%\CafePOS\`). Keep a daily copy on a USB drive or cloud folder.
- **Updates:** stop the app, replace the `CafePOS` folder (keep the data folder), start again. The database schema is versioned in `settings.schema_version`.
- **Moving to a new PC:** install CafePOS, close it, copy the old data folder over the new one, connect printers/tablets again using the new PC IP (or keep the same IP via DHCP reservation).

---

## 8. Troubleshooting

| Problem | Likely cause / fix |
|---|---|
| Main POS window doesn't open | Port 8090 in use (`netstat -ano | findstr 8090`) — start with `--port 8091` or stop the other program. Or open the printed URL manually in Edge/Chrome. |
| Other PCs/tablets can't open `http://IP:8090` | Firewall (run `allow_firewall.bat` as admin), network profile Public, different subnet, or Wi-Fi client isolation. |
| Tablet keeps showing Offline | PC IP changed (set a DHCP reservation), Wi-Fi sleep/power saving on the tablet, firewall UDP/TCP missing. Check `http://IP:8090/api/health` in the tablet browser. The app retries every few seconds. |
| "This bill was changed on another device" | Normal optimistic-lock conflict: someone else updated the same bill first. The latest bill is already on screen — review and repeat the action. |
| "Sync conflicts" dialog after reconnecting | A queued offline action could not be applied (e.g. the bill was already paid). The list explains each skipped action; the screens are refreshed to the server's state. |
| Printed receipt is garbled | Wrong paper width or code page. Use ESC/POS mode, width 32 for 58 mm / 42–48 for 80 mm; avoid printers that need a vendor driver in network mode (use Windows queue mode). |
| Print popup doesn't appear on main POS | It only appears on the device paired as **main_pos** (the host PC) with a staff signed in, when no other dialog is open. Click the 🖨️ badge in the top bar. Check printer mode is **Browser preview**. |
| Forgot a PIN / locked out | Stop the app and run `python scripts/reset_pin.py --list`, then `python scripts/reset_pin.py --staff Admin --pin 1234` (use `--data-dir` for the packaged exe's `%LOCALAPPDATA%\CafePOS`). |
| Need to start over (demo) | Close the app, delete the data folder, start again — the demo café is re-seeded. |
| Time on receipts wrong | Fix the Windows clock/time zone; all timestamps are local wall-clock time. |

---

## 9. Firewall & port summary

| Port | Proto | Direction | Where | Purpose |
|---|---|---|---|---|
| 8090 | TCP | Inbound (LAN) | Main POS PC | Web UI, REST API, WebSocket `/ws` |
| 47800 | UDP | Inbound (LAN broadcast) | Main POS PC | Auto-discovery responder |
| 9100 (or printer's port) | TCP | Outbound (LAN) | Main POS PC → printer | Raw ESC/POS printing in Network mode |
| ephemeral | UDP | Outbound broadcast → unicast reply | Tablet | Discovery request (receives reply on the same ephemeral port) |
