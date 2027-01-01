"""Order lifecycle: bills, items, modifiers, firing, voids, transfers, splits, payments, checkout.

All money is integer centavos. Every successful mutation bumps ``orders.rev``
(optimistic lock) and the returned order carries the new ``rev``.
"""
from __future__ import annotations

import json
import sqlite3

from ..db import Database, audit
from ..errors import bad_request, conflict, not_found, unprocessable
from ..util import money_text, now_str, round_half_up, today_str
from .auth import Ctx, verify_manager_pin
from . import display as display_svc
from . import notifications as notify_svc
from . import printing

ACTIVE_STATUSES = ("open", "bill_requested")
PAYMENT_METHODS = ("cash", "card", "gcash", "ewallet", "other")
MAX_QTY = 99
MAX_ITEMS_PER_ADD = 50


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------
def parse_mods(raw: str | None) -> list[dict]:
    try:
        data = json.loads(raw or "[]")
        return data if isinstance(data, list) else []
    except (ValueError, TypeError):
        return []


def item_public(row: sqlite3.Row | dict) -> dict:
    d = dict(row)
    d["modifiers"] = parse_mods(d.get("modifiers_json"))
    d["comped"] = bool(d.get("comped"))
    return d


def _table_name(conn: sqlite3.Connection, table_id: int | None) -> str | None:
    if table_id is None:
        return None
    row = conn.execute("SELECT name FROM tables WHERE id=?", (table_id,)).fetchone()
    return row["name"] if row else None


def serialize_order(conn: sqlite3.Connection, order_id: int) -> dict:
    row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise not_found("Order")
    data = dict(row)
    data["table_name"] = _table_name(conn, data["table_id"])
    items = [
        item_public(r)
        for r in conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
    ]
    payments = [
        dict(r)
        for r in conn.execute("SELECT * FROM payments WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
    ]
    data["items"] = items
    data["payments"] = payments
    data["paid_centavos"] = sum(p["amount_centavos"] for p in payments)
    data["balance_centavos"] = max(0, data["total_centavos"] - data["paid_centavos"])
    data["active_item_count"] = sum(1 for i in items if i["status"] != "voided")
    data["pending_count"] = sum(1 for i in items if i["status"] == "pending")
    return data


def get_order(db: Database, order_id: int) -> dict:
    with db.read() as conn:
        return serialize_order(conn, order_id)


def active_orders(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id FROM orders WHERE status IN ('open','bill_requested') ORDER BY opened_at, id"
    ).fetchall()
    return [serialize_order(conn, r["id"]) for r in rows]


def order_receipt_text(conn: sqlite3.Connection, order: dict, payments: list[dict], receipt_no: str) -> str:
    width = printing.printer_config(conn, "receipt")["width"]
    settings = _shop_settings(conn)
    return printing.render_receipt_text(order, order["items"], payments, settings, receipt_no, width)


def _shop_settings(conn: sqlite3.Connection) -> dict:
    keys = (
        "shop_name", "shop_address", "shop_phone", "shop_tin",
        "receipt_footer", "bill_footer", "tax_mode",
    )
    return {k: Database.get_setting(conn, k, "") for k in keys}


# ---------------------------------------------------------------------------
# Lookups / validation
# ---------------------------------------------------------------------------
def _get_order_row(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise not_found("Order")
    return row


def _require_active(order: sqlite3.Row) -> None:
    if order["status"] not in ACTIVE_STATUSES:
        raise conflict(f"Order {order['order_no']} is {order['status']} and cannot be changed", "order_closed")


def _active_order_on_table(conn: sqlite3.Connection, table_id: int, exclude_order_id: int | None = None) -> sqlite3.Row | None:
    if exclude_order_id is None:
        return conn.execute(
            "SELECT * FROM orders WHERE table_id=? AND status IN ('open','bill_requested') LIMIT 1",
            (table_id,),
        ).fetchone()
    return conn.execute(
        "SELECT * FROM orders WHERE table_id=? AND status IN ('open','bill_requested') AND id<>? LIMIT 1",
        (table_id, exclude_order_id),
    ).fetchone()


def _require_table(conn: sqlite3.Connection, table_id: int) -> sqlite3.Row:
    table = conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone()
    if not table:
        raise not_found("Table")
    if not table["is_active"]:
        raise unprocessable(f"Table '{table['name']}' is inactive", "table_inactive")
    return table


def _check_rev(current_rev: int, expected_rev: int | None, order: dict | None = None) -> None:
    if expected_rev is None:
        return
    try:
        expected = int(expected_rev)
    except (TypeError, ValueError):
        raise bad_request("order_rev must be an integer", "invalid_rev")
    if expected != current_rev:
        extra = {"current_rev": current_rev}
        if order is not None:
            extra["order"] = order
        raise conflict(
            "This bill was changed on another device. Review the latest version and try again.",
            "conflict",
            **extra,
        )


def _rates(conn: sqlite3.Connection) -> dict:
    def _f(key, default):
        try:
            return float(Database.get_setting(conn, key, str(default)) or default)
        except ValueError:
            return float(default)
    tax_mode = Database.get_setting(conn, "tax_mode", "inclusive")
    if tax_mode not in ("inclusive", "exclusive", "none"):
        tax_mode = "inclusive"
    return {
        "tax_rate": max(0.0, _f("tax_rate", 12)),
        "service_rate": max(0.0, _f("service_charge_rate", 0)),
        "tax_mode": tax_mode,
    }


def compute_totals(
    subtotal: int,
    discount_type: str | None,
    discount_value: int,
    tax_rate: float,
    service_rate: float,
    tax_mode: str,
) -> dict:
    """Single source of truth for bill arithmetic.

    * discount is taken off the subtotal (percent of subtotal, or fixed amount)
    * service charge is added on the discounted subtotal
    * exclusive tax is added on (subtotal - discount + service)
    * inclusive tax is extracted from (subtotal - discount + service); the total is unchanged
    """
    if discount_type == "percent":
        pct = min(max(int(discount_value or 0), 0), 100)
        discount = round_half_up(subtotal * pct / 100)
    elif discount_type == "amount":
        discount = min(max(int(discount_value or 0), 0), subtotal)
    else:
        discount = 0
    base = subtotal - discount
    service = round_half_up(base * service_rate / 100)
    gross = base + service
    if tax_mode == "exclusive":
        tax = round_half_up(gross * tax_rate / 100)
        total = gross + tax
    elif tax_mode == "inclusive":
        tax = round_half_up(gross * tax_rate / (100 + tax_rate)) if tax_rate > 0 else 0
        total = gross
    else:
        tax = 0
        total = gross
    return {"subtotal": subtotal, "discount": discount, "service": service, "tax": tax, "total": total}


def _recalc(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row:
    """Recompute and persist an order's totals from its items and payments."""
    order = _get_order_row(conn, order_id)
    subtotal = conn.execute(
        "SELECT COALESCE(SUM(line_total_centavos), 0) AS s FROM order_items WHERE order_id=? AND status<>'voided'",
        (order_id,),
    ).fetchone()["s"]
    t = compute_totals(
        subtotal, order["discount_type"], order["discount_value"],
        order["tax_rate"], order["service_rate"], order["tax_mode"],
    )
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_centavos), 0) AS s FROM payments WHERE order_id=?", (order_id,)
    ).fetchone()["s"]
    change = conn.execute(
        "SELECT COALESCE(SUM(change_centavos), 0) AS s FROM payments WHERE order_id=?", (order_id,)
    ).fetchone()["s"]
    conn.execute(
        "UPDATE orders SET subtotal_centavos=?, discount_centavos=?, service_centavos=?, tax_centavos=?, "
        "total_centavos=?, paid_centavos=?, change_centavos=? WHERE id=?",
        (t["subtotal"], t["discount"], t["service"], t["tax"], t["total"], paid, change, order_id),
    )
    return _get_order_row(conn, order_id)


