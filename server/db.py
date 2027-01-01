"""SQLite access layer (WAL mode, short transactions, one writer at a time)."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .util import now_str

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
SCHEMA_VERSION = "1"

DEFAULT_SETTINGS: dict[str, str] = {
    "schema_version": SCHEMA_VERSION,
    "state_rev": "0",
    "shop_name": "Brew & Bean Cafe",
    "shop_address": "123 Rizal Street, Makati City",
    "shop_phone": "(02) 8123-4567",
    "shop_tin": "000-000-000-000",
    "receipt_footer": "Thank you for visiting! Please come again.",
    "receipt_header": "",
    "currency": "₱",
    "tax_rate": "12",
    "tax_mode": "inclusive",  # inclusive | exclusive | none
    "service_charge_rate": "0",
    "bill_footer": "This is a customer bill, not an official receipt.",
    # --- customer display (second screen) ---
    "customer_display_enabled": "0",
    "customer_display_key": "",
    "display_welcome_text": "Welcome! Please order at the counter.",
    "display_thankyou_text": "Thank you for visiting! Please come again.",
    "display_thanks_seconds": "15",
    # --- database auto-backup ---
    "backup_enabled": "1",
    "backup_interval_minutes": "60",
    "backup_keep": "14",
    "last_backup_at": "",
    "last_backup_file": "",
    # --- GitHub push updates ---
    "update_check_enabled": "1",
    "update_repo": "FloroCompeJR/cafe-pos",
    "update_api_base": "https://api.github.com",
    "update_last_check": "",
    "update_cache_json": "",
    # --- remote screen (VNC over LAN) ---
    "vnc_enabled": "0",
    "vnc_host": "127.0.0.1",
    "vnc_port": "5900",
    # --- Telegram bot notifications ---
    "telegram_enabled": "0",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "telegram_on_order": "1",
    "telegram_on_sale": "1",
    "telegram_on_void": "1",
    "telegram_api_base": "https://api.telegram.org",
}


class Database:
    """Thin wrapper around sqlite3.

    * WAL journal so reads never block the single writer.
    * ``tx()`` serialises writers with an in-process lock and uses
      ``BEGIN IMMEDIATE`` so a second process (should one ever exist) waits
      instead of failing half-way through.
    """

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._write_lock = threading.RLock()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ setup
    def init(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value)
                )
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=20000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    # ------------------------------------------------------------- accessors
    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    # --------------------------------------------------------------- settings
    @staticmethod
    def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    @staticmethod
    def get_json_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
        raw = Database.get_setting(conn, key, "")
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def set_setting(conn: sqlite3.Connection, key: str, value: Any) -> None:
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    @staticmethod
    def bump_state_rev(conn: sqlite3.Connection) -> int:
        current = int(Database.get_setting(conn, "state_rev", "0") or "0") + 1
        Database.set_setting(conn, "state_rev", str(current))
        return current

    @staticmethod
    def next_seq(conn: sqlite3.Connection, name: str) -> int:
        row = conn.execute("SELECT value FROM sequences WHERE name=?", (name,)).fetchone()
        value = (row["value"] if row else 0) + 1
        conn.execute(
            "INSERT INTO sequences(name, value) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
            (name, value),
        )
        return value


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def audit(
    conn: sqlite3.Connection,
    ctx,
    action: str,
    entity: str = "",
    entity_id: int | None = None,
    detail: dict | None = None,
) -> None:
    """Append an audit-log row. ``ctx`` is a services.auth.Ctx (or None)."""
    staff = getattr(ctx, "staff", None) if ctx is not None else None
    device = getattr(ctx, "device", None) if ctx is not None else None
    conn.execute(
        "INSERT INTO audit_log(at, staff_id, actor, role, device, action, entity, entity_id, detail_json) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            now_str(),
            staff["id"] if staff else None,
            staff["name"] if staff else (device["name"] if device else "system"),
            staff["role"] if staff else ("device" if device else "system"),
            device["name"] if device else "",
            action,
            entity,
            entity_id,
            json.dumps(detail or {}, ensure_ascii=False),
        ),
    )
