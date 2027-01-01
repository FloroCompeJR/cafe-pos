# CafePOS — Extra Features Guide (v1.2)

This guide covers the seven features added in **v1.2.0**:

1. [Customer display (second screen)](#1-customer-display-second-screen)
2. [Remote screen — VNC over LAN](#2-remote-screen--vnc-over-lan)
3. [Automatic database backup](#3-automatic-database-backup)
4. [Push updates from GitHub](#4-push-updates-from-github)
5. [Themes & Night mode](#5-themes--night-mode)
6. [Customizable notification tones](#6-customizable-notification-tones)
7. [Telegram bot notifications (orders, sales, voids)](#7-telegram-bot-notifications)

All of them work **entirely on the shop LAN** except #4 and #7, which need internet on the main POS PC.

| Customer display — live bill | Customer display — thank you + change |
|---|---|
| ![Customer display bill](screenshots/18_customer_display_bill.png) | ![Customer display thanks](screenshots/19_customer_display_thanks.png) |

| Night mode — floor plan | Sound & tone settings |
|---|---|
| ![Night mode floor](screenshots/20_night_floor.png) | ![Sounds](screenshots/21_sounds_tones.png) |

| Admin — Display & remote (VNC) | Admin — Updates from GitHub |
|---|---|
| ![Admin remote](screenshots/22_admin_display_remote.png) | ![Admin updates](screenshots/23_admin_updates.png) |

| Admin — Telegram bot | Admin — Backups |
|---|---|
| ![Admin telegram](screenshots/24_admin_telegram.png) | ![Admin backup](screenshots/25_admin_backup.png) |

---

## 1. Customer display (second screen)

Show customers what is being ordered on a second monitor, a TV or a spare tablet.

**Setup (main POS):** Admin → **📺 Display & remote** → tick **Enable customer display** → Save.
Copy the link shown (e.g. `http://192.168.1.20:8090/display?key=…`) and open it on the customer-facing screen in fullscreen (F11).

- **Welcome screen** — shop name + your *welcome text* while no bill is active.
- **Live bill** — as soon as staff open a table/bill on any device (or open Checkout), the display switches to that bill: items, sizes, milk/syrup modifiers, notes (e.g. “no whip”), seats, and the running subtotal / discount / VAT / **TOTAL**. It updates instantly as items are added or voided.
- **Thank-you screen** — after payment it shows “Thank you!”, the total, the **change due** and a countdown back to the welcome screen (duration configurable, default 15 s). Tap the staff device's back-to-floor button earlier to clear it.
- Works on any browser/tablet on the Wi-Fi; reconnects automatically (WebSocket + polling fallback). The link contains a secret key — press **🔄 New link** to revoke an old link at any time.
- Customise the **welcome text**, **thank-you text** and **duration** in the same screen.

Tip: in the POS app, **staff menu → 📺 Customer display** opens the display page on the current device (useful for testing).

---

## 2. Remote screen — VNC over LAN

See and control the main POS PC from a browser on the shop Wi-Fi (the bundled **noVNC** client is served by CafePOS at `/vnc`).

1. Install a VNC server on the **main POS PC** and set a password:
   - Windows: **TightVNC** (or UltraVNC/RealVNC). In TightVNC *Admin properties*, allow **loopback connections** and set a password.
   - macOS (dev): System Settings → Sharing → Screen Sharing.
   Keep the default port **5900**. Bind it to localhost only — CafePOS proxies access so the VNC port never has to be exposed on the Wi-Fi.
2. In CafePOS: Admin → **📺 Display & remote** → tick **Enable remote screen (VNC) access**, host `127.0.0.1`, port `5900` → Save → **🔌 Test VNC connection** (should say “A VNC server answered”).
3. On any admin/manager device open `http://<pc-ip>:8090/vnc` (or the *Open remote screen page* button).
4. Enter an **Admin/Manager PIN** (and the VNC password if you set one) → **Connect to remote screen**.

Security: only Admin/Manager PINs can create a session; the server issues a 10-minute session token and pipes WebSocket ⇄ TCP (`/vnc/ws`). Sessions are revoked when VNC access is turned off or the server restarts. Use the toolbar for Fullscreen / Disconnect.

---

## 3. Automatic database backup

Admin → **💾 Backup**

- **Automatic**: enabled by default — a consistent online snapshot of the SQLite database is written every **60 minutes** (configurable) to `<data folder>/backups/cafepos-backup-YYYYMMDD-HHMMSS.db`. Safe while staff keep selling (uses SQLite's online backup API, WAL-friendly).
- **Retention**: keeps the newest **14** backups (configurable 1–100); older ones are pruned automatically. Failed backups are written to the audit log and never stop the schedule.
- **Manual**: press **💾 Back up now** any time. Each backup is listed with its size; press **⬇ Download** to save a copy (to a USB drive / cloud folder).
- **Restore**: stop CafePOS, copy the chosen backup over `cafepos.db` in the data folder (delete `cafepos.db-wal` and `cafepos.db-shm` if present), start CafePOS.
- Data folder: `./data` when run from source, `%LOCALAPPDATA%\CafePOS` for the packaged Windows app (or the folder given with `--data-dir`).

---

## 4. Push updates from GitHub

Admin → **🔄 Updates**

- CafePOS checks the latest published **GitHub Release** of `FloroCompeJR/cafe-pos` (repo configurable) using the `VERSION` in `server/config.py`. Results are cached for 10 minutes; an automatic check also runs shortly after startup.
- The tab shows: current version, latest version, release notes from the changelog, and the downloadable files with sizes.
- **Packaged Windows app (`CafePOS.exe`)**: when an update exists, press **⬇️ Download & install**. CafePOS downloads `CafePOS-Windows-vX.Y.Z.zip`, verifies it, writes a small PowerShell updater, closes itself, replaces the program files (your data in `%LOCALAPPDATA%\CafePOS` is untouched) and starts the new version again. If something fails, the old version stays in place and the downloaded zip is kept under `<data>/updates/`.
- **Other platforms / dev**: the tab lets you download any release asset (Windows ZIP or Android APK) into `<data>/updates/`, or open the release on GitHub. Replace the files manually.
- **Tablets**: install the new `CafePOS-Tablet-vX.Y.Z.apk` from the same release page (each release always attaches both the APK and the Windows ZIP — see [RELEASING.md](RELEASING.md)).

---

## 5. Themes & Night mode

- **☀️ Day** — the default warm coffee look.
- **🕯️ Warm dim** — softer sepia, easier on the eyes in the evening.
- **🌙 Night** — a full dark mode for low-light rooms and to reduce screen glare at night.

Change it per device: tap the **theme button** (☀️/🕯️/🌙) in the top bar to cycle Day → Warm dim → Night; right-click it (or staff menu → **🎨 Appearance & theme**, or the Theme button on the login screen) to pick from a visual chooser. The choice is saved on that device only (`localStorage`), applies instantly across floor, orders, KDS, checkout, reports, admin, modals and the PIN screen, and does not affect other devices.

---

## 6. Customizable notification tones

Each device can play its own tone for live events — no sound files needed (tones are synthesised with WebAudio and work offline).

Open the **staff menu → 🔔 Sounds & tones**:

| Event | Default |
|---|---|
| 🔥 New ticket sent to bar / kitchen | Chime |
| ✅ Item or ticket marked ready (from the KDS) | Ding |
| 💰 Sale completed / paid | Success arpeggio |
| 🧾 Bill requested | Bell |
| ⚠️ Item voided / comped or bill voided | Off (Alert buzz) |

For each event choose **On/Off** and a tone: Chime, Ding, Bell, Success arpeggio, Alert buzz, Marimba, Soft knock or Silent. Master switch + volume slider (0–100%). Press **▶ Test** or change the tone to preview it immediately; **💾 Save tones** stores the settings on that device.

Notes: sounds play on the devices that receive the WebSocket event (e.g. KDS tablets hear new tickets, the cashier hears sales); the device that made the action skips the sound to avoid double beeps. Browsers need one tap/click on the page before audio is allowed — the first interaction unlocks it.

---

## 7. Telegram bot notifications

Get a Telegram message for **every new order**, **every completed sale** and **every void/comp** — on your phone, anywhere.

**One-time setup**

1. In Telegram, chat with **@BotFather** → send `/newbot` → choose a name → copy the **bot token** (`123456789:AA…`).
2. Send a message to your bot (or add it to a group and send a message there).
3. Find the **chat id**: message **@userinfobot** (it replies with your numeric id), or open  
   `https://api.telegram.org/bot<token>/getUpdates` and look for `"chat":{"id":…}`. Group ids start with `-100…`.
4. In CafePOS: Admin → **🔔 Telegram** → tick **Enable Telegram notifications**, paste the **bot token** and **chat ID**, choose which events you want, **💾 Save Telegram settings**, then **📨 Send test message**. You should receive “✅ CafePOS test notification …” within a second or two.

**What the messages contain**

- **New order** — shop name, bill number, table or takeaway, guests, server, note.
- **Sale completed** — receipt number, table, item summary with modifiers, total, discount, each payment method + amount, change, cashier.
- **Void / comp** — item, quantity, value, bill number, table, reason, who voided it and who approved it (bill voids too).

**Reliability**

- Messages are stored in the `notify_queue` table **in the same transaction as the order/sale**, so nothing is lost if the internet drops: a background worker sends them when possible.
- Failed sends retry up to **3 attempts** (after 30 s and 120 s) and then show as **failed** with the error in the Admin → Telegram list. If notifications are disabled, queued messages wait until you enable them again.
- The bot token is never sent back to browsers (only a masked hint like `••••ghij`); leave the token field blank when editing other settings to keep the saved token.
- Toggle events individually (New order / Sale completed / Void-comp). “Send test message” works even before enabling.

---

## 8. About screen (credits, legal & licenses)

Open **ℹ️ About** from the login screen (*About* link under the demo-PIN hint), the staff menu (**ℹ️ About CafePOS**), the Admin footer link, or the pairing screen. It shows:

- **Coffee Shop POS**, the app version (from `server/config.py`), and:
- **Developed by** Floro Compe Jr. · **Email:** orolfcompe@gmail.com · **GitHub:** github.com/FloroCompeJR
- **── Legal ──** copyright line (`© 2027 Floro Compe Jr. All rights reserved.`), the no-copying/modification/resale notice and the “as is, without warranty” disclaimer, plus the software license (Proprietary — All rights reserved).
- **📄 Open-source licenses** button: FastAPI (MIT), Starlette/Uvicorn/websockets (BSD-3-Clause), Pydantic (MIT), **noVNC (MPL-2.0)**, SQLite (Public Domain), Python (PSF-2.0), Android WebView (Apache-2.0), PyInstaller (GPL-2.0 with bootloader exception) — with links and what each is used for.

Other places the credit appears: the login and pairing screens (small `© 2027 … · vX.Y.Z · About` line), the bottom of the Admin screen, and the terminal:

```bash
python run.py --about      # prints the boxed About / credits / legal block
```

Developer details live in **one place** — `DEVELOPER_NAME`, `DEVELOPER_EMAIL`, `DEVELOPER_GITHUB`, `COPYRIGHT_YEAR`, `APP_TAGLINE` in `server/config.py`; `/api/about` and the About dialog read from there (a cached copy + built-in fallback keep the dialog working offline). Legal files: [LICENSE](../LICENSE) and [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md).

| About — Day theme | About — Night theme |
|---|---|
| ![About day](screenshots/29_about_day.png) | ![About night](screenshots/31_about_night.png) |

| Open-source licenses | Login screen credit |
|---|---|
| ![Licenses](screenshots/30_about_licenses.png) | ![Login credit](screenshots/33_login_credit.png) |

---

## Quick troubleshooting

| Symptom | Fix |
|---|---|
| Customer display says “Display link not valid / turned off” | Enable it in Admin → Display & remote and copy the current link (old links stop working after 🔄 New link). |
| Customer display doesn’t change when a bill is opened | The display follows the **most recently opened bill** on any staff device — open the table (or Checkout) after enabling the display. Screens refresh on their own; the display reconnects automatically. |
| `/vnc` says the connection ended | The VNC server isn’t running or not accepting loopback/LAN connections. Run **Test VNC connection** in Admin; in TightVNC enable *Allow loopback connections* and set a password. |
| Update tab shows an error | The PC is offline or GitHub is unreachable — check the internet; you can still download the release from the GitHub page. |
| Telegram test fails with “Unauthorized” / “chat not found” | Wrong bot token, or you never messaged the bot / wrong chat id (group ids include the leading `-`). Send a message to the bot, recheck `getUpdates`, and enable the bot in the group if it’s a group. |
| No sound on a device | Tap the screen once (browser audio unlock), make sure **Sounds enabled** is ticked and the event is On with a non-silent tone. |
| Backup folder location | `<data folder>/backups` — shown at the top of Admin → Backup. |