def _bump(conn: sqlite3.Connection, order_id: int) -> int:
    conn.execute(
        "UPDATE orders SET rev = rev + 1, updated_at=? WHERE id=?", (now_str(), order_id)
    )
    return _get_order_row(conn, order_id)["rev"]


def _recalc_and_bump(conn: sqlite3.Connection, order_id: int) -> dict:
    _recalc(conn, order_id)
    _bump(conn, order_id)
    return serialize_order(conn, order_id)


# ---------------------------------------------------------------------------
# Pricing items (modifier validation)
# ---------------------------------------------------------------------------
def price_item(conn: sqlite3.Connection, product_id: int, modifier_ids: list[int] | None) -> dict:
    """Validate a product + modifier selection and return name/price/modifiers."""
    product = conn.execute(
        "SELECT p.*, c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE p.id=?",
        (product_id,),
    ).fetchone()
    if not product:
        raise not_found("Product")
    if not product["is_active"]:
        raise unprocessable(f"'{product['name']}' is no longer available", "product_inactive")

    if isinstance(modifier_ids, (str, int)):
        raise unprocessable("modifier_ids must be a list", "invalid_modifiers")
    wanted: list[int] = []
    for mid in modifier_ids or []:
        try:
            mid_i = int(mid)
        except (TypeError, ValueError):
            raise unprocessable("modifier_ids must be integers", "invalid_modifiers")
        if mid_i in wanted:
            continue  # silently de-duplicate
        wanted.append(mid_i)

    groups = conn.execute(
        "SELECT g.* FROM product_modifier_groups pg JOIN modifier_groups g ON g.id = pg.group_id "
        "WHERE pg.product_id=? AND g.is_active=1 ORDER BY pg.sort_order, g.id",
        (product_id,),
    ).fetchall()
    picked: list[dict] = []
    picked_ids: set[int] = set()
    unknown: list[int] = []
    for mid_i in wanted:
        mod = conn.execute(
            "SELECT m.*, g.name AS group_name, g.is_active AS group_active, g.sort_order AS group_sort, "
            "g.selection_type FROM modifiers m JOIN modifier_groups g ON g.id=m.group_id WHERE m.id=?",
            (mid_i,),
        ).fetchone()
        if not mod or not mod["is_active"] or not mod["group_active"] or mod["group_id"] not in {g["id"] for g in groups}:
            unknown.append(mid_i)
            continue
        picked.append({
            "modifier_id": mod["id"],
            "group_id": mod["group_id"],
            "group": mod["group_name"],
            "name": mod["name"],
            "price_delta_centavos": mod["price_delta_centavos"],
        })
        picked_ids.add(mod["id"])
    if unknown:
        raise unprocessable(
            f"Some modifiers are not available for '{product['name']}'", "invalid_modifiers", modifier_ids=unknown
        )

    for g in groups:
        selected = [p for p in picked if p["group_id"] == g["id"]]
        count = len(selected)
        if count > g["max_select"]:
            raise unprocessable(
                f"'{g['name']}' allows at most {g['max_select']} selection(s) for {product['name']}",
                "invalid_modifiers",
            )
        if g["is_required"] and count < max(1, g["min_select"]):
            raise unprocessable(
                f"Please choose {g['name']} for {product['name']}", "missing_required_modifier", group_id=g["id"]
            )

    # stable order: group sort, modifier sort
    picked.sort(key=lambda p: (next((g["sort_order"] for g in groups if g["id"] == p["group_id"]), 0), p["modifier_id"]))
    delta_total = sum(p["price_delta_centavos"] for p in picked)
    unit_price = product["price_centavos"] + delta_total
    if unit_price < 0:
        unit_price = 0
    return {
        "product_id": product["id"],
        "name": product["name"],
        "category_name": product["category_name"] or "",
        "station": product["station"],
        "base_price_centavos": product["price_centavos"],
        "unit_price_centavos": unit_price,
        "modifiers": picked,
    }


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------
def create_order(db: Database, ctx: Ctx, data: dict) -> dict:
    table_id = data.get("table_id")
    order_type = data.get("type") or ("dine_in" if table_id else "takeaway")
    if order_type not in ("dine_in", "takeaway"):
        raise unprocessable("type must be dine_in or takeaway", "invalid_type")
    guests = data.get("guests", 1)
    try:
        guests = max(0, min(99, int(guests)))
    except (TypeError, ValueError):
        raise unprocessable("guests must be a number", "invalid_guests")
    note = str(data.get("note") or "")[:240]
    with db.tx() as conn:
        if table_id is not None:
            table = _require_table(conn, int(table_id))
            existing = _active_order_on_table(conn, table["id"])
            if existing:
                raise conflict(
                    f"Table {table['name']} already has an open bill ({existing['order_no']})",
                    "table_in_use",
                    order=serialize_order(conn, existing["id"]),
                )
            order_type = "dine_in"
        else:
            if order_type == "dine_in":
                order_type = "takeaway"
        business_date = today_str()
        n = Database.next_seq(conn, f"order:{business_date}")
        order_no = f"{business_date.replace('-', '')}-{n:03d}"
        rates = _rates(conn)
        stamp = now_str()
        staff = ctx.staff or {}
        cur = conn.execute(
            "INSERT INTO orders(order_no, type, table_id, status, guests, server_id, server_name, note, business_date, "
            "opened_at, updated_at, tax_rate, service_rate, tax_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                order_no, order_type, table_id if order_type == "dine_in" else None, "open", guests,
                staff.get("id"), staff.get("name", ctx.actor), note, business_date, stamp, stamp,
                rates["tax_rate"], rates["service_rate"], rates["tax_mode"],
            ),
        )
        order_id = cur.lastrowid
        _recalc(conn, order_id)
        audit(conn, ctx, "order_opened", "order", order_id, {"order_no": order_no, "type": order_type, "table_id": table_id})
        opened = serialize_order(conn, order_id)
        notify_svc.notify_order_opened(conn, opened)
        return opened


