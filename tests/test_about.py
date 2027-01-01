from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from server.about import OPEN_SOURCE, about_payload, about_text, copyright_line
from server.config import (
    APP_TAGLINE,
    DEVELOPER_EMAIL,
    DEVELOPER_GITHUB,
    DEVELOPER_NAME,
    VERSION,
)

ROOT = Path(__file__).resolve().parents[1]


def test_about_payload_has_developer_credentials_and_legal():
    d = about_payload()
    assert d["app"] == "CafePOS" and d["tagline"] == APP_TAGLINE == "Coffee Shop POS"
    assert d["version"] == VERSION
    dev = d["developer"]
    assert dev["name"] == DEVELOPER_NAME == "Floro Compe Jr."
    assert dev["email"] == DEVELOPER_EMAIL == "orolfcompe@gmail.com"
    assert dev["github"] == DEVELOPER_GITHUB == "FloroCompeJR"
    assert dev["github_url"] == "https://github.com/FloroCompeJR"
    assert d["copyright"] == copyright_line() == "© 2027 Floro Compe Jr. All rights reserved."
    assert d["license"] == "Proprietary — All rights reserved"
    legal = " ".join(d["legal"])
    assert "Unauthorized copying, changing, distribution or resale of this software is prohibited without written permission." in legal
    assert 'provided "as is" without warranty of any kind' in legal
    # no password/token/PIN data leaks into the public about payload
    blob = str(d).lower()
    assert "pin" not in blob and "token" not in blob and "password" not in blob


def test_about_lists_open_source_components_with_licenses():
    comps = {c["component"]: c for c in OPEN_SOURCE}
    assert comps["FastAPI"]["license"] == "MIT"
    assert comps["noVNC"]["license"] == "MPL-2.0"
    assert comps["noVNC"]["url"].startswith("https://github.com/novnc/noVNC")
    assert comps["SQLite"]["license"] == "Public Domain"
    for c in OPEN_SOURCE:
        assert c["component"] and c["license"] and c["url"].startswith("https://") and c["use"]


def test_about_endpoints_are_public_and_info_includes_developer(client):
    # works without any authentication (login screen shows the About dialog)
    r = client.get("/api/about")
    assert r.status_code == 200
    d = r.json()
    assert d["version"] == VERSION and d["developer"]["name"] == "Floro Compe Jr."
    info = client.get("/api/info").json()
    assert info["tagline"] == "Coffee Shop POS"
    assert info["developer"]["github"] == "FloroCompeJR" and info["developer"]["email"] == "orolfcompe@gmail.com"
    assert "All rights reserved" in info["copyright"]


def test_about_text_cli_block():
    text = about_text()
    flat = " ".join(text.replace("│", " ").split())
    for needle in ("Coffee Shop POS", f"Version {VERSION}", "Developed by Floro Compe Jr.", "Email: orolfcompe@gmail.com",
                   "GitHub: github.com/FloroCompeJR", "── Legal ──", "© 2027 Floro Compe Jr. All rights reserved.",
                   "prohibited without written permission.", 'provided "as is" without warranty of any kind.'):
        assert needle in flat, needle
    assert text.startswith("┌") and text.rstrip().endswith("┘")


def test_run_py_about_flag_prints_credits():
    # Windows pipes default to cp1252 — decode the child's UTF-8 output explicitly (the launcher
    # reconfigures its stdout to UTF-8, including when its output is redirected).
    proc = subprocess.run(
        [sys.executable, str(ROOT / "run.py"), "--about"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, cwd=str(ROOT),
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert proc.returncode == 0, proc.stderr
    out = " ".join(proc.stdout.replace("│", " ").split())
    assert "Coffee Shop POS" in out and f"Version {VERSION}" in out
    assert "Developed by Floro Compe Jr." in out and "github.com/FloroCompeJR" in out
    assert "All rights reserved." in out and "prohibited without written permission" in out
    assert "WARNING" not in proc.stderr  # no invalid-escape warnings


def test_license_files_exist_and_match_developer():
    lic = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Copyright (c) 2027 Floro Compe Jr." in lic and "All rights reserved." in lic
    assert "Unauthorized copying, changing, modification" in lic and "AS IS" in lic
    assert DEVELOPER_EMAIL in lic and "github.com/FloroCompeJR" in lic
    third = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "MPL-2.0" in third and "noVNC" in third and "FastAPI" in third


def test_run_py_exposes_create_app_for_the_launcher():
    """Regression: run.py must import create_app (used by main()) — `--about` returns earlier."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("cafepos_run_module", ROOT / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert callable(getattr(mod, "create_app", None)), "run.py must import create_app from server.main"
    assert callable(mod.main) and callable(mod.open_pos_window)
