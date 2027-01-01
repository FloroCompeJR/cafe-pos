from __future__ import annotations

import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN

from server.config import VERSION
from server.services import updater as updater_svc


def _make_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("CafePOS/CafePOS.exe", b"MZ fake exe")
        z.writestr("CafePOS/README.txt", "hello")
    return buf.getvalue()


class FakeGitHub:
    def __init__(self, tag: str = "v9.9.9"):
        self.tag = tag
        self.zip_bytes = _make_zip()
        self.requests: list[str] = []
        self.fail_status: int | None = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                owner.requests.append(self.path)
                if owner.fail_status:
                    self.send_response(owner.fail_status)
                    self.end_headers()
                    self.wfile.write(b'{"message": "Not Found"}')
                    return
                if self.path == "/repos/acme/cafe/releases/latest":
                    base = f"http://127.0.0.1:{owner.port}"
                    data = json.dumps({
                        "tag_name": owner.tag,
                        "name": f"CafePOS {owner.tag.lstrip('v')}",
                        "body": "### Added\n- Super new feature",
                        "html_url": "https://github.com/acme/cafe/releases/tag/" + owner.tag,
                        "published_at": "2027-01-02T00:00:00Z",
                        "prerelease": False,
                        "draft": False,
                        "assets": [
                            {"name": "CafePOS-Tablet-v9.9.9.apk", "size": 1234, "browser_download_url": f"{base}/download/CafePOS-Tablet-v9.9.9.apk"},
                            {"name": "CafePOS-Windows-v9.9.9.zip", "size": len(owner.zip_bytes), "browser_download_url": f"{base}/download/CafePOS-Windows-v9.9.9.zip"},
                        ],
                    }).encode()
                    self.send_response(200)
                elif self.path.startswith("/download/"):
                    if "Windows" in self.path:
                        data = owner.zip_bytes
                    else:
                        data = b"PK-fake-apk"
                    self.send_response(200)
                else:
                    data = b'{"message":"Not Found"}'
                    self.send_response(404)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def gh():
    fake = FakeGitHub()
    try:
        yield fake
    finally:
        fake.close()


def _configure(client, api, base, repo="acme/cafe", pin=ADMIN_PIN):
    r = client.put("/api/admin/settings", json={"update_repo": repo, "update_api_base": base}, headers=api.headers(pin))
    assert r.status_code == 200, r.text
    return r.json()


def test_semver_helpers_and_settings_validation(client, api):
    assert updater_svc.parse_version("v1.2.3") == (1, 2, 3) and updater_svc.parse_version("1.2") is None
    assert updater_svc.is_newer("1.2.0", "1.1.9") and updater_svc.is_newer("2.0.0", "1.9.9")
    assert not updater_svc.is_newer("1.0.0", "1.0.0") and not updater_svc.is_newer("0.9.9", "1.0.0")
    assert not updater_svc.is_newer("garbage", "1.0.0")
    h = api.headers(ADMIN_PIN)
    assert client.put("/api/admin/settings", json={"update_repo": "not a repo"}, headers=h).status_code == 422
    assert client.put("/api/admin/settings", json={"update_api_base": "ftp://example"}, headers=h).status_code == 422
    s = client.get("/api/admin/settings", headers=h).json()
    assert s["update"]["repo"] == "FloroCompeJR/cafe-pos" and s["update"]["api_base"] == "https://api.github.com"
    assert s["update"]["enabled"] is True and "cache" in s["update"]