def add_items(db: Database, ctx: Ctx, order_id: int, items: list[dict], order_rev: int | None = None) -> dict:
    """Add pending items. Additive: a stale ``order_rev`` never rejects the
    request, it only returns a ``warning`` so the tablet can refresh."""
    if not isinstance(items, list) or not items:
        raise unprocessable("No items to add", "empty_items")
    if len(items) > MAX_ITEMS_PER_ADD:
        raise unprocessable("Too many items in one request", "too_many_items")
    warnings: list[dict] = []
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        if order_rev is not None and int(order_rev) != order["rev"]:
            warnings.append({
                "code": "order_changed",
                "message": "This bill was updated on another device while you were offline. "
                           "Your items were added — review the bill for any new items.",
                "current_rev": order["rev"],
                "order_no": order["order_no"],
            })
        actor = ctx.actor
        stamp = now_str()
        for raw in items:
            if not isinstance(raw, dict):
                raise unprocessable("Each item must be an object", "invalid_item")
            try:
                product_id = int(raw.get("product_id"))
                qty = int(raw.get("qty", 1))
                seat = int(raw.get("seat", 1) or 1)
            except (TypeError, ValueError):
                raise unprocessable("product_id, qty and seat must be numbers", "invalid_item")
            if qty < 1 or qty > MAX_QTY:
                raise unprocessable(f"Quantity must be between 1 and {MAX_QTY}", "invalid_qty")
            if seat < 1 or seat > 30:
                raise unprocessable("Seat must be between 1 and 30", "invalid_seat")
            priced = price_item(conn, product_id, raw.get("modifier_ids") or [])
            note = str(raw.get("note") or "").strip()[:140]
            course = raw.get("course")
            if course not in ("drinks", "food"):
                course = "food" if priced["station"] == "kitchen" else "drinks"
            unit = priced["unit_price_centavos"]
            conn.execute(
                "INSERT INTO order_items(order_id, product_id, name, category_name, station, qty, unit_price_centavos, "
                "base_price_centavos, modifiers_json, note, status, seat, course, added_by, created_at, line_total_centavos) "
                "VALUES (?,?,?,?,?,?,?,?,?,?, 'pending', ?,?,?,?,?)",
                (
                    order_id, priced["product_id"], priced["name"], priced["category_name"], priced["station"], qty,
                    unit, priced["base_price_centavos"], json.dumps(priced["modifiers"], ensure_ascii=False), note,
                    seat, course, actor, stamp, unit * qty,
                ),
            )
        updated = _recalc_and_bump(conn, order_id)
        result = {"order": updated}
        if warnings:
            result["warning"] = warnings[0]
            result["warnings"] = warnings
        return result


def update_item(db: Database, ctx: Ctx, order_id: int, item_id: int, data: dict, order_rev: int | None = None) -> dict:
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        item = conn.execute("SELECT * FROM order_items WHERE id=? AND order_id=?", (item_id, order_id)).fetchone()
        if not item:
            raise not_found("Item")
        if item["status"] != "pending":
            raise conflict("Only items that have not been sent to the bar/kitchen can be edited. Void it instead.", "item_locked")
        qty = item["qty"]
        if "qty" in data and data["qty"] is not None:
            try:
                qty = int(data["qty"])
            except (TypeError, ValueError):
                raise unprocessable("qty must be a number", "invalid_qty")
            if qty < 1 or qty > MAX_QTY:
                raise unprocessable(f"Quantity must be between 1 and {MAX_QTY}", "invalid_qty")
        seat = item["seat"]
        if "seat" in data and data["seat"] is not None:
            try:
                seat = int(data["seat"])
            except (TypeError, ValueError):
                raise unprocessable("seat must be a number", "invalid_seat")
            if seat < 1 or seat > 30:
                raise unprocessable("Seat must be between 1 and 30", "invalid_seat")
        note = item["note"] if data.get("note") is None else str(data["note"]).strip()[:140]
        unit_price = item["unit_price_centavos"]
        base_price = item["base_price_centavos"]
        modifiers_json = item["modifiers_json"]
        if data.get("modifier_ids") is not None:
            if not item["product_id"]:
                raise unprocessable("This item's product no longer exists", "product_missing")
            priced = price_item(conn, item["product_id"], data["modifier_ids"])
            unit_price = priced["unit_price_centavos"]
            base_price = priced["base_price_centavos"]
            modifiers_json = json.dumps(priced["modifiers"], ensure_ascii=False)
        conn.execute(
            "UPDATE order_items SET qty=?, seat=?, note=?, unit_price_centavos=?, base_price_centavos=?, "
            "modifiers_json=?, line_total_centavos=? WHERE id=?",
            (qty, seat, note, unit_price, base_price, modifiers_json, unit_price * qty, item_id),
        )
        updated = _recalc_and_bump(conn, order_id)
        return {"order": updated}


