"""Menu management: categories, products, modifier groups and their links."""
from __future__ import annotations

import sqlite3

from ..db import audit
from ..errors import conflict, not_found, unprocessable
from ..util import now_str

STATIONS = ("bar", "kitchen", "none")


def _clean_name(value, field: str = "name", max_len: int = 80) -> str:
    name = str(value or "").strip()
    if not name:
        raise unprocessable(f"{field} is required", "invalid_name")
    return name[:max_len]


def _int(value, field: str, minimum: int | None = None) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise unprocessable(f"{field} must be a whole number", "invalid_number")
    if minimum is not None and n < minimum:
        raise unprocessable(f"{field} must be at least {minimum}", "invalid_number")
    return n


# ---------------------------------------------------------------- categories
def create_category(db, ctx, data: dict) -> dict:
    name = _clean_name(data.get("name"), "Category name")
    station = data.get("station", "bar")
    if station not in STATIONS:
        raise unprocessable("station must be bar, kitchen or none", "invalid_station")
    with db.tx() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO categories(name, station, sort_order, is_active) VALUES (?,?,?,?)",
                (name, station, _int(data.get("sort_order", 0), "sort_order"), 1 if data.get("is_active", True) else 0),
            )
        except sqlite3.IntegrityError:
            raise conflict(f"A category named '{name}' already exists", "duplicate_category")
        audit(conn, ctx, "category_created", "category", cur.lastrowid, {"name": name})
        return _category(conn, cur.lastrowid)


def update_category(db, ctx, category_id: int, data: dict) -> dict:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        if not row:
            raise not_found("Category")
        name = _clean_name(data.get("name", row["name"]), "Category name")
        station = data.get("station", row["station"])
        if station not in STATIONS:
            raise unprocessable("station must be bar, kitchen or none", "invalid_station")
        sort_order = _int(data.get("sort_order", row["sort_order"]), "sort_order")
        is_active = 1 if data.get("is_active", bool(row["is_active"])) else 0
        try:
            conn.execute(
                "UPDATE categories SET name=?, station=?, sort_order=?, is_active=? WHERE id=?",
                (name, station, sort_order, is_active, category_id),
            )
        except sqlite3.IntegrityError:
            raise conflict(f"A category named '{name}' already exists", "duplicate_category")
        audit(conn, ctx, "category_updated", "category", category_id, {"name": name})
        return _category(conn, category_id)


def delete_category(db, ctx, category_id: int) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        if not row:
            raise not_found("Category")
        used = conn.execute("SELECT COUNT(*) AS n FROM products WHERE category_id=?", (category_id,)).fetchone()["n"]
        if used:
            conn.execute("UPDATE categories SET is_active=0 WHERE id=?", (category_id,))
        else:
            conn.execute("DELETE FROM categories WHERE id=?", (category_id,))
        audit(conn, ctx, "category_deleted", "category", category_id, {"name": row["name"]})


def _category(conn, category_id: int) -> dict:
    return dict(conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone())


# ------------------------------------------------------------------ products
def create_product(db, ctx, data: dict) -> dict:
    name = _clean_name(data.get("name"), "Product name")
    price = _int(data.get("price_centavos", 0), "price_centavos", 0)
    station = data.get("station", "bar")
    if station not in STATIONS:
        raise unprocessable("station must be bar, kitchen or none", "invalid_station")
    with db.tx() as conn:
        category_id = data.get("category_id")
        if category_id is not None:
            cat = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
            if not cat:
                raise unprocessable("Category not found", "invalid_category")
            if "station" not in data:
                station = cat["station"]
        stamp = now_str()
        cur = conn.execute(
            "INSERT INTO products(category_id, name, description, price_centavos, station, color, sort_order, is_active, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                category_id, name, str(data.get("description", ""))[:240], price, station,
                str(data.get("color", ""))[:20], _int(data.get("sort_order", 0), "sort_order"),
                1 if data.get("is_active", True) else 0, stamp, stamp,
            ),
        )
        product_id = cur.lastrowid
        if data.get("modifier_group_ids") is not None:
            _set_product_groups(conn, product_id, data["modifier_group_ids"])
        audit(conn, ctx, "product_created", "product", product_id, {"name": name, "price_centavos": price})
        return get_product_admin(conn, product_id)


def update_product(db, ctx, product_id: int, data: dict) -> dict:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise not_found("Product")
        name = _clean_name(data.get("name", row["name"]), "Product name")
        price = _int(data.get("price_centavos", row["price_centavos"]), "price_centavos", 0)
        station = data.get("station", row["station"])
        if station not in STATIONS:
            raise unprocessable("station must be bar, kitchen or none", "invalid_station")
        category_id = data.get("category_id", row["category_id"])
        if category_id is not None:
            if not conn.execute("SELECT 1 FROM categories WHERE id=?", (category_id,)).fetchone():
                raise unprocessable("Category not found", "invalid_category")
        conn.execute(
            "UPDATE products SET category_id=?, name=?, description=?, price_centavos=?, station=?, color=?, "
            "sort_order=?, is_active=?, updated_at=? WHERE id=?",
            (
                category_id, name, str(data.get("description", row["description"]))[:240], price, station,
                str(data.get("color", row["color"]))[:20],
                _int(data.get("sort_order", row["sort_order"]), "sort_order"),
                1 if data.get("is_active", bool(row["is_active"])) else 0, now_str(), product_id,
            ),
        )
        if data.get("modifier_group_ids") is not None:
            _set_product_groups(conn, product_id, data["modifier_group_ids"])
        audit(conn, ctx, "product_updated", "product", product_id, {"name": name, "price_centavos": price})
        return get_product_admin(conn, product_id)


