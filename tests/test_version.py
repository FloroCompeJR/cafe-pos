from __future__ import annotations

import re
from pathlib import Path

from server.config import VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_version_is_semver():
    assert re.match(r"^\d+\.\d+\.\d+$", VERSION), VERSION


def test_android_version_matches_server_version():
    gradle = (ROOT / "android" / "app" / "build.gradle").read_text(encoding="utf-8")
    name = re.search(r"versionName\s+'([^']+)'", gradle).group(1)
    code = int(re.search(r"versionCode\s+(\d+)", gradle).group(1))
    assert name == VERSION, "Run scripts/bump_version.py so the Android app version matches server/config.py"
    assert code >= 1


def test_windows_version_resource_matches_server_version():
    info = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    assert f"StringStruct('FileVersion', '{VERSION}')" in info
    assert f"StringStruct('ProductVersion', '{VERSION}')" in info
    a, b, c = (int(x) for x in VERSION.split("."))
    assert f"filevers=({a}, {b}, {c}, 0)" in info


def test_changelog_has_current_version_section():
    changelog = (ROOT / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[{re.escape(VERSION)}\]", changelog, re.M), "Add a changelog entry (scripts/bump_version.py does this)"


def test_readme_mentions_current_artifacts():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"CafePOS-Tablet-v{VERSION}.apk" in readme
    assert f"CafePOS-Windows-v{VERSION}.zip" in readme


def test_next_version_logic():
    import importlib.util

    spec = importlib.util.spec_from_file_location("bump_version", ROOT / "scripts" / "bump_version.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.next_version("1.2.3", "patch") == "1.2.4"
    assert mod.next_version("1.2.3", "minor") == "1.3.0"
    assert mod.next_version("1.2.3", "major") == "2.0.0"
    assert mod.next_version("1.2.3", "3.0.0") == "3.0.0"


def test_health_endpoint_reports_version(client):
    body = client.get("/api/health").json()
    assert body["version"] == VERSION