def remove_item(db: Database, ctx: Ctx, order_id: int, item_id: int, order_rev: int | None = None) -> dict:
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        item = conn.execute("SELECT * FROM order_items WHERE id=? AND order_id=?", (item_id, order_id)).fetchone()
        if not item:
            raise not_found("Item")
        if item["status"] != "pending":
            raise conflict("This item was already sent. Ask a manager to void it instead.", "item_locked")
        conn.execute("DELETE FROM order_items WHERE id=?", (item_id,))
        updated = _recalc_and_bump(conn, order_id)
        return {"order": updated}


def update_order_meta(db: Database, ctx: Ctx, order_id: int, data: dict) -> dict:
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        guests = order["guests"]
        if data.get("guests") is not None:
            try:
                guests = max(0, min(99, int(data["guests"])))
            except (TypeError, ValueError):
                raise unprocessable("guests must be a number", "invalid_guests")
        note = order["note"] if data.get("note") is None else str(data["note"]).strip()[:240]
        conn.execute("UPDATE orders SET guests=?, note=? WHERE id=?", (guests, note, order_id))
        updated = _recalc_and_bump(conn, order_id)
        return {"order": updated}


# ---------------------------------------------------------------------------
# Firing to bar / kitchen
# ---------------------------------------------------------------------------
def fire_items(
    db: Database, ctx: Ctx, order_id: int, stations: list[str] | None = None,
    course: str | None = None, item_ids: list[int] | None = None, order_rev: int | None = None,
) -> dict:
    if stations is not None:
        stations = [s for s in stations if s in ("bar", "kitchen")]
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        pending = conn.execute(
            "SELECT * FROM order_items WHERE order_id=? AND status='pending' ORDER BY id", (order_id,)
        ).fetchall()
        selected = []
        for item in pending:
            if item["station"] not in ("bar", "kitchen"):
                continue
            if stations is not None and item["station"] not in stations:
                continue
            if course and item["course"] != course:
                continue
            if item_ids is not None and item["id"] not in item_ids:
                continue
            selected.append(item)
        if not selected:
            raise unprocessable("No pending items to send", "nothing_to_fire")

        business_date = order["business_date"]
        stamp = now_str()
        tickets_out: list[dict] = []
        settings = _shop_settings(conn)
        by_station: dict[str, list[sqlite3.Row]] = {}
        for item in selected:
            by_station.setdefault(item["station"], []).append(item)
        for station, items in by_station.items():
            ticket_no = Database.next_seq(conn, f"ticket:{business_date}")
            ticket_data = {
                "ticket_no": ticket_no,
                "station": station,
                "order_no": order["order_no"],
                "table_name": _table_name(conn, order["table_id"]),
                "order_type": order["type"],
                "guests": order["guests"],
                "server_name": order["server_name"],
                "created_at": stamp,
                "items": [item_public(i) for i in items],
            }
            width = printing.printer_config(conn, station)["width"]
            text = printing.render_ticket_text(ticket_data, width)
            cur = conn.execute(
                "INSERT INTO tickets(order_id, ticket_no, station, business_date, text, created_at, created_by) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, ticket_no, station, business_date, text, stamp, ctx.actor),
            )
            ticket_id = cur.lastrowid
            for item in items:
                conn.execute(
                    "UPDATE order_items SET status='fired', fired_at=?, ticket_id=?, ticket_no=? WHERE id=?",
                    (stamp, ticket_id, ticket_no, item["id"]),
                )
            job = printing.create_print_job(
                conn, ctx, "ticket", station, text, order_id=order_id, ticket_id=ticket_id
            )
            tickets_out.append({
                "id": ticket_id, "ticket_no": ticket_no, "station": station, "text": text,
                "item_ids": [i["id"] for i in items], "print_status": job["status"],
                "print_error": job["error"], "print_job_id": job["id"],
            })
        updated = _recalc_and_bump(conn, order_id)
        audit(conn, ctx, "items_fired", "order", order_id, {
            "tickets": [{"no": t["ticket_no"], "station": t["station"], "items": len(t["item_ids"])} for t in tickets_out]
        })
        return {"order": updated, "tickets": tickets_out}


def reprint_ticket(db: Database, ctx: Ctx, ticket_id: int) -> dict:
    with db.tx() as conn:
        ticket = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if not ticket:
            raise not_found("Ticket")
        job = printing.create_print_job(
            conn, ctx, "ticket", ticket["station"], ticket["text"],
            order_id=ticket["order_id"], ticket_id=ticket_id,
        )
        audit(conn, ctx, "ticket_reprinted", "ticket", ticket_id, {
            "ticket_no": ticket["ticket_no"], "station": ticket["station"], "print_status": job["status"]
        })
        return {"ticket": dict(ticket), "print_job": job}


