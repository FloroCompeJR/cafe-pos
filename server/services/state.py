"""Build the full live snapshot pushed to every connected device."""
from __future__ import annotations

import sqlite3

from ..db import Database
from ..util import now_str, today_str
from .orders import active_orders, kds_tickets, parse_mods
from .settings import settings_public


def _menu_snapshot(conn: sqlite3.Connection) -> dict:
    categories = [
        dict(r) for r in conn.execute(
            "SELECT id, name, station, sort_order FROM categories WHERE is_active=1 ORDER BY sort_order, id"
        ).fetchall()
    ]
    group_mods: dict[int, list[dict]] = {}
    for m in conn.execute(
        "SELECT * FROM modifiers WHERE is_active=1 ORDER BY sort_order, id"
    ).fetchall():
        group_mods.setdefault(m["group_id"], []).append(
            {"id": m["id"], "name": m["name"], "price_delta_centavos": m["price_delta_centavos"]}
        )
    groups = []
    for g in conn.execute(
        "SELECT * FROM modifier_groups WHERE is_active=1 ORDER BY sort_order, id"
    ).fetchall():
        mods = group_mods.get(g["id"], [])
        if not mods:
            continue
        groups.append({
            "id": g["id"], "name": g["name"], "selection_type": g["selection_type"],
            "is_required": bool(g["is_required"]), "min_select": g["min_select"],
            "max_select": g["max_select"], "sort_order": g["sort_order"], "modifiers": mods,
        })
    links: dict[int, list[int]] = {}
    for r in conn.execute(
        "SELECT pg.product_id, pg.group_id FROM product_modifier_groups pg "
        "JOIN modifier_groups g ON g.id=pg.group_id AND g.is_active=1 ORDER BY pg.sort_order, pg.group_id"
    ).fetchall():
        links.setdefault(r["product_id"], []).append(r["group_id"])
    active_group_ids = {g["id"] for g in groups}
    products = []
    for p in conn.execute(
        "SELECT p.*, c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id "
        "WHERE p.is_active=1 AND (p.category_id IS NULL OR c.is_active=1) ORDER BY p.sort_order, p.id"
    ).fetchall():
        products.append({
            "id": p["id"], "category_id": p["category_id"], "category_name": p["category_name"] or "",
            "name": p["name"], "description": p["description"], "price_centavos": p["price_centavos"],
            "station": p["station"], "color": p["color"], "sort_order": p["sort_order"],
            "modifier_group_ids": [g for g in links.get(p["id"], []) if g in active_group_ids],
        })
    return {"categories": categories, "products": products, "modifier_groups": groups}


def _tables_snapshot(conn: sqlite3.Connection, orders: list[dict]) -> list[dict]:
    by_table = {o["table_id"]: o for o in orders if o["table_id"] is not None}
    out = []
    for t in conn.execute("SELECT * FROM tables WHERE is_active=1 ORDER BY sort_order, id").fetchall():
        o = by_table.get(t["id"])
        data = {
            "id": t["id"], "name": t["name"], "zone": t["zone"], "seats": t["seats"],
            "sort_order": t["sort_order"], "state": "available", "order_id": None,
        }
        if o:
            data.update({
                "state": "bill_requested" if o["status"] == "bill_requested" else "occupied",
                "order_id": o["id"], "order_no": o["order_no"], "guests": o["guests"],
                "opened_at": o["opened_at"], "total_centavos": o["total_centavos"],
                "item_count": o["active_item_count"], "pending_count": o["pending_count"],
                "server_name": o["server_name"], "rev": o["rev"],
            })
        out.append(data)
    return out


def snapshot(conn: sqlite3.Connection) -> dict:
    orders = active_orders(conn)
    rev = int(Database.get_setting(conn, "state_rev", "0") or "0")
    staff = [
        {"id": r["id"], "name": r["name"], "role": r["role"]}
        for r in conn.execute("SELECT id, name, role FROM staff WHERE is_active=1 ORDER BY id").fetchall()
    ]
    menu = _menu_snapshot(conn)
    return {
        "rev": rev,
        "server_time": now_str(),
        "business_date": today_str(),
        "settings": settings_public(conn),
        "staff": staff,
        "categories": menu["categories"],
        "products": menu["products"],
        "modifier_groups": menu["modifier_groups"],
        "tables": _tables_snapshot(conn, orders),
        "orders": orders,
        "tickets": kds_tickets(conn),
    }


def get_snapshot(db: Database) -> dict:
    with db.read() as conn:
        return snapshot(conn)
