"""GitHub release update checker + downloader + Windows self-updater.

* ``check_for_update`` asks the GitHub Releases API for the latest release of
  ``settings.update_repo`` (default FloroCompeJR/cafe-pos) and compares its tag
  with this build's VERSION.
* ``download_update`` downloads the Windows zip asset into ``<data_dir>/updates``.
* ``install_update`` (packaged Windows exe only) launches a small PowerShell
  script that waits for CafePOS to exit, unzips the new version over the app
  folder and starts it again. Data in %LOCALAPPDATA%\\CafePOS is untouched.

The API base URL is configurable (``settings.update_api_base``) so the flow can
be tested against a local fake GitHub server.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..config import VERSION
from ..db import Database, audit
from ..errors import ApiError, unprocessable
from ..util import now_str

CACHE_TTL_SECONDS = 600
_download_state: dict = {"status": "idle", "asset": "", "error": "", "done_bytes": 0, "total_bytes": 0}
_install_lock = threading.Lock()

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def parse_version(value: str) -> tuple[int, int, int] | None:
    v = str(value or "").strip().lstrip("vV")
    if not SEMVER_RE.match(v):
        return None
    a, b, c = (int(x) for x in v.split("."))
    return a, b, c


def is_newer(candidate: str, current: str) -> bool:
    c = parse_version(candidate)
    cur = parse_version(current)
    if c is None or cur is None:
        return False
    return c > cur


def _settings(conn) -> dict:
    return {
        "repo": (Database.get_setting(conn, "update_repo", "FloroCompeJR/cafe-pos") or "").strip(),
        "api_base": (Database.get_setting(conn, "update_api_base", "https://api.github.com") or "https://api.github.com").rstrip("/"),
        "enabled": Database.get_setting(conn, "update_check_enabled", "1") == "1",
        "last_check": Database.get_setting(conn, "update_last_check", ""),
        "cache": Database.get_json_setting(conn, "update_cache_json", None),
    }


def updates_dir(db: Database) -> Path:
    path = Path(db.path).parent / "updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _http_json(url: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"CafePOS/{VERSION}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace") or "{}")


def normalize_release(data: dict) -> dict:
    tag = str(data.get("tag_name") or "")
    latest = tag.lstrip("vV")
    assets = []
    for a in data.get("assets") or []:
        if not isinstance(a, dict):
            continue
        assets.append({
            "name": str(a.get("name") or ""),
            "size": int(a.get("size") or 0),
            "download_url": str(a.get("browser_download_url") or a.get("url") or ""),
        })
    return {
        "tag": tag,
        "latest": latest,
        "name": str(data.get("name") or tag),
        "notes": str(data.get("body") or ""),
        "html_url": str(data.get("html_url") or ""),
        "published_at": str(data.get("published_at") or ""),
        "prerelease": bool(data.get("prerelease", False)),
        "draft": bool(data.get("draft", False)),
        "assets": assets,
    }


def check_for_update(db: Database, force: bool = False, timeout: float = 8.0) -> dict:
    with db.read() as conn:
        cfg = _settings(conn)
    current = VERSION
    cached = cfg["cache"] if isinstance(cfg["cache"], dict) else None
    if not force and cached and cached.get("repo") == cfg["repo"]:
        try:
            checked = time.mktime(time.strptime(str(cached.get("checked_at") or "")[:19], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            checked = 0
        if checked and time.time() - checked < CACHE_TTL_SECONDS:
            return {**cached, "current": current, "cached": True}
    if not cfg["repo"] or not re.match(r"^[\w.-]+/[\w.-]+$", cfg["repo"]):
        return {"error": "update_repo must look like owner/repository", "current": current, "update_available": False, "checked_at": now_str()}
    url = f"{cfg['api_base']}/repos/{cfg['repo']}/releases/latest"
    result: dict
    try:
        data = _http_json(url, timeout)
        if not isinstance(data, dict) or not data.get("tag_name"):
            raise ValueError("The response is not a GitHub release (no tag_name)")
        rel = normalize_release(data)
        latest = rel["latest"]
        result = {
            "repo": cfg["repo"],
            "current": current,
            "latest": latest,
            "update_available": is_newer(latest, current),
            "name": rel["name"],
            "notes": rel["notes"],
            "html_url": rel["html_url"],
            "published_at": rel["published_at"],
            "assets": rel["assets"],
            "checked_at": now_str(),
            "release_url": f"https://github.com/{cfg['repo']}/releases/tag/{rel['tag']}" if rel["tag"] else rel["html_url"],
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            result = {"error": f"No published release found for {cfg['repo']}", "current": current, "update_available": False, "checked_at": now_str()}
        else:
            result = {"error": f"GitHub API error {exc.code}: {exc.reason}", "current": current, "update_available": False, "checked_at": now_str()}
    except Exception as exc:  # noqa: BLE001 - offline / timeout / bad JSON
        result = {"error": f"Could not check for updates: {str(exc)[:200]}", "current": current, "update_available": False, "checked_at": now_str()}
    result["repo"] = cfg["repo"]
    with db.tx() as conn:
        Database.set_setting(conn, "update_last_check", result["checked_at"])
        Database.set_setting(conn, "update_cache_json", result)
    return {**result, "cached": False}


def cached_update(db: Database) -> dict | None:
    with db.read() as conn:
        data = _settings(conn)["cache"]
    if isinstance(data, dict):
        return {**data, "current": VERSION}
    return None


def choose_asset(assets: list[dict], asset_name: str | None = None) -> dict | None:
    if not assets:
        return None
    if asset_name:
        for a in assets:
            if a.get("name") == asset_name:
                return a
        return None
    if sys.platform == "win32":
        for a in assets:
            n = a.get("name", "").lower()
            if "windows" in n and n.endswith(".zip"):
                return a
    for a in assets:
        if a.get("name", "").lower().endswith(".zip"):
            return a
    return None


def download_update(db: Database, asset_name: str | None = None, timeout: float = 90.0) -> dict:
    """Download the latest release asset (default: the Windows zip) into data/updates."""
    state = check_for_update(db, force=True)
    if state.get("error"):
        raise ApiError(502, "update_check_failed", state["error"])
    asset = choose_asset(state.get("assets") or [], asset_name)
    if not asset or not asset.get("download_url"):
        raise unprocessable(
            "No suitable update asset was found in the latest release"
            + (f" (looking for '{asset_name}')" if asset_name else " (expected a Windows .zip asset)"),
            "asset_not_found",
        )
    safe_name = re.sub(r"[^\w.\-]+", "_", Path(asset["name"]).name) or "CafePOS-update.zip"
    dest = updates_dir(db) / safe_name
    part = dest.with_suffix(dest.suffix + ".part")
    url = asset["download_url"]
    if not url.startswith(("http://", "https://")):
        raise unprocessable("Unsupported asset URL", "invalid_asset_url")
    total = int(asset.get("size") or 0)
    _download_state.update({"status": "downloading", "asset": safe_name, "error": "", "done_bytes": 0, "total_bytes": total})
    done = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"CafePOS/{VERSION}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if done > 300 * 1024 * 1024:
                    raise ValueError("Download is larger than 300 MB — aborting")
                _download_state["done_bytes"] = done
                _download_state["total_bytes"] = total or done
        part.replace(dest)
    except Exception as exc:  # noqa: BLE001
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        _download_state.update({"status": "error", "error": str(exc)[:250]})
        raise ApiError(502, "download_failed", f"Update download failed: {str(exc)[:200]}")
    _download_state.update({"status": "done", "done_bytes": done, "total_bytes": total or done, "path": str(dest)})
    with db.tx() as conn:
        audit(conn, None, "update_downloaded", "update", None, {"asset": safe_name, "size_bytes": done})
    return {"ok": True, "asset": safe_name, "path": str(dest), "size_bytes": done, "release": state}


def can_auto_install() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def build_install_script(pid: int, zip_path: str, app_dir: str, exe_path: str) -> str:
    """PowerShell script that swaps in the new version after the app exits."""
    return f"""# CafePOS self-updater — generated by the app. Waits for CafePOS to exit, unzips the