def set_item_status(db: Database, ctx: Ctx, item_id: int, status: str, order_id: int | None = None) -> dict:
    if status not in ("ready", "served"):
        raise unprocessable("status must be 'ready' or 'served'", "invalid_status")
    with db.tx() as conn:
        if order_id is not None:
            item = conn.execute("SELECT * FROM order_items WHERE id=? AND order_id=?", (item_id, order_id)).fetchone()
        else:
            item = conn.execute("SELECT * FROM order_items WHERE id=?", (item_id,)).fetchone()
        if not item:
            raise not_found("Item")
        order = _get_order_row(conn, item["order_id"])
        _require_active(order)
        if item["status"] == "voided":
            raise conflict("This item was voided", "item_voided")
        if status == "ready":
            if item["status"] != "fired":
                raise conflict("Only fired (in-preparation) items can be marked ready", "invalid_transition")
            conn.execute("UPDATE order_items SET status='ready', ready_at=? WHERE id=?", (now_str(), item_id))
        else:  # served
            if item["status"] not in ("fired", "ready"):
                raise conflict("Only items sent to the bar/kitchen can be marked served", "invalid_transition")
            stamp = now_str()
            conn.execute(
                "UPDATE order_items SET status='served', ready_at=COALESCE(ready_at, ?), served_at=? WHERE id=?",
                (stamp, stamp, item_id),
            )
        updated = _recalc_and_bump(conn, order["id"])
        return {"order": updated, "item_id": item_id, "status": status}


def set_ticket_status(db: Database, ctx: Ctx, ticket_id: int, status: str) -> dict:
    if status not in ("ready", "served"):
        raise unprocessable("status must be 'ready' or 'served'", "invalid_status")
    with db.tx() as conn:
        ticket = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if not ticket:
            raise not_found("Ticket")
        order = _get_order_row(conn, ticket["order_id"])
        _require_active(order)
        items = conn.execute(
            "SELECT * FROM order_items WHERE ticket_id=? ORDER BY id", (ticket_id,)
        ).fetchall()
        stamp = now_str()
        changed = 0
        for item in items:
            if item["status"] == "voided":
                continue
            if status == "ready" and item["status"] == "fired":
                conn.execute("UPDATE order_items SET status='ready', ready_at=? WHERE id=?", (stamp, item["id"]))
                changed += 1
            elif status == "served" and item["status"] in ("fired", "ready"):
                conn.execute(
                    "UPDATE order_items SET status='served', ready_at=COALESCE(ready_at, ?), served_at=? WHERE id=?",
                    (stamp, stamp, item["id"]),
                )
                changed += 1
        if not changed:
            raise conflict("Nothing on this ticket can change to that status", "invalid_transition")
        updated = _recalc_and_bump(conn, order["id"])
        return {"order": updated, "ticket_id": ticket_id, "status": status}


def void_item(
    db: Database, ctx: Ctx, order_id: int, item_id: int, kind: str, reason: str,
    manager_pin: str | None = None, order_rev: int | None = None,
) -> dict:
    if kind not in ("void", "comp"):
        raise unprocessable("kind must be 'void' or 'comp'", "invalid_kind")
    reason = str(reason or "").strip()
    if len(reason) < 2:
        raise unprocessable("A reason is required to void or comp an item", "reason_required")
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        item = conn.execute("SELECT * FROM order_items WHERE id=? AND order_id=?", (item_id, order_id)).fetchone()
        if not item:
            raise not_found("Item")
        if item["status"] == "voided":
            raise conflict("This item is already voided", "already_voided")
        approval = verify_manager_pin(db, ctx, manager_pin)
        stamp = now_str()
        value = item["line_total_centavos"] or (item["unit_price_centavos"] * item["qty"])
        actor = ctx.actor
        approver = approval["approver"]
        if kind == "void":
            conn.execute(
                "UPDATE order_items SET status='voided', comped=0, void_kind='void', void_reason=?, voided_by=?, "
                "voided_at=?, line_total_centavos=0 WHERE id=?",
                (reason, f"{actor} (approved by {approver})" if approver != actor else actor, stamp, item_id),
            )
        else:
            conn.execute(
                "UPDATE order_items SET comped=1, void_kind='comp', comp_reason=?, void_reason=?, voided_by=?, "
                "voided_at=?, line_total_centavos=0 WHERE id=?",
                (reason, reason, f"{actor} (approved by {approver})" if approver != actor else actor, stamp, item_id),
            )
        updated = _recalc_and_bump(conn, order_id)
        audit(conn, ctx, f"item_{'voided' if kind == 'void' else 'comped'}", "order_item", item_id, {
            "order_id": order_id, "order_no": order["order_no"], "item": item["name"],
            "qty": item["qty"], "value_centavos": value, "reason": reason, "approved_by": approver,
            "was_status": item["status"],
        })
        where = f"Table {_table_name(conn, order['table_id'])}" if order["table_id"] else "Takeaway"
        verb = "Voided" if kind == "void" else "Comped"
        notify_svc.notify_void(
            conn,
            f"{verb} item: {item['qty']}× {item['name']} ({money_text(value)}) · #{order['order_no']} · {where}\n"
            f"Reason: {reason} · By {actor}" + (f" (approved by {approver})" if approver != actor else ""),
            order_id=order_id,
        )
        return {"order": updated, "approved_by": approver}


# ---------------------------------------------------------------------------
# Bill / transfer / merge / split / void order
# ---------------------------------------------------------------------------
def request_bill(db: Database, ctx: Ctx, order_id: int) -> dict:
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        changed = order["status"] == "open"
        if changed:
            conn.execute("UPDATE orders SET status='bill_requested' WHERE id=?", (order_id,))
        order = serialize_order(conn, order_id)
        if not order["active_item_count"]:
            raise unprocessable("Add items before requesting the bill", "empty_order")
        settings = _shop_settings(conn)
        width = printing.printer_config(conn, "receipt")["width"]
        text = printing.render_bill_text(order, order["items"], settings, width)
        job = printing.create_print_job(conn, ctx, "bill", "receipt", text, order_id=order_id)
        if changed:
            _bump(conn, order_id)
        order = serialize_order(conn, order_id)
        audit(conn, ctx, "bill_requested", "order", order_id, {"order_no": order["order_no"], "print_status": job["status"]})
        return {"order": order, "bill_text": text, "print_job": job}