def test_check_for_update_finds_new_release_and_caches(client, api, gh):
    _configure(client, api, gh.base)
    h = api.headers(MANAGER_PIN)
    r = client.get("/api/updates/check", params={"force": 1}, headers=h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["current"] == VERSION and data["latest"] == "9.9.9" and data["update_available"] is True
    assert data["repo"] == "acme/cafe" and data["name"] == "CafePOS 9.9.9" and "Super new feature" in data["notes"]
    assert data["html_url"].endswith("/v9.9.9") and data["release_url"] == "https://github.com/acme/cafe/releases/tag/v9.9.9"
    names = [a["name"] for a in data["assets"]]
    assert names == ["CafePOS-Tablet-v9.9.9.apk", "CafePOS-Windows-v9.9.9.zip"]
    assert data["cached"] is False and data["checked_at"]
    hits = len([p for p in gh.requests if p.endswith("/releases/latest")])
    assert hits == 1
    # second call is served from the cache (no new GitHub request)
    again = client.get("/api/updates/check", headers=h).json()
    assert again["cached"] is True and again["latest"] == "9.9.9"
    assert len([p for p in gh.requests if p.endswith("/releases/latest")]) == hits
    # manual refresh bypasses the cache
    client.get("/api/updates/check", params={"force": 1}, headers=h)
    assert len([p for p in gh.requests if p.endswith("/releases/latest")]) == hits + 1
    # status/admin view shows the cached result and that auto-install is unavailable off Windows
    st = client.get("/api/updates/status", headers=h).json()
    assert st["current"] == VERSION and st["cached"]["latest"] == "9.9.9" and st["can_auto_install"] is False
    adm = client.get("/api/admin/settings", headers=h).json()
    assert adm["update"]["last_check"] and adm["update"]["repo"] == "acme/cafe"


def test_update_available_false_when_up_to_date_and_errors_are_reported(client, api, gh):
    _configure(client, api, gh.base)
    h = api.headers(MANAGER_PIN)
    gh.tag = f"v{VERSION}"
    data = client.get("/api/updates/check", params={"force": 1}, headers=h).json()
    assert data["latest"] == VERSION and data["update_available"] is False and "error" not in data
    # 404 from the API (unknown repo / no releases yet)
    gh.fail_status = 404
    data = client.get("/api/updates/check", params={"force": 1}, headers=h).json()
    assert "No published release" in data["error"] and data["update_available"] is not True
    # unreachable server / bad base URL
    _configure(client, api, "http://127.0.0.1:9", repo="acme/cafe")
    data = client.get("/api/updates/check", params={"force": 1}, headers=h).json()
    assert "Could not check for updates" in data["error"]
    # non-manager may not use the update endpoints
    for method, path in (("get", "/api/updates/check"), ("get", "/api/updates/status"), ("post", "/api/updates/download"), ("post", "/api/updates/install")):
        r = getattr(client, method)(path, headers=api.headers(CASHIER_PIN), **({"json": {}} if method == "post" else {}))
        assert r.status_code == 403, (method, path)


def test_download_update_asset_and_install_guard(client, api, app, gh):
    _configure(client, api, gh.base)
    h = api.headers(MANAGER_PIN)
    # default download picks the Windows zip asset and stores it under data/updates
    r = client.post("/api/updates/download", json={}, headers=h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and data["asset"] == "CafePOS-Windows-v9.9.9.zip"
    assert data["size_bytes"] == len(gh.zip_bytes)
    path = Path(app.state.db.path).parent / "updates" / "CafePOS-Windows-v9.9.9.zip"
    assert path.exists() and path.read_bytes() == gh.zip_bytes
    zf = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
    assert "CafePOS/CafePOS.exe" in zf.namelist()
    # status reports the finished download
    st = client.get("/api/updates/status", headers=h).json()
    assert st["download"]["status"] == "done" and st["download"]["asset"] == "CafePOS-Windows-v9.9.9.zip"
    # explicit asset selection (APK) also works
    r = client.post("/api/updates/download", json={"asset_name": "CafePOS-Tablet-v9.9.9.apk"}, headers=h)
    assert r.status_code == 200 and r.json()["asset"] == "CafePOS-Tablet-v9.9.9.apk"
    assert (Path(app.state.db.path).parent / "updates" / "CafePOS-Tablet-v9.9.9.apk").read_bytes() == b"PK-fake-apk"
    # unknown asset
    r = client.post("/api/updates/download", json={"asset_name": "nope.zip"}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "asset_not_found"
    # auto-install is refused outside the packaged Windows app, with a helpful message
    r = client.post("/api/updates/install", json={}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "install_not_supported"
    assert "Windows" in r.json()["message"]
    # download is audited
    entries = client.get("/api/audit", params={"action": "update_downloaded"}, headers=h).json()["entries"]
    assert len(entries) >= 2 and entries[0]["detail"]["asset"] == "CafePOS-Tablet-v9.9.9.apk"


def test_choose_asset_and_install_script_generation():
    assets = [
        {"name": "CafePOS-Tablet-v9.9.9.apk", "size": 1, "download_url": "http://x/a.apk"},
        {"name": "CafePOS-Windows-v9.9.9.zip", "size": 2, "download_url": "http://x/w.zip"},
        {"name": "notes.txt", "size": 3, "download_url": "http://x/n.txt"},
    ]
    assert updater_svc.choose_asset(assets, "CafePOS-Tablet-v9.9.9.apk")["name"].endswith(".apk")
    assert updater_svc.choose_asset(assets)["name"].endswith("Windows-v9.9.9.zip")
    assert updater_svc.choose_asset(assets, "missing.zip") is None
    assert updater_svc.choose_asset([]) is None
    script = updater_svc.build_install_script(4242, r"C:\Users\O'Brien\updates\new.zip", r"C:\CafePOS\app", r"C:\CafePOS\app\CafePOS.exe")
    assert "$processId = 4242" in script
    assert "Wait-Process -Id $processId" in script and "Expand-Archive" in script and "robocopy $src $appDir" in script
    assert "Start-Process -FilePath $exePath" in script and "O''Brien" in script  # single quotes escaped for PowerShell
