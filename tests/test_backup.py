from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN

from server.db import Database
from server.services import backup as backup_svc


def test_manual_backup_is_a_valid_snapshot_and_downloadable(client, api, app):
    order = api.open_order("T3")
    api.add(order["id"], "Ensaymada", 2)
    h = api.headers(MANAGER_PIN)
    # cashier has no access to backups
    assert client.get("/api/admin/backups", headers=api.headers(CASHIER_PIN)).status_code == 403
    assert client.post("/api/admin/backups", headers=api.headers(CASHIER_PIN)).status_code == 403

    r = client.post("/api/admin/backups", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    created = body["created"]
    assert created["name"].startswith("cafepos-backup-") and created["name"].endswith(".db")
    assert created["size_bytes"] > 0 and created["reason"] == "manual"
    assert body["last_backup_file"] == created["name"] and body["last_backup_at"]
    assert body["backups"][0]["name"] == created["name"]
    assert body["enabled"] is True and body["interval_minutes"] == 60 and body["keep"] == 14

    bpath = Path(app.state.db.path).parent / "backups" / created["name"]
    assert bpath.exists()
    # the snapshot is a complete, self-contained SQLite database with the live data
    conn = sqlite3.connect(str(bpath))
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM staff").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 32
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM order_items").fetchone()[0] == 1
    finally:
        conn.close()
    assert bpath.read_bytes()[:16].startswith(b"SQLite format 3\x00")

    # download through the API
    d = client.get(f"/api/admin/backups/{created['name']}", headers=h)
    assert d.status_code == 200
    assert "attachment" in d.headers["content-disposition"] and created["name"] in d.headers["content-disposition"]
    assert d.content[:16].startswith(b"SQLite format 3\x00") and len(d.content) == created["size_bytes"]
    # invalid / unknown names
    assert client.get("/api/admin/backups/..%2Fcafepos.db", headers=h).status_code in (404, 422)
    assert client.get("/api/admin/backups/not-a-backup.db", headers=h).status_code == 422
    assert client.get("/api/admin/backups/cafepos-backup-19990101-000000.db", headers=h).status_code == 404
    # backup creation is audited
    entries = client.get("/api/audit", params={"action": "backup_created"}, headers=h).json()["entries"]
    assert entries and entries[0]["detail"]["file"] == created["name"]


def test_backup_retention_keeps_newest_files(client, api, app):
    h = api.headers(ADMIN_PIN)
    r = client.put("/api/admin/settings", json={"backup_keep": 2, "backup_interval_minutes": 30}, headers=h)
    assert r.status_code == 200 and r.json()["backup"]["keep"] == 2
    names = []
    for _ in range(4):
        r = client.post("/api/admin/backups", headers=h)
        assert r.status_code == 200, r.text
        names.append(r.json()["created"]["name"])
    status = client.get("/api/admin/backups", headers=h).json()
    assert len(status["backups"]) == 2
    kept = {b["name"] for b in status["backups"]}
    assert kept == set(names[-2:])  # the two most recent survive, even within the same second
    bdir = Path(app.state.db.path).parent / "backups"
    assert sorted(p.name for p in bdir.glob("cafepos-backup-*.db")) == sorted(kept)
    # days-old files are pruned on the next backup
    old = bdir / "cafepos-backup-20200101-000000.db"
    old.write_bytes(b"old")
    client.post("/api/admin/backups", headers=h)
    assert not old.exists()
    # settings validation
    assert client.put("/api/admin/settings", json={"backup_keep": 0}, headers=h).status_code == 422
    assert client.put("/api/admin/settings", json={"backup_interval_minutes": 5000}, headers=h).status_code == 422
    assert client.put("/api/admin/settings", json={"backup_keep": "many"}, headers=h).status_code == 422


def test_scheduled_backup_due_logic_and_auto_run(client, api, app):
    db = app.state.db
    h = api.headers(MANAGER_PIN)
    # no backup yet -> due
    assert backup_svc.due_for_backup(db) is True
    # not due while disabled
    client.put("/api/admin/settings", json={"backup_enabled": False}, headers=h)
    assert backup_svc.due_for_backup(db) is False
    assert backup_svc.run_scheduled_backup_if_due(db) is None
    # enable with a 15 minute interval
    client.put("/api/admin/settings", json={"backup_enabled": True, "backup_interval_minutes": 15}, headers=h)
    first = backup_svc.run_scheduled_backup_if_due(db)
    assert first and first["reason"] == "auto"
    # immediately after, not due again
    assert backup_svc.due_for_backup(db) is False
    assert backup_svc.run_scheduled_backup_if_due(db) is None
    # pretend the last backup is 20 minutes old -> due again
    old_stamp = (datetime.now() - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
    with db.tx() as conn:
        Database.set_setting(conn, "last_backup_at", old_stamp)
    assert backup_svc.due_for_backup(db) is True
    second = backup_svc.run_scheduled_backup_if_due(db)
    assert second and second["name"] != first["name"]
    status = backup_svc.status(db)
    assert len(status["backups"]) >= 2
    # the audit log records the automatic backup
    entries = client.get("/api/audit", params={"action": "backup_created"}, headers=h).json()["entries"]
    assert any(e["detail"].get("reason") == "auto" for e in entries)
    # settings UI shows last backup info
    s = client.get("/api/admin/settings", headers=h).json()
    assert s["backup"]["enabled"] is True and s["backup"]["interval_minutes"] == 15
    assert s["backup"]["last_backup_file"] == second["name"]