def apply_discount(db: Database, ctx: Ctx, order_id: int, data: dict) -> dict:
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        dtype = data.get("type")
        reason = str(data.get("reason") or "").strip()[:120]
        if dtype in (None, "", "none"):
            conn.execute(
                "UPDATE orders SET discount_type=NULL, discount_value=0, discount_reason='', discount_by='' WHERE id=?",
                (order_id,),
            )
            detail = {"cleared": True}
        else:
            if dtype not in ("percent", "amount"):
                raise unprocessable("Discount type must be percent or amount", "invalid_discount")
            try:
                value = int(data.get("value", 0))
            except (TypeError, ValueError):
                raise unprocessable("Discount value must be a whole number", "invalid_discount")
            if dtype == "percent" and not (0 <= value <= 100):
                raise unprocessable("Percent discount must be between 0 and 100", "invalid_discount")
            if dtype == "amount" and value < 0:
                raise unprocessable("Discount amount cannot be negative", "invalid_discount")
            if dtype == "amount" and value > order["subtotal_centavos"]:
                raise unprocessable("Discount cannot be more than the subtotal", "invalid_discount")
            conn.execute(
                "UPDATE orders SET discount_type=?, discount_value=?, discount_reason=?, discount_by=? WHERE id=?",
                (dtype, value, reason, ctx.actor, order_id),
            )
            detail = {"type": dtype, "value": value, "reason": reason}
        updated = _recalc_and_bump(conn, order_id)
        audit(conn, ctx, "discount_changed", "order", order_id, {"order_no": order["order_no"], **detail})
        return {"order": updated}


def transfer_order(db: Database, ctx: Ctx, order_id: int, table_id: int, order_rev: int | None = None) -> dict:
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        table = _require_table(conn, int(table_id))
        if order["table_id"] == table["id"]:
            raise unprocessable(f"This bill is already on table {table['name']}", "same_table")
        other = _active_order_on_table(conn, table["id"], exclude_order_id=order_id)
        if other:
            raise conflict(
                f"Table {table['name']} already has an open bill. Merge the bills instead.",
                "table_in_use", order=serialize_order(conn, other["id"]),
            )
        old_table = _table_name(conn, order["table_id"])
        conn.execute("UPDATE orders SET table_id=?, type='dine_in' WHERE id=?", (table["id"], order_id))
        updated = _recalc_and_bump(conn, order_id)
        audit(conn, ctx, "table_transferred", "order", order_id, {
            "order_no": order["order_no"], "from": old_table, "to": table["name"]
        })
        return {"order": updated}


def merge_orders(
    db: Database, ctx: Ctx, source_order_id: int, target_order_id: int,
    source_rev: int | None = None, target_rev: int | None = None,
) -> dict:
    if int(source_order_id) == int(target_order_id):
        raise unprocessable("Cannot merge a bill into itself", "same_order")
    with db.tx() as conn:
        source = _get_order_row(conn, source_order_id)
        target = _get_order_row(conn, target_order_id)
        _require_active(source)
        _require_active(target)
        _check_rev(source["rev"], source_rev, serialize_order(conn, source_order_id))
        _check_rev(target["rev"], target_rev, serialize_order(conn, target_order_id))
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount_centavos),0) AS s FROM payments WHERE order_id=?", (source_order_id,)
        ).fetchone()["s"]
        if paid:
            raise conflict("The bill being merged already has a payment recorded. Move its items instead.", "has_payments")
        stamp = now_str()
        conn.execute("UPDATE order_items SET order_id=? WHERE order_id=?", (target_order_id, source_order_id))
        conn.execute("UPDATE tickets SET order_id=? WHERE order_id=?", (target_order_id, source_order_id))
        if source["note"]:
            combined = (target["note"] + " | " + source["note"]).strip(" |")[:240]
            conn.execute("UPDATE orders SET note=? WHERE id=?", (combined, target_order_id))
        conn.execute(
            "UPDATE orders SET status='merged', merged_into_id=?, closed_at=?, closed_by=? WHERE id=?",
            (target_order_id, stamp, ctx.actor, source_order_id),
        )
        _recalc(conn, source_order_id)
        _bump(conn, source_order_id)
        _recalc(conn, target_order_id)
        _bump(conn, target_order_id)
        audit(conn, ctx, "orders_merged", "order", source_order_id, {
            "source": source["order_no"], "source_table": _table_name(conn, source["table_id"]),
            "target": target["order_no"], "target_table": _table_name(conn, target["table_id"]),
        })
        display_svc.on_orders_merged(conn, source_order_id, target_order_id)
        return {"order": serialize_order(conn, target_order_id), "merged_order": serialize_order(conn, source_order_id)}


