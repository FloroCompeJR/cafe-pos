# ☕ CafePOS — Coffee Shop Point of Sale (LAN: Windows main POS + Android tablets)

A complete, offline-first point-of-sale system built for a coffee shop with **table-based ordering**, in the spirit of a restaurant POS:

- **Main POS (Windows PC)** — central server + database, floor/table map, order taking, barista/kitchen display, checkout, receipt/bill/ticket printing, reports & Z-reading, menu/table/staff/device manager, and printer controller.
- **Order tablets (Android, 2+)** — lightweight native app that bundles the same touch UI and connects to the main POS over the shop's Wi-Fi. Auto-discovers the server, takes orders with coffee modifiers, sends tickets in real time, and **keeps queuing actions while Wi-Fi is down**, syncing them when it returns.
- **No internet or cloud required.** Everything runs on a local router/LAN. (Optional internet is only needed to download dependencies / build tools.)

**Developed by Floro Compe Jr.** · orolfcompe@gmail.com · [github.com/FloroCompeJR](https://github.com/FloroCompeJR)
© 2027 Floro Compe Jr. All rights reserved. See [LICENSE](LICENSE) (proprietary) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). The app shows this in **ℹ️ About** (login screen, staff menu, Admin footer, or `python run.py --about`).

## ⬇️ Download (latest release)

Every new version is built automatically by GitHub Actions and attached to the **Releases** page:

**➡️ https://github.com/FloroCompeJR/cafe-pos/releases/latest**

| What | File | Notes |
|---|---|---|
| Android order tablet / KDS | `CafePOS-Tablet-v1.3.0.apk` | Copy to the tablet and install (Android 8+). Also in `artifacts/`. |
| Windows main POS | `CafePOS-Windows-v1.3.0.zip` | Unzip the whole folder, run `CafePOS.exe`; right-click `allow_firewall.bat` once (admin). |
| Release notes | on the release page | Extracted from [`docs/CHANGELOG.md`](docs/CHANGELOG.md). |

**Adding features? Every feature update gets a new version and fresh downloads:**

```bash
python scripts/bump_version.py minor --notes "What's new in this version"
git add -A && git commit -m "CafePOS v1.2.0 — new features" && git push
# GitHub Actions tests, builds the APK + Windows ZIP and publishes Release v1.2.0 automatically.
```

See **[docs/RELEASING.md](docs/RELEASING.md)** for the full versioning/release guide.

> New project? Read **[docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md)** for the step-by-step Windows + firewall + tablet pairing guide.
> Architecture, wire protocols and design rationale: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**. Database: **[docs/DATABASE.md](docs/DATABASE.md)**. Version history: **[docs/CHANGELOG.md](docs/CHANGELOG.md)**.

---

## ✨ Features

### Table map & bills
- Visual floor plan grouped by zone (Indoor / Window / Patio) with live states: **Available · Occupied · Bill requested** (table cards show guests, items, running total, elapsed time, server).
- Open a table with guest count, create takeaway/counter orders, add a bill note.
- **Transfer** a bill to a free table, **merge** one bill into another, **split** a bill by item or by seat onto another table or a new takeaway bill.
- Optimistic locking on every bill (`rev`): if two devices edit the same bill, the second gets a clear **conflict warning** and the latest state instead of silently overwriting.

### Coffee menu & modifiers
- Categories seeded for a coffee shop: **Espresso, Pour-Over, Cold Brew, Non-Coffee, Pastries, Kitchen** (editable).
- Modifier groups with single/multi selection, required/optional and max limits: **Size** (12/16/20 oz), **Temperature** (Hot/Iced), **Milk** (Oat +40, Almond +40, Soy +30…), **Extra Shots**, **Sweetness**, **Ice Level**, **Syrups**, **Whipped Cream**, **Warmed?**, sandwich/pasta add-ons.
- Quick note chips (*Extra hot, Less ice, No foam, Decaf, Split in 2 cups…*) plus free-text notes.
- Add-ons priced live; required groups are enforced by the server too.

### Order lifecycle
- Items are **Held** until the server presses **Send to Bar / Kitchen**; drinks and food can also be fired separately (hold/fire courses). Each fire creates per-station tickets with daily ticket numbers.
- **Bar / Kitchen display (KDS)**: tickets by station with elapsed timers (green → amber → red), per-item and per-ticket **Ready / Served**, **Reprint**.
- **Void / Comp** an item requires a Manager/Admin session or a **manager PIN** (with reason, logged who approved). Whole-bill void also requires manager approval.
- 86-ing / editing menu, adding tables, staff PINs, pairing codes — all in Admin.