def delete_product(db, ctx, product_id: int) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise not_found("Product")
        used = conn.execute("SELECT COUNT(*) AS n FROM order_items WHERE product_id=?", (product_id,)).fetchone()["n"]
        if used:
            conn.execute("UPDATE products SET is_active=0, updated_at=? WHERE id=?", (now_str(), product_id))
        else:
            conn.execute("DELETE FROM products WHERE id=?", (product_id,))
        audit(conn, ctx, "product_deleted", "product", product_id, {"name": row["name"]})


def get_product_admin(conn, product_id: int) -> dict:
    row = conn.execute(
        "SELECT p.*, c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE p.id=?",
        (product_id,),
    ).fetchone()
    if not row:
        raise not_found("Product")
    data = dict(row)
    data["modifier_group_ids"] = [
        r["group_id"]
        for r in conn.execute(
            "SELECT group_id FROM product_modifier_groups WHERE product_id=? ORDER BY sort_order, group_id",
            (product_id,),
        ).fetchall()
    ]
    return data


def _set_product_groups(conn, product_id: int, group_ids: list) -> None:
    cleaned: list[int] = []
    for gid in group_ids or []:
        gid_i = _int(gid, "modifier_group_ids")
        if gid_i not in cleaned:
            if not conn.execute("SELECT 1 FROM modifier_groups WHERE id=?", (gid_i,)).fetchone():
                raise unprocessable(f"Modifier group {gid_i} not found", "invalid_modifier_group")
            cleaned.append(gid_i)
    conn.execute("DELETE FROM product_modifier_groups WHERE product_id=?", (product_id,))
    for idx, gid in enumerate(cleaned):
        conn.execute(
            "INSERT INTO product_modifier_groups(product_id, group_id, sort_order) VALUES (?,?,?)",
            (product_id, gid, idx),
        )


# ------------------------------------------------------------ modifier groups
def _validate_group(payload: dict) -> dict:
    name = _clean_name(payload.get("name"), "Group name")
    selection_type = payload.get("selection_type", "single")
    if selection_type not in ("single", "multi"):
        raise unprocessable("selection_type must be single or multi", "invalid_selection_type")
    is_required = bool(payload.get("is_required", False))
    if selection_type == "single":
        min_select = 1 if is_required else 0
        max_select = 1
    else:
        min_select = _int(payload.get("min_select", 1 if is_required else 0), "min_select", 0)
        max_select = _int(payload.get("max_select", 1), "max_select", 1)
        if is_required and min_select < 1:
            min_select = 1
        if max_select < min_select:
            raise unprocessable("max_select must be >= min_select", "invalid_selection_limits")
    modifiers = payload.get("modifiers")
    if modifiers is not None:
        if not isinstance(modifiers, list):
            raise unprocessable("modifiers must be a list", "invalid_modifiers")
        seen: set[str] = set()
        for m in modifiers:
            m_name = _clean_name(m.get("name"), "Modifier name")
            if m_name.lower() in seen:
                raise unprocessable(f"Duplicate modifier '{m_name}' in group", "duplicate_modifier")
            seen.add(m_name.lower())
            _int(m.get("price_delta_centavos", 0), "price_delta_centavos")
    return {
        "name": name,
        "selection_type": selection_type,
        "is_required": 1 if is_required else 0,
        "min_select": min_select,
        "max_select": max_select,
        "sort_order": _int(payload.get("sort_order", 0), "sort_order"),
        "is_active": 1 if payload.get("is_active", True) else 0,
    }


