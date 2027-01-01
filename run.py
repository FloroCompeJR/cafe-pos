#!/usr/bin/env python3
r"""CafePOS launcher — starts the local server and opens the main POS window.

    python run.py                       # normal start (Windows PC / macOS / Linux)
    python run.py --port 8090 --host 0.0.0.0
    python run.py --data-dir D:\\CafePOS\data
    python run.py --no-window           # server only (headless)
    python run.py --no-browser          # do not open a window
    python run.py --about               # print credits / version / legal notice
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from server.about import about_text
from server.config import APP_NAME, APP_TAGLINE, DEVELOPER_EMAIL, DEVELOPER_GITHUB, DEVELOPER_NAME, VERSION, RuntimeConfig
from server.discovery import local_ipv4_addresses
from server.main import create_app


def open_pos_window(url: str) -> None:
    """Open the POS in a dedicated app window (Edge/Chrome --app), fallback to browser."""
    if os.name == "nt":
        candidates = [
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ]
    elif sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        candidates = [shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("microsoft-edge")]
    for exe in candidates:
        if exe and Path(exe).exists():
            try:
                subprocess.Popen([
                    exe, f"--app={url}", "--window-size=1440,900", "--user-data-dir=" + str(Path.home() / ".cafepos-window"),
                    "--no-first-run", "--no-default-browser-check",
                ])
                return
            except OSError:
                continue
    webbrowser.open(url)


def _ensure_utf8_console() -> None:
    """Make sure box-drawing characters / accents print on Windows consoles & pipes."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - not a TextIOWrapper / already fine
            pass


def main() -> None:
    _ensure_utf8_console()
    parser = argparse.ArgumentParser(description="CafePOS — coffee shop point of sale")
    parser.add_argument("--host", default="0.0.0.0", help="bind address (default 0.0.0.0 = reachable by tablets on the LAN)")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--data-dir", default=None, help="folder for cafepos.db (default: ./data)")
    parser.add_argument("--discovery-port", type=int, default=47800)
    parser.add_argument("--no-discovery", action="store_true", help="disable UDP auto-discovery responder")
    parser.add_argument("--no-window", action="store_true", help="do not open the POS window")
    parser.add_argument("--no-browser", action="store_true", help="alias of --no-window")
    parser.add_argument("--no-seed", action="store_true", help="do not seed the demo coffee shop on first run")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--about", action="store_true", help="print the About / credits / legal screen and exit")
    args = parser.parse_args()

    if args.version:
        print(f"{APP_NAME} {VERSION}")
        return
    if args.about:
        print(about_text())
        return

    cfg = RuntimeConfig(
        data_dir=Path(args.data_dir) if args.data_dir else RuntimeConfig().data_dir,
        host=args.host,
        port=args.port,
        discovery_enabled=not args.no_discovery,
        discovery_port=args.discovery_port,
        seed_demo=not args.no_seed,
    )
    app = create_app(cfg)
    url = f"http://127.0.0.1:{cfg.port}/?mode=pos"
    print("=" * 64)
    print(f"  {APP_NAME} {VERSION} — {APP_TAGLINE}")
    print(f"  Developed by {DEVELOPER_NAME} · {DEVELOPER_EMAIL} · github.com/{DEVELOPER_GITHUB}")
    print(f"  Main POS (this PC):   {url}")
    for ip in local_ipv4_addresses():
        print(f"  Tablets on your Wi-Fi: http://{ip}:{cfg.port}/?mode=tablet")
    print(f"  Data folder:          {cfg.data_dir}")
    print(f"  Auto-discovery UDP:   {'port ' + str(cfg.discovery_port) if cfg.discovery_enabled else 'disabled'}")
    print("=" * 64)

    if not (args.no_window or args.no_browser):
        threading.Thread(target=lambda: (time.sleep(1.8), open_pos_window(url)), daemon=True).start()

    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