### Checkout (main POS, or any device signed in as Cashier/Manager/Admin)
- Discounts: % or fixed amount with reason (presets 5/10/20%), audit-logged.
- Tax (inclusive / exclusive / none) and service charge — rates are **snapshotted when a bill opens**, so changing settings never rewrites open bills.
- Split payments: **Cash** (quick-tender buttons + live change calculator), **Card**, **GCash**, **E-Wallet**, **Other** with reference numbers; partial payments allowed.
- Receipt printed on completion; customer bill printed on request; change due shown large; receipt copy reprintable from Reports.

### Reporting & exports
- Live **X-reading**: net/gross sales, orders, average ticket, discounts, service charge, tax, collected, voids/comps (count + value), payment breakdown, order types, sales by hour, top items, **top modifiers**, sales by category, void/comp log, discount log, open bills not yet counted.
- **Close day (Z-report)** archives an immutable snapshot per business date.
- **Last 7 days** summary + list of bills with receipt viewer.
- Exports: **JSON**, **report CSV**, **sales CSV**, **item-sales CSV**. Print Z-report from the browser.

### Printing
- Three printer channels: **Receipt/Bill**, **Bar tickets**, **Kitchen tickets**.
- Modes per channel:
  - `network` — raw ESC/POS over TCP (most Wi-Fi/Ethernet thermal printers, port 9100),
  - `windows` — raw ESC/POS to a Windows printer queue (USB printer shared as a queue),
  - `browser` — print popup on the main POS with a 58/80 mm preview → system print dialog/PDF fallback,
  - `off` — disabled.
- Print jobs are queued in the database (`print_jobs`), so jobs survive restarts; network/Windows jobs print immediately, browser jobs stay pending until the main POS prints and acknowledges them. Test page per channel in Admin → Shop & printers.

### Roles & devices
- Staff roles with unique 4–6 digit PINs: **Admin**, **Manager**, **Cashier**, **Server**, **Barista** (KDS-only). PINs are PBKDF2-HMAC-SHA256 hashed.
- Navigation and actions adapt to the role; sessions expire after 12 hours; lock/switch user button.
- **Device pairing**: the main POS issues a one-time 6-digit code (valid 10 minutes). A tablet redeems it for its own device token and gets a friendly name (`Tablet-1`, `Tablet-2`…). Devices can be renamed, revoked or deleted at any time.
- Dedicated **KDS devices** can drive a bar/kitchen screen with no staff session (pair as *KDS display*).

### Offline protection on tablets
- The tablet app bundles the full UI locally and caches the last snapshot in `localStorage`, so it opens and shows the floor even before connecting.
- While offline, action buttons queue **add item / edit / remove / send / mark ready / bill request / discount / void** as idempotent actions with a stable `action_id`.
- On reconnect the queue is replayed in order. If a queued action can no longer apply (e.g. the bill was already paid or changed), the tablet shows a **Sync conflicts** dialog explaining what was skipped and refreshes with server state. Add-item actions always merge safely with a warning.
- Payments/checkout and table (re)assignment require a connection so money is never taken against stale state.

### LAN auto-discovery & realtime sync
- UDP broadcast discovery on port **47800** (`{"cafepos":"discover","v":1}` → server replies with name, IP, port, version). The Android app broadcasts on every interface and lists found servers for one-tap connect. Manual `http://IP:8090` entry is the fallback.
- WebSocket `/ws` pushes the full live snapshot on every change (tables, bills, tickets, menu, settings) to all devices — typically < 100 ms on a LAN.
- Connection status is always visible: green *Online*, amber *Connecting…*, red *Offline* + queue count.

---

### Customer display, remote screen, backups, updates, themes, tones & Telegram (v1.2)

