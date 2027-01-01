# CafePOS — Versioning & Releasing (GitHub downloads)

Every feature update gets a **new version number**, and every new version is built and published automatically by GitHub Actions so the Android APK and the Windows app are always **ready to download from the Releases page**:

**https://github.com/FloroCompeJR/cafe-pos/releases/latest**

| Download | File | Platform |
|---|---|---|
| Tablet / KDS app | `CafePOS-Tablet-vX.Y.Z.apk` | Android 8+ (sideload) |
| Main POS | `CafePOS-Windows-vX.Y.Z.zip` — unzip, keep the folder together, run `CafePOS.exe` | Windows 10/11 64-bit |
| Release notes | shown on the release page (from `docs/CHANGELOG.md`) | — |

The version lives in **one place**: `VERSION` in `server/config.py`.

---

## The simple feature workflow

```bash
# 1. make your code changes (features, fixes, menu tweaks…)

# 2. bump the version — updates everything in one command
python scripts/bump_version.py minor --notes "Added loyalty points; New KDS sound alerts"
#   major → 2.0.0 (big / breaking changes)
#   minor → 1.2.0 (new features)
#   patch → 1.1.1 (small fixes)

# 3. rebuild the local APK you keep in artifacts/ (optional — CI builds its own)
./scripts/sync_android_assets.sh
(cd android && ./gradlew assembleRelease)
cp android/app/build/outputs/apk/release/app-release.apk artifacts/CafePOS-Tablet-v1.2.0.apk

# 4. commit and push to main
git add -A
git commit -m "CafePOS v1.2.0 — loyalty points, KDS sounds"
git push
```

Pushing to `main` triggers **`.github/workflows/release.yml`**:

1. reads `VERSION` from `server/config.py` and checks whether release `v<version>` already exists;
2. if it is new:
   - **Android job** — installs SDK 36, syncs the web UI into `android/app/src/main/assets/www`, runs Gradle `assembleRelease`, renames the APK to `CafePOS-Tablet-v<version>.apk`;
   - **Windows job** — runs the 64 backend tests, builds `dist/CafePOS/CafePOS.exe` with PyInstaller (with `packaging/version_info.txt` embedded), **smoke-tests the packaged exe** (`/api/health` + UI), zips the portable folder as `CafePOS-Windows-v<version>.zip`;
   - **Release job** — extracts the changelog section and publishes GitHub Release `v<version>` with both files attached (`latest`);
3. if the release already exists (e.g. a docs-only push without a version bump), it does nothing — so you can never publish duplicate or half-bumped releases.

You can also run the workflow manually from **Actions → Release (APK + Windows EXE) → Run workflow** (it only builds if the current version has no release yet).

`.github/workflows/tests.yml` runs the test suite on every push/PR as an extra check.

---

## What `scripts/bump_version.py` updates

| File | Change |
|---|---|
| `server/config.py` | `VERSION = "x.y.z"` (single source of truth; `/api/health`, `/api/info`, the pairing info and the UI use it) |
| `android/app/build.gradle` | `versionName 'x.y.z'` and `versionCode` +1 (Android requires an increasing integer) |
| `packaging/version_info.txt` | Windows `.exe` file/product version resource |
| `docs/CHANGELOG.md` | new `## [x.y.z] — YYYY-MM-DD` section at the top with your `--notes` |
| `README.md` | artifact filenames `CafePOS-Tablet-vX.Y.Z.apk` / `CafePOS-Windows-vX.Y.Z.zip` |
| `artifacts/` | renames `CafePOS-Tablet-v<old>.apk` → `CafePOS-Tablet-v<new>.apk` if present |

`tests/test_version.py` fails the build if any of these drift apart, so a release can never ship with mismatched version numbers.

Useful commands:

```bash
python scripts/bump_version.py show            # print current version
python scripts/bump_version.py patch --notes "Fixed receipt alignment"
python scripts/bump_version.py minor --notes "Feature A; Feature B"
python scripts/bump_version.py major --notes "Rewritten checkout"
python scripts/extract_changelog.py --version 1.2.0   # preview release notes
```

> Tip: for a thorough local check before pushing run `python -m pytest -q` (92 tests). Building the Windows exe locally needs Windows: `packaging\build_windows.bat`; CI does it for you otherwise.

---

## Manually building / testing locally

```bash
# macOS / Linux / Windows from source — desktop-style window + server
python run.py --data-dir ./demo-data

# packaged executable (macOS/Linux build with PyInstaller — same spec as Windows)
python -m PyInstaller --noconfirm --clean packaging/cafepos.spec
./dist/CafePOS/CafePOS --data-dir ./demo-data --port 8090

# Windows (.exe + zip equivalent)
packaging\build_windows.bat
# -> dist\CafePOS\CafePOS.exe ... and dist\CafePOS\ folder to zip

# Android APK
./scripts/sync_android_assets.sh
cd android && ./gradlew assembleRelease
```

---

## Version history

| Version | Highlights |
|---|---|
| **1.3.0** | About screen (developer credits, version, copyright/legal notice, open-source licenses), `/api/about`, `run.py --about`, login credit line, proprietary LICENSE + THIRD_PARTY_LICENSES.md |
| **1.2.0** | Customer display, VNC remote screen over LAN, automatic database backups, GitHub push updates, Day/Warm/Night themes, customizable notification tones, Telegram bot notifications for orders/sales/voids |
| **1.1.1** | Windows download now ships `allow_firewall.bat` inside the folder; clearer Windows README |
| **1.1.0** | GitHub Releases automation (APK + Windows ZIP built and attached on every new version), one-command `bump_version.py`, changelog/version tests |
| **1.0.0** | First release — coffee-shop POS: tables, modifiers, KDS, checkout, printing, reports, tablets with offline queue & LAN discovery |

Full details: [`docs/CHANGELOG.md`](CHANGELOG.md).
