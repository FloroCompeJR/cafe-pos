"""Automatic / manual SQLite backups with retention.

Backups are consistent online snapshots made with ``sqlite3.Connection.backup``
(safe while WAL writes continue) and stored as plain ``.db`` files in
``<data_dir>/backups`` (downloadable from Admin → Backup).
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from ..db import Database, audit
from ..errors import not_found, unprocessable
from ..util import now, now_str

BACKUP_RE = re.compile(r"^cafepos-backup-\d{8}-\d{6}(-\d+)?\.db$")


def backup_dir(db: Database) -> Path:
    path = Path(db.path).parent / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _int_setting(conn, key: str, default: int) -> int:
    try:
        return int(Database.get_setting(conn, key, str(default)) or default)
    except ValueError:
        return default


def create_backup(db: Database, ctx=None, reason: str = "manual") -> dict:
    """Create a consistent SQLite snapshot, prune old ones and record it."""
    bdir = backup_dir(db)
    stamp = now().strftime("%Y%m%d-%H%M%S")
    # pick the next free suffix for this second (base, -2, -3 …), even if earlier
    # same-second files were already pruned
    used = []
    for p in bdir.glob(f"cafepos-backup-{stamp}*.db"):
        m = re.match(rf"^cafepos-backup-{re.escape(stamp)}(?:-(\d+))?\.db$", p.name)
        if m:
            used.append(int(m.group(1) or 1))
    name = f"cafepos-backup-{stamp}.db" if not used else f"cafepos-backup-{stamp}-{max(used) + 1}.db"
    final_path = bdir / name
    tmp_path = bdir / f".{name}.tmp"
    src = sqlite3.connect(db.path, timeout=20)
    try:
        dst = sqlite3.connect(str(tmp_path))
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # self-contained single file
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()
    tmp_path.replace(final_path)

    size = final_path.stat().st_size
    created = now_str()
    with db.tx() as conn:
        keep = max(1, _int_setting(conn, "backup_keep", 14))
        Database.set_setting(conn, "last_backup_at", created)
        Database.set_setting(conn, "last_backup_file", name)
        audit(conn, ctx, "backup_created", "backup", None, {"file": name, "size_bytes": size, "reason": reason})
    prune_backups(bdir, keep)
    return {"name": name, "size_bytes": size, "created_at": created, "reason": reason}


def _sort_key(path: Path) -> tuple[str, int]:
    """Chronological order key: timestamp part, then the collision suffix (-2, -3…)."""
    m = re.match(r"^cafepos-backup-(\d{8}-\d{6})(?:-(\d+))?\.db$", path.name)
    if not m:
        return ("", 0)
    return (m.group(1), int(m.group(2) or 1))


def prune_backups(bdir: Path, keep: int) -> list[str]:
    files = sorted((p for p in bdir.glob("cafepos-backup-*.db") if BACKUP_RE.match(p.name)), key=_sort_key)
    removed: list[str] = []
    while len(files) > keep:
        victim = files.pop(0)
        try:
            victim.unlink()
            removed.append(victim.name)
        except OSError:
            pass
    return removed


def list_backups(db: Database) -> list[dict]:
    bdir = backup_dir(db)
    out = []
    for p in sorted((p for p in bdir.glob("cafepos-backup-*.db") if BACKUP_RE.match(p.name)), key=_sort_key, reverse=True):
        try:
            st = p.stat()
        except OSError:
            continue
        # 20270101-120000 → 2027-01-01 12:00:00
        m = re.match(r"cafepos-backup-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})", p.name)
        created = f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}:{m.group(6)}" if m else ""
        out.append({"name": p.name, "size_bytes": st.st_size, "created_at": created})
    return out


def resolve_backup(db: Database, name: str) -> Path:
    name = (name or "").strip()
    if not BACKUP_RE.match(name):
        raise unprocessable("Invalid backup file name", "invalid_backup_name")
    path = backup_dir(db) / name
    if not path.exists():
        raise not_found("Backup")
    return path


def due_for_backup(db: Database, at: datetime | None = None) -> bool:
    at = at or now()
    with db.read() as conn:
        if Database.get_setting(conn, "backup_enabled", "1") != "1":
            return False
        interval = max(1, _int_setting(conn, "backup_interval_minutes", 60))
        last = Database.get_setting(conn, "last_backup_at", "")
    if not last:
        return True
    try:
        last_dt = datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    return at - last_dt >= timedelta(minutes=interval)


def status(db: Database) -> dict:
    with db.read() as conn:
        bdir = Path(db.path).parent / "backups"
        return {
            "enabled": Database.get_setting(conn, "backup_enabled", "1") == "1",
            "interval_minutes": _int_setting(conn, "backup_interval_minutes", 60),
            "keep": _int_setting(conn, "backup_keep", 14),
            "last_backup_at": Database.get_setting(conn, "last_backup_at", ""),
            "last_backup_file": Database.get_setting(conn, "last_backup_file", ""),
            "dir": str(bdir),
            "backups": list_backups(db),
        }


def run_scheduled_backup_if_due(db: Database) -> dict | None:
    """Called by the background task; returns the new backup or None."""
    if not due_for_backup(db):
        return None
    try:
        return create_backup(db, None, "auto")
    except Exception as exc:  # noqa: BLE001 - never kill the loop on a failed backup
        try:
            with db.tx() as conn:
                audit(conn, None, "backup_failed", "backup", None, {"error": str(exc)[:300]})
        except Exception:  # noqa: BLE001
            pass
        return None