# new version over the app folder and starts it again. User data is not touched.
$ErrorActionPreference = 'Stop'
$processId = {int(pid)}
$zipPath = '{zip_path.replace("'", "''")}'
$appDir = '{app_dir.replace("'", "''")}'
$exePath = '{exe_path.replace("'", "''")}'
try {{ Wait-Process -Id $processId -Timeout 40 -ErrorAction SilentlyContinue }} catch {{ }}
Start-Sleep -Seconds 2
$tmp = Join-Path $env:TEMP ("cafepos-update-" + [guid]::NewGuid().ToString('N'))
Expand-Archive -LiteralPath $zipPath -DestinationPath $tmp -Force
$src = Join-Path $tmp 'CafePOS'
if (-not (Test-Path (Join-Path $src 'CafePOS.exe'))) {{ $src = $tmp }}
$robolog = Join-Path $env:TEMP 'cafepos-update.log'
robocopy $src $appDir /E /NFL /NDL /NJH /NJS /NP /R:3 /W:1 > $robolog
if ($LASTEXITCODE -ge 8) {{ exit 1 }}
Start-Process -FilePath $exePath -WorkingDirectory $appDir
Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
exit 0
"""


def install_update(db: Database, asset_name: str | None = None) -> dict:
    """Windows packaged exe: apply a downloaded update and restart."""
    if not can_auto_install():
        raise ApiError(
            422, "install_not_supported",
            "Automatic install is only supported in the packaged Windows app (CafePOS.exe). "
            "Use the release page to download and replace the app manually.",
        )
    if not _install_lock.acquire(blocking=False):
        raise ApiError(409, "install_in_progress", "An update install is already starting")
    try:
        with db.read() as conn:
            conn_data = _settings(conn)["cache"] or {}
        name = asset_name or next(
            (a["name"] for a in conn_data.get("assets", []) if "windows" in a["name"].lower() and a["name"].lower().endswith(".zip")),
            None,
        )
        if not name:
            name = download_update(db)["asset"]  # raises when there is nothing to download
        dest = updates_dir(db) / re.sub(r"[^\w.\-]+", "_", Path(name).name)
        if not dest.exists() or dest.stat().st_size == 0:
            dest = Path(download_update(db, asset_name=name)["path"])
        exe_path = os.path.abspath(sys.executable)
        app_dir = os.path.dirname(exe_path)
        script_path = updates_dir(db) / "apply_update.ps1"
        script_path.write_text(build_install_script(os.getpid(), str(dest), app_dir, exe_path), encoding="utf-8")
        flags = 0
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
            creationflags=flags, close_fds=True, cwd=str(updates_dir(db)),
        )
        with db.tx() as conn:
            audit(conn, None, "update_install_started", "update", None, {"asset": dest.name, "script": str(script_path)})
        # give the HTTP response time to reach the UI, then exit so the script can replace files
        def _exit_soon():
            time.sleep(2.0)
            os._exit(0)
        threading.Thread(target=_exit_soon, daemon=True).start()
        return {"ok": True, "message": "Update is being installed — CafePOS will restart in a few seconds.", "asset": dest.name}
    finally:
        _install_lock.release()


def update_view(db: Database) -> dict:
    return {
        "current": VERSION,
        "cached": cached_update(db),
        "download": dict(_download_state),
        "can_auto_install": can_auto_install(),
    }