def split_order(
    db: Database, ctx: Ctx, order_id: int, item_ids: list[int] | None = None,
    seats: list[int] | None = None, target_table_id: int | None = None, order_rev: int | None = None,
) -> dict:
    with db.tx() as conn:
        source = _get_order_row(conn, order_id)
        _require_active(source)
        _check_rev(source["rev"], order_rev, serialize_order(conn, order_id))
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount_centavos),0) AS s FROM payments WHERE order_id=?", (order_id,)
        ).fetchone()["s"]
        if paid:
            raise conflict("Payments are already recorded on this bill, so it cannot be split. Use Split bill before paying.", "has_payments")
        items = conn.execute(
            "SELECT * FROM order_items WHERE order_id=? AND status<>'voided' ORDER BY id", (order_id,)
        ).fetchall()
        selected: list[sqlite3.Row] = []
        if item_ids is not None:
            wanted = set()
            for i in item_ids:
                try:
                    wanted.add(int(i))
                except (TypeError, ValueError):
                    raise unprocessable("item_ids must be integers", "invalid_items")
            selected = [i for i in items if i["id"] in wanted]
            missing = wanted - {i["id"] for i in selected}
            if missing:
                raise unprocessable("Some selected items are not on this bill", "invalid_items", item_ids=sorted(missing))
        elif seats is not None:
            seat_set = set()
            for s in seats:
                try:
                    seat_set.add(int(s))
                except (TypeError, ValueError):
                    raise unprocessable("seats must be integers", "invalid_seats")
            selected = [i for i in items if i["seat"] in seat_set]
        if not selected:
            raise unprocessable("Select at least one item or seat to move to the new bill", "nothing_selected")
        if len(selected) >= len(items):
            raise unprocessable("At least one item must stay on the original bill", "split_all_items")

        new_table_id = None
        if target_table_id is not None:
            table = _require_table(conn, int(target_table_id))
            if table["id"] == source["table_id"]:
                raise unprocessable("Choose a different table for the split bill", "same_table")
            if _active_order_on_table(conn, table["id"]):
                raise conflict(f"Table {table['name']} already has an open bill", "table_in_use")
            new_table_id = table["id"]

        business_date = today_str()
        n = Database.next_seq(conn, f"order:{business_date}")
        new_order_no = f"{business_date.replace('-', '')}-{n:03d}"
        stamp = now_str()
        staff = ctx.staff or {}
        cur = conn.execute(
            "INSERT INTO orders(order_no, type, table_id, status, guests, server_id, server_name, note, business_date, "
            "opened_at, updated_at, tax_rate, service_rate, tax_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_order_no, "takeaway" if new_table_id is None else "dine_in", new_table_id, "open",
                max(1, len({i["seat"] for i in selected})), staff.get("id"), source["server_name"] or ctx.actor,
                "", business_date, stamp, stamp, source["tax_rate"], source["service_rate"], source["tax_mode"],
            ),
        )
        new_id = cur.lastrowid
        for item in selected:
            conn.execute("UPDATE order_items SET order_id=? WHERE id=?", (new_id, item["id"]))
        _recalc(conn, new_id)
        _bump(conn, new_id)
        source_updated = _recalc_and_bump(conn, order_id)
        audit(conn, ctx, "order_split", "order", order_id, {
            "source": source["order_no"], "new_order": new_order_no,
            "items": [{"name": i["name"], "qty": i["qty"]} for i in selected],
            "target_table": _table_name(conn, new_table_id),
        })
        return {"order": source_updated, "new_order": serialize_order(conn, new_id)}


def void_order(db: Database, ctx: Ctx, order_id: int, reason: str, manager_pin: str | None = None) -> dict:
    reason = str(reason or "").strip()
    if len(reason) < 2:
        raise unprocessable("A reason is required to void a bill", "reason_required")
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount_centavos),0) AS s FROM payments WHERE order_id=?", (order_id,)
        ).fetchone()["s"]
        if paid:
            raise conflict("This bill already has a payment recorded and cannot be voided.", "has_payments")
        approval = verify_manager_pin(db, ctx, manager_pin)
        stamp = now_str()
        conn.execute(
            "UPDATE order_items SET status='voided', comped=0, void_kind='void', void_reason=?, voided_by=?, "
            "voided_at=?, line_total_centavos=0 WHERE order_id=? AND status<>'voided'",
            (reason, f"{ctx.actor} (approved by {approval['approver']})", stamp, order_id),
        )
        conn.execute(
            "UPDATE orders SET status='voided', closed_at=?, closed_by=?, discount_type=NULL, discount_value=0 WHERE id=?",
            (stamp, ctx.actor, order_id),
        )
        _recalc(conn, order_id)
        _bump(conn, order_id)
        audit(conn, ctx, "order_voided", "order", order_id, {
            "order_no": order["order_no"], "table": _table_name(conn, order["table_id"]),
            "subtotal_centavos": order["subtotal_centavos"], "reason": reason, "approved_by": approval["approver"],
        })
        where = f"Table {_table_name(conn, order['table_id'])}" if order["table_id"] else "Takeaway"
        notify_svc.notify_void(
            conn,
            f"Bill voided: #{order['order_no']} · {where} · {money_text(order['subtotal_centavos'] - order['discount_centavos'] + order['service_centavos'])}\n"
            f"Reason: {reason} · By {ctx.actor} (approved by {approval['approver']})",
            order_id=order_id,
        )
        display_svc.on_order_voided(conn, order_id)
        return {"order": serialize_order(conn, order_id), "approved_by": approval["approver"]}


# ---------------------------------------------------------------------------
# Payments & checkout
# ---------------------------------------------------------------------------
def _validate_payment(p: dict) -> dict:
    if not isinstance(p, dict):
        raise unprocessable("Payment must be an object", "invalid_payment")
    method = p.get("method")
    if method not in PAYMENT_METHODS:
        raise unprocessable(f"Payment method must be one of {', '.join(PAYMENT_METHODS)}", "invalid_method")
    try:
        amount = int(p.get("amount_centavos", 0))
    except (TypeError, ValueError):
        raise unprocessable("Payment amount must be whole centavos", "invalid_amount")
    if amount <= 0:
        raise unprocessable("Payment amount must be greater than zero", "invalid_amount")
    tendered = p.get("tendered_centavos")
    if method == "cash":
        if tendered is None:
            tendered = amount
        try:
            tendered = int(tendered)
        except (TypeError, ValueError):
            raise unprocessable("Cash tendered must be whole centavos", "invalid_amount")
        if tendered < amount:
            raise unprocessable("Cash tendered is less than the amount applied", "cash_short")
        change = tendered - amount
    else:
        tendered = amount
        change = 0
    return {
        "method": method,
        "amount_centavos": amount,
        "tendered_centavos": tendered,
        "change_centavos": change,
        "reference": str(p.get("reference") or "").strip()[:80],
    }


def add_payment(db: Database, ctx: Ctx, order_id: int, payment: dict, order_rev: int | None = None) -> dict:
    """Record a partial payment (bill stays open until fully paid)."""
    clean = _validate_payment(payment)
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        if order["total_centavos"] <= 0:
            raise unprocessable("Nothing to pay on this bill", "nothing_to_pay")
        remaining = order["total_centavos"] - order["paid_centavos"]
        if clean["amount_centavos"] > remaining:
            raise unprocessable(
                f"Payment is more than the remaining balance ({money_text(remaining)})",
                "amount_exceeds_balance", remaining_centavos=remaining,
            )
        stamp = now_str()
        conn.execute(
            "INSERT INTO payments(order_id, method, amount_centavos, tendered_centavos, change_centavos, reference, "
            "created_at, cashier, business_date) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                order_id, clean["method"], clean["amount_centavos"], clean["tendered_centavos"],
                clean["change_centavos"], clean["reference"], stamp, ctx.actor, order["business_date"],
            ),
        )
        updated = _recalc_and_bump(conn, order_id)
        audit(conn, ctx, "payment_recorded", "order", order_id, {
            "order_no": order["order_no"], "method": clean["method"], "amount_centavos": clean["amount_centavos"],
            "reference": clean["reference"], "remaining_centavos": updated["balance_centavos"],
        })
        return {"order": updated}


