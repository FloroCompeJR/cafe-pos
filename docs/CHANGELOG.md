# CafePOS — Changelog

All notable changes to CafePOS are recorded here. The version in `server/config.py`
(`VERSION`) is the single source of truth; `scripts/bump_version.py` keeps the
Android app, Windows version info, this changelog and the README in sync.

<!-- CHANGELOG:NEW -->

## [1.1.1] — 2027-01-01

### Added / Changed
- Windows download zip now includes allow_firewall.bat next to CafePOS.exe (one right-click firewall setup)
- WINDOWS_README updated
- CI release workflow polish


## [1.1.0] — 2027-01-01

### Added / Changed
- GitHub Releases: every new version automatically builds and attaches the Android APK (CafePOS-Tablet-vX.Y.Z.apk) and the Windows app (CafePOS-Windows-vX.Y.Z.zip)
- one-command version bumping with scripts/bump_version.py (server, Android app, Windows version info, changelog, README)
- added docs/RELEASING.md, changelog and version consistency tests


## [1.0.0] — 2027-01-01

### Added
- Initial release: coffee-shop POS with table floor plan, coffee menu & modifiers, bar/kitchen tickets & KDS, checkout (discounts, tax, service charge, split payments, change), receipts & ESC/POS printing (network / Windows queue / browser fallback), X/Z reports & CSV/JSON exports.
- Windows main POS host (FastAPI + SQLite WAL) with LAN auto-discovery (UDP 47800) and realtime WebSocket sync.
- Android tablet app (WebView shell + UDP discovery bridge) with offline action queue, idempotent replay and sync-conflict warnings.
- Role-based PIN login (Admin / Manager / Cashier / Server / Barista), one-time device pairing codes, audit log.
