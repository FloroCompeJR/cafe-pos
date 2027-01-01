"""Dining tables (floor plan) management."""
from __future__ import annotations

import sqlite3

from ..db import audit
from ..errors import conflict, not_found, unprocessable

ACTIVE_ORDER_STATUSES = ("open", "bill_requested")


def _int(value, field: str, minimum: int | None = None) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise unprocessable(f"{field} must be a whole number", "invalid_number")
    if minimum is not None and n < minimum:
        raise unprocessable(f"{field} must be at least {minimum}", "invalid_number")
    return n


def list_tables_admin(db) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM tables ORDER BY sort_order, id").fetchall()
        out = []
        for r in rows:
            data = dict(r)
            data["is_active"] = bool(data["is_active"])
            active = conn.execute(
                "SELECT id FROM orders WHERE table_id=? AND status IN ('open','bill_requested') LIMIT 1",
                (r["id"],),
            ).fetchone()
            data["active_order_id"] = active["id"] if active else None
            out.append(data)
        return out
    return out


def create_table(db, ctx, data: dict) -> dict:
    name = str(data.get("name") or "").strip()[:30]
    if not name:
        raise unprocessable("Table name is required", "invalid_name")
    zone = str(data.get("zone") or "Indoor").strip()[:30] or "Indoor"
    seats = _int(data.get("seats", 4), "seats", 1)
    sort_order = _int(data.get("sort_order", 0), "sort_order")
    with db.tx() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO tables(name, zone, seats, sort_order, is_active) VALUES (?,?,?,?,?)",
                (name, zone, seats, sort_order, 1 if data.get("is_active", True) else 0),
            )
        except sqlite3.IntegrityError:
            raise conflict(f"A table named '{name}' already exists", "duplicate_table")
        audit(conn, ctx, "table_created", "table", cur.lastrowid, {"name": name})
        return dict(conn.execute("SELECT * FROM tables WHERE id=?", (cur.lastrowid,)).fetchone())


def update_table(db, ctx, table_id: int, data: dict) -> dict:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone()
        if not row:
            raise not_found("Table")
        name = str(data.get("name", row["name"]) or "").strip()[:30]
        if not name:
            raise unprocessable("Table name is required", "invalid_name")
        zone = str(data.get("zone", row["zone"]) or "Indoor").strip()[:30] or "Indoor"
        seats = _int(data.get("seats", row["seats"]), "seats", 1)
        sort_order = _int(data.get("sort_order", row["sort_order"]), "sort_order")
        is_active = 1 if data.get("is_active", bool(row["is_active"])) else 0
        try:
            conn.execute(
                "UPDATE tables SET name=?, zone=?, seats=?, sort_order=?, is_active=? WHERE id=?",
                (name, zone, seats, sort_order, is_active, table_id),
            )
        except sqlite3.IntegrityError:
            raise conflict(f"A table named '{name}' already exists", "duplicate_table")
        audit(conn, ctx, "table_updated", "table", table_id, {"name": name})
        return dict(conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone())


def delete_table(db, ctx, table_id: int) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone()
        if not row:
            raise not_found("Table")
        active = conn.execute(
            "SELECT id FROM orders WHERE table_id=? AND status IN ('open','bill_requested') LIMIT 1",
            (table_id,),
        ).fetchone()
        if active:
            raise conflict("This table has an open bill. Close or transfer it first.", "table_in_use")
        used = conn.execute("SELECT COUNT(*) AS n FROM orders WHERE table_id=?", (table_id,)).fetchone()["n"]
        if used:
            conn.execute("UPDATE tables SET is_active=0 WHERE id=?", (table_id,))
        else:
            conn.execute("DELETE FROM tables WHERE id=?", (table_id,))
        audit(conn, ctx, "table_deleted", "table", table_id, {"name": row["name"]})