def _save_group_modifiers(conn, group_id: int, modifiers: list[dict]) -> None:
    keep_ids: list[int] = []
    for idx, m in enumerate(modifiers):
        m_name = _clean_name(m.get("name"), "Modifier name")
        delta = _int(m.get("price_delta_centavos", 0), "price_delta_centavos")
        is_active = 1 if m.get("is_active", True) else 0
        sort_order = _int(m.get("sort_order", idx), "sort_order")
        mid = m.get("id")
        if mid:
            row = conn.execute("SELECT id FROM modifiers WHERE id=? AND group_id=?", (mid, group_id)).fetchone()
            if row:
                conn.execute(
                    "UPDATE modifiers SET name=?, price_delta_centavos=?, sort_order=?, is_active=? WHERE id=?",
                    (m_name, delta, sort_order, is_active, mid),
                )
                keep_ids.append(mid)
                continue
        cur = conn.execute(
            "INSERT INTO modifiers(group_id, name, price_delta_centavos, sort_order, is_active) VALUES (?,?,?,?,?)",
            (group_id, m_name, delta, sort_order, is_active),
        )
        keep_ids.append(cur.lastrowid)
    # Modifiers removed from the editor are deactivated (kept for history) or deleted
    existing = conn.execute("SELECT id FROM modifiers WHERE group_id=?", (group_id,)).fetchall()
    for row in existing:
        if row["id"] not in keep_ids:
            used = conn.execute(
                "SELECT COUNT(*) AS n FROM order_items WHERE modifiers_json LIKE ?",
                (f'%"modifier_id": {row["id"]},%',),
            ).fetchone()["n"]
            if used:
                conn.execute("UPDATE modifiers SET is_active=0 WHERE id=?", (row["id"],))
            else:
                conn.execute("DELETE FROM modifiers WHERE id=?", (row["id"],))


def create_modifier_group(db, ctx, data: dict) -> dict:
    clean = _validate_group(data)
    with db.tx() as conn:
        cur = conn.execute(
            "INSERT INTO modifier_groups(name, selection_type, is_required, min_select, max_select, sort_order, is_active) "
            "VALUES (?,?,?,?,?,?,?)",
            (clean["name"], clean["selection_type"], clean["is_required"], clean["min_select"],
             clean["max_select"], clean["sort_order"], clean["is_active"]),
        )
        group_id = cur.lastrowid
        _save_group_modifiers(conn, group_id, data.get("modifiers") or [])
        audit(conn, ctx, "modifier_group_created", "modifier_group", group_id, {"name": clean["name"]})
        return get_group_admin(conn, group_id)


def update_modifier_group(db, ctx, group_id: int, data: dict) -> dict:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM modifier_groups WHERE id=?", (group_id,)).fetchone()
        if not row:
            raise not_found("Modifier group")
        merged = {
            "name": data.get("name", row["name"]),
            "selection_type": data.get("selection_type", row["selection_type"]),
            "is_required": data.get("is_required", bool(row["is_required"])),
            "min_select": data.get("min_select", row["min_select"]),
            "max_select": data.get("max_select", row["max_select"]),
            "sort_order": data.get("sort_order", row["sort_order"]),
            "is_active": data.get("is_active", bool(row["is_active"])),
            "modifiers": data.get("modifiers"),
        }
        clean = _validate_group(merged)
        conn.execute(
            "UPDATE modifier_groups SET name=?, selection_type=?, is_required=?, min_select=?, max_select=?, sort_order=?, is_active=? WHERE id=?",
            (clean["name"], clean["selection_type"], clean["is_required"], clean["min_select"],
             clean["max_select"], clean["sort_order"], clean["is_active"], group_id),
        )
        if data.get("modifiers") is not None:
            _save_group_modifiers(conn, group_id, data["modifiers"])
        audit(conn, ctx, "modifier_group_updated", "modifier_group", group_id, {"name": clean["name"]})
        return get_group_admin(conn, group_id)


def delete_modifier_group(db, ctx, group_id: int) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM modifier_groups WHERE id=?", (group_id,)).fetchone()
        if not row:
            raise not_found("Modifier group")
        linked = conn.execute("SELECT COUNT(*) AS n FROM product_modifier_groups WHERE group_id=?", (group_id,)).fetchone()["n"]
        if linked:
            conn.execute("UPDATE modifier_groups SET is_active=0 WHERE id=?", (group_id,))
        else:
            conn.execute("DELETE FROM modifier_groups WHERE id=?", (group_id,))
        audit(conn, ctx, "modifier_group_deleted", "modifier_group", group_id, {"name": row["name"]})


def get_group_admin(conn, group_id: int) -> dict:
    row = conn.execute("SELECT * FROM modifier_groups WHERE id=?", (group_id,)).fetchone()
    if not row:
        raise not_found("Modifier group")
    data = dict(row)
    data["is_active"] = bool(data["is_active"])
    data["is_required"] = bool(data["is_required"])
    data["modifiers"] = [
        dict(m) for m in conn.execute(
            "SELECT * FROM modifiers WHERE group_id=? ORDER BY sort_order, id", (group_id,)
        ).fetchall()
    ]
    return data


# ------------------------------------------------------------------ read all
def menu_admin(db) -> dict:
    with db.read() as conn:
        categories = [dict(r) for r in conn.execute("SELECT * FROM categories ORDER BY sort_order, id").fetchall()]
        products = [
            get_product_admin(conn, r["id"])
            for r in conn.execute("SELECT id FROM products ORDER BY sort_order, id").fetchall()
        ]
        groups = [
            get_group_admin(conn, r["id"])
            for r in conn.execute("SELECT id FROM modifier_groups ORDER BY sort_order, id").fetchall()
        ]
    return {"categories": categories, "products": products, "modifier_groups": groups}