def checkout(
    db: Database, ctx: Ctx, order_id: int, payments: list[dict] | None = None,
    order_rev: int | None = None, print_receipt: bool = True, note: str | None = None,
) -> dict:
    """Settle and close a bill. Payments must cover exactly the remaining balance."""
    payments = payments or []
    if not isinstance(payments, list):
        raise unprocessable("payments must be a list", "invalid_payment")
    with db.tx() as conn:
        order = _get_order_row(conn, order_id)
        _require_active(order)
        _check_rev(order["rev"], order_rev, serialize_order(conn, order_id))
        if not conn.execute(
            "SELECT 1 FROM order_items WHERE order_id=? AND status<>'voided' LIMIT 1", (order_id,)
        ).fetchone():
            raise unprocessable("This bill has no chargeable items. Void it instead.", "empty_order")
        remaining = order["total_centavos"] - order["paid_centavos"]
        cleaned = [_validate_payment(p) for p in payments]
        given = sum(p["amount_centavos"] for p in cleaned)
        if remaining > 0 and given != remaining:
            raise unprocessable(
                f"Payments must add up to the remaining balance of {money_text(remaining)}"
                + (f" (got {money_text(given)})" if given else ""),
                "payment_mismatch", remaining_centavos=remaining, given_centavos=given,
            )
        if remaining <= 0 and cleaned:
            raise unprocessable("This bill is already fully paid. Press Complete sale to close it.", "already_paid")
        stamp = now_str()
        for p in cleaned:
            conn.execute(
                "INSERT INTO payments(order_id, method, amount_centavos, tendered_centavos, change_centavos, reference, "
                "created_at, cashier, business_date) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    order_id, p["method"], p["amount_centavos"], p["tendered_centavos"], p["change_centavos"],
                    p["reference"], stamp, ctx.actor, order["business_date"],
                ),
            )
        _recalc(conn, order_id)
        n = Database.next_seq(conn, f"receipt:{order['business_date']}")
        receipt_no = f"R-{order['business_date'].replace('-', '')}-{n:04d}"
        conn.execute(
            "UPDATE orders SET status='closed', closed_at=?, closed_by=?, receipt_no=?, note=? WHERE id=?",
            (stamp, ctx.actor, receipt_no, order["note"] if note is None else str(note).strip()[:240], order_id),
        )
        _bump(conn, order_id)
        order_ser = serialize_order(conn, order_id)
        text = order_receipt_text(conn, order_ser, order_ser["payments"], receipt_no)
        job = None
        if print_receipt:
            job = printing.create_print_job(
                conn, ctx, "receipt", "receipt", text, order_id=order_id, receipt_no=receipt_no
            )
        audit(conn, ctx, "checkout_completed", "order", order_id, {
            "order_no": order["order_no"], "receipt_no": receipt_no, "total_centavos": order_ser["total_centavos"],
            "payments": [{"method": p["method"], "amount_centavos": p["amount_centavos"]} for p in order_ser["payments"]],
            "change_centavos": order_ser["change_centavos"],
        })
        notify_svc.notify_sale(conn, order_ser)
        display_svc.set_thankyou(conn, order_ser)
        return {
            "order": order_ser,
            "receipt_no": receipt_no,
            "receipt_text": text,
            "print_job": job,
            "change_centavos": order_ser["change_centavos"],
        }


def get_closed_order(db: Database, order_id: int) -> dict:
    with db.read() as conn:
        order = serialize_order(conn, order_id)
        if order["status"] != "closed":
            raise unprocessable("Only a closed order has a receipt", "not_closed")
        order["receipt_text"] = order_receipt_text(conn, order, order["payments"], order["receipt_no"] or "")
        return order


# ---------------------------------------------------------------------------
# Kitchen display snapshot
# ---------------------------------------------------------------------------
def kds_tickets(conn: sqlite3.Connection) -> list[dict]:
    """Active fired/ready tickets derived from live items (works after merges/splits)."""
    rows = conn.execute(
        "SELECT i.*, t.ticket_no AS ticket_no, t.station AS ticket_station, t.created_at AS ticket_created_at, "
        "o.order_no, o.type AS order_type, o.table_id, o.server_name, o.guests, o.status AS order_status "
        "FROM order_items i JOIN tickets t ON t.id = i.ticket_id JOIN orders o ON o.id = i.order_id "
        "WHERE i.ticket_id IS NOT NULL AND i.status IN ('fired','ready') "
        "AND o.status IN ('open','bill_requested') ORDER BY t.id, i.id"
    ).fetchall()
    grouped: dict[int, dict] = {}
    for r in rows:
        tid = r["ticket_id"]
        if tid not in grouped:
            grouped[tid] = {
                "id": tid,
                "ticket_no": r["ticket_no"],
                "station": r["ticket_station"],
                "created_at": r["ticket_created_at"],
                "order_id": r["order_id"],
                "order_no": r["order_no"],
                "table_name": _table_name(conn, r["table_id"]),
                "order_type": r["order_type"],
                "server_name": r["server_name"],
                "items": [],
            }
        item = item_public(r)
        item["ticket_id"] = tid
        grouped[tid]["items"].append(item)
    tickets = []
    for t in grouped.values():
        item_states = {i["status"] for i in t["items"]}
        if item_states == {"ready"}:
            t["state"] = "ready"
        elif "ready" in item_states:
            t["state"] = "partial"
        else:
            t["state"] = "new"
        tickets.append(t)
    return tickets
