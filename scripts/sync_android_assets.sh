#!/usr/bin/env bash
# Copy the shared web UI into the Android app's assets (the APK bundles the UI so it
# can open and queue actions even when the main POS is unreachable).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/server/static"
DST="$ROOT/android/app/src/main/assets/www"
rm -rf "$DST"
mkdir -p "$DST"
cp -R "$SRC/." "$DST/"
echo "Synced web UI -> $DST"
find "$DST" -type f | wc -l | xargs echo "Files:"