- **📺 Customer display (second screen)** — open `/display?key=…` on a spare monitor/TV/tablet: welcome screen, the live bill being taken (items, modifiers, notes, running totals) and a thank-you screen with change due after payment. Enable + copy the link in **Admin → Display & remote**. Details: [docs/FEATURES.md](docs/FEATURES.md#1-customer-display-second-screen).
- **🖥 Remote screen (VNC over LAN)** — bundled **noVNC** at `/vnc`: an Admin/Manager enters their PIN and controls the main POS PC from any browser on the shop Wi-Fi (works with TightVNC / UltraVNC / macOS Screen Sharing; authenticated WebSocket→TCP proxy, 10-minute sessions).
- **💾 Automatic database backups** — consistent SQLite snapshots every 60 min (configurable), retention of the newest 14, **Back up now** + one-click download in **Admin → Backup**; restore instructions included.
- **🔄 Push updates from GitHub** — **Admin → Updates** checks the latest GitHub Release, shows notes and assets, downloads the Windows ZIP and (packaged `CafePOS.exe`) installs it, restarts and keeps all data. Tablets get the new APK from the same release.
- **🎨 Themes & Night mode** — Day, **Warm dim** and **🌙 Night** (full dark mode), per device, one tap from the top bar (right-click or staff menu → Appearance for the visual picker).
- **🔔 Customizable notification tones** — per-device WebAudio tones for new tickets, ready items, completed sales, bill requests and voids: 8 tones, volume, on/off per event, test buttons (staff menu → Sounds & tones).
- **📨 Telegram bot notifications** — every new order, completed sale and void/comp is sent to your Telegram bot/chat (offline queue + retries, per-event toggles, test message, masked token). Setup in **Admin → Telegram**.

Full setup + troubleshooting for all seven: **[docs/FEATURES.md](docs/FEATURES.md)**.

### 📸 Screenshots (from the automated walkthrough in `docs/screenshots/`)

| Main POS — floor plan | Order taking with coffee modifiers |
|---|---|
| ![Floor plan](docs/screenshots/02_floor.png) | ![Order taking](docs/screenshots/04_order_bill.png) |

| Bar / Kitchen display | Checkout with split payment & change |
|---|---|
| ![KDS](docs/screenshots/05_kds.png) | ![Checkout](docs/screenshots/06_checkout.png) |

| X / Z reports | Admin → devices & pairing codes |
|---|---|
| ![Reports](docs/screenshots/08_reports.png) | ![Devices](docs/screenshots/10_admin_devices.png) |

| Tablet offline queue | Sync-conflict dialog after reconnect |
|---|---|
| ![Offline queue](docs/screenshots/15_tablet_offline_queued.png) | ![Sync conflict](docs/screenshots/16_tablet_sync_conflict.png) |

| Customer display — live bill | Customer display — thank you + change |
|---|---|
| ![Customer display bill](docs/screenshots/18_customer_display_bill.png) | ![Customer display thanks](docs/screenshots/19_customer_display_thanks.png) |

| Night mode | Admin — Updates from GitHub |
|---|---|
| ![Night mode](docs/screenshots/26_night_order.png) | ![Updates](docs/screenshots/23_admin_updates.png) |

More: login, modifier modal, customer bill print preview, payment-complete screen, admin menu & printers, tablet pairing, phone layout — all in [`docs/screenshots/`](docs/screenshots/).

---

## 🚀 Quick start (development / macOS / Linux / Windows from source)

Requirements: **Python 3.11+** (3.12 recommended on Windows) and a modern browser (Chrome or Edge recommended).

```bash
cd cafe-pos
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py                      # opens http://127.0.0.1:8090/?mode=pos in an app window
```

On Windows you can simply double-click **`START_WINDOWS.bat`** (creates the venv, installs dependencies, starts the main POS).

Useful flags: `--port 8090`, `--data-dir D:\CafePOS\data`, `--no-window` (server only), `--no-discovery`, `--no-seed`, `--version`.
The SQLite database is created on first run at `./data/cafepos.db` (or `%LOCALAPPDATA%\CafePOS\cafepos.db` when packaged).

### First login — demo PINs (change them in Admin → Staff)

| Role | PIN | Can do |
|---|---|---|
| Admin | `1234` | Everything |
| Manager | `2468` | Everything + approves voids/comps (also by PIN) |
| Cashier | `1111` | Orders, discounts, checkout, KDS |
| Server | `3333` | Open tables, add/fire items, request bill, KDS (no payments) |
| Barista | `2222` | KDS only |

The first run seeds a demo café: 32 products, 11 modifier groups, 12 tables and the staff above.
Use **Admin → Staff** to add real staff and change PINs.

---

## 📱 Android tablets

A ready-to-sideload APK is built at **`artifacts/CafePOS-Tablet-v1.3.0.apk`** (source in [`android/`](android)).

1. Copy the APK to the tablet and install it (allow *Install unknown apps* for the file manager), or `adb install -r artifacts/CafePOS-Tablet-v1.3.0.apk`.
2. On the main POS: **Admin → Devices & pairing** → name it (`Tablet-1`) → **Generate pairing code**.
3. On the tablet: open **CafePOS Tablet** → **🔍 Find main POS on Wi-Fi** (or type `192.168.x.x:8090`) → enter the 6-digit code → **Pair this device**.
4. Sign in with a staff PIN (e.g. Server `3333` for order taking, Barista `2222` for a KDS screen).

Tablets can also just use the browser at `http://<PC-IP>:8090/?mode=tablet` — identical UI.

**Rebuild the APK** (needs JDK 17+ and Android SDK, e.g. Android Studio's):

```bash
./scripts/sync_android_assets.sh          # copies server/static -> android/app/src/main/assets/www
cd android && ./gradlew assembleRelease   # -> app/build/outputs/apk/release/app-release.apk
```

Full Windows firewall + pairing + troubleshooting steps: **[docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md)**.

---

## 🖥 Building the Windows desktop app

On Windows with Python 3.12 and Inno/PyInstaller not required beyond `requirements-dev.txt`:

```bat
packaging\build_windows.bat
```

Output: `dist\CafePOS\CafePOS.exe` (+ `_internal\` — ship the whole folder). The exe runs the FastAPI server, opens the main POS window in an Edge/Chrome app frame (fallback: default browser), and starts the UDP discovery responder.
First run on the shop PC: right-click **`packaging\allow_firewall.bat`** → *Run as administrator* (adds Private-profile rules for TCP 8090 and UDP 47800).

---

## 🗂 Project structure

```
cafe-pos/
├── run.py                        # launcher: starts server + opens main POS window
├── START_WINDOWS.bat             # one-click run from source on Windows
├── requirements.txt / -dev.txt
├── server/
│   ├── main.py                   # FastAPI app: REST API, WebSocket /ws, static hosting, broadcasts
│   ├── config.py                 # ports, roles, runtime config
│   ├── db.py                     # SQLite WAL access layer (tx lock, settings, sequences, audit)
│   ├── schema.sql                # full database schema
│   ├── security.py               # PBKDF2 PIN hashing, tokens, pairing codes
│   ├── about.py                  # About/credits/legal text + open-source license list (/api/about, --about)
│   ├── realtime.py               # WebSocket Hub (broadcast, close device)
│   ├── discovery.py              # UDP broadcast discovery responder
│   ├── static/                   # shared web UI (main POS + tablets + KDS)
│   │   ├── index.html
│   │   ├── display.html          # customer display page (/display) — css/display.css, js/display.js
│   │   ├── vnc.html              # remote screen page (/vnc) — js/vnc.js + vendor/novnc (noVNC, MPL-2.0)
│   │   ├── css/styles.css        # + Day / Warm dim / Night themes
│   │   └── js/{util,sounds,api,about,auth_views,pos_views,more_views,app}.js
│   └── services/
│       ├── auth.py               # PIN sessions, roles/permissions, devices & pairing, staff CRUD
│       ├── menu.py               # categories, products, modifier groups, product↔group links
│       ├── tables.py             # floor tables CRUD
│       ├── orders.py             # bills, items, modifiers, fire/tickets, void/comp, transfer/merge/split, payments, checkout
│       ├── printing.py           # ticket/bill/receipt rendering + ESC/POS transports + print jobs
│       ├── reports.py            # X/Z reports, sales list, CSV/JSON exports
│       ├── settings.py           # shop, tax/service, printer settings
│       ├── state.py              # live snapshot builder pushed over WebSocket
│       ├── display.py            # customer display state + payload
│       ├── backup.py             # automatic/manual SQLite backups + retention
│       ├── updater.py            # GitHub release check, download, Windows self-update
│       ├── remote.py             # VNC session tokens + TCP connectivity check
│       ├── notifications.py      # Telegram bot outbox + retry worker
│       └── seed.py               # demo coffee-shop menu, tables, staff, printers
├── tests/                        # pytest suite (92 tests: API, sync, conflicts, printing, reports, discovery, customer display, backups, updates, VNC proxy, Telegram, About/credits, version consistency)
├── .github/workflows/
│   ├── tests.yml                 # runs pytest on every push / PR
│   └── release.yml               # builds APK + Windows ZIP and publishes GitHub Release for each new version
├── docs/{ARCHITECTURE,DATABASE,SETUP_WINDOWS,FEATURES,RELEASING,CHANGELOG}.md
├── scripts/bump_version.py       # one-command version bump (server, Android, Windows resource, changelog, README)
├── scripts/extract_changelog.py  # release-notes extractor used by CI
├── scripts/reset_pin.py          # staff PIN recovery tool
├── scripts/sync_android_assets.sh
├── android/                      # Android WebView tablet app (Gradle project, Java)
│   └── app/src/main/
│       ├── AndroidManifest.xml
│       ├── java/com/cafepos/tablet/MainActivity.java   # WebView shell + UDP discovery bridge
│       ├── assets/www/           # copy of server/static (synced by scripts/sync_android_assets.sh)
│       └── res/…                 # icon, theme, strings
├── packaging/                    # PyInstaller spec, Windows version_info.txt, build & firewall scripts, WINDOWS_README.txt
├── LICENSE                       # proprietary license (© 2027 Floro Compe Jr.)
├── THIRD_PARTY_LICENSES.md       # open-source components (noVNC MPL-2.0, FastAPI MIT, …)
└── artifacts/CafePOS-Tablet-v1.3.0.apk
```

---

## 🧪 Tests

```bash
pip install -r requirements-dev.txt
pytest -q          # 92 passed
```

The suite covers PIN auth & roles, device pairing/revocation, order & modifier validation, totals with inclusive/exclusive tax + service charge + discounts, optimistic-lock conflicts, idempotent replay of queued actions, void/comp approval, transfer/merge/split, partial & split payments, receipts, KDS flow, WebSocket broadcast to multiple clients, browser & network (fake TCP printer) printing, X/Z reports and exports, UDP discovery, customer display, backups, GitHub updater, VNC proxy, Telegram notifications, and version consistency across server / Android / Windows resource / changelog.

---

## 🔐 Security notes (read before going live)

- Designed for a **trusted private shop LAN**. Traffic is HTTP/WebSocket (not TLS) so that tablets can reach the PC without certificate setup. Keep the shop Wi-Fi on a private network with a strong password; do **not** port-forward 8090/47800 to the internet.
- Change all demo PINs (Admin → Staff). Use a manager PIN that only managers know — it authorises voids and comps.
- Device tokens are random 256-bit secrets stored on each tablet; revoking a device in Admin immediately invalidates it and closes its WebSocket.
- Back up the database regularly by copying the `data` folder (`cafepos.db*`) while the app is closed — or use Reports → exports.

---

## 📋 Scope & known limits

- Single main POS host (one SQLite database). Multiple tablets connect to it; there is no multi-branch sync.
- Receipt/ticket text is ASCII-safe (`PHP 1,250.00` on thermal prints; `₱` in the UI) because ESC/POS code pages lack `₱`. PDF output uses the browser's *Save as PDF* from the print dialog.
- No kitchen stock/inventory deduction or recipe management (menu availability is edited manually; products can be hidden with *Hide*).
- No refunds after checkout — void items before paying; a paid bill cannot be re-opened (void/refund flow is intentionally out of scope for v1.0).
- Business date is the calendar date; bills opened before midnight keep counting on the date they were opened, even if paid after midnight.
- Android app requires Android 8.0+ (API 26) and targets Android 14 behaviour (cleartext HTTP allowed for LAN).

---

## 📚 Documentation

- [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md) — Windows installation, build, firewall rules, Android pairing steps, printers, backups, troubleshooting
- [docs/FEATURES.md](docs/FEATURES.md) — customer display, VNC remote screen, automatic backups, GitHub updates, themes/Night mode, notification tones, Telegram bot
- [docs/RELEASING.md](docs/RELEASING.md) — versioning rules, one-command bump, how GitHub Actions builds and publishes the APK + Windows ZIP
- [docs/CHANGELOG.md](docs/CHANGELOG.md) — version history
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — system architecture, LAN discovery & sync protocols, conflict policy, stack rationale
- [docs/DATABASE.md](docs/DATABASE.md) — tables, money/timestamp conventions, relationships
