"""Customer display (second screen) state.

The staff device "follows" a bill onto the customer-facing screen (usually a
small monitor or tablet in a browser pointing at /display?key=...). The server
stores which bill is being shown in ``settings.display_state_json`` and builds a
small, non-sensitive payload that is pushed to display WebSockets on every
change.

Modes:
  idle       welcome screen (shop name, welcome text)
  bill       live items + running total of the followed bill
  thankyou   shown after checkout (total, change due, thank-you text)
"""
from __future__ import annotations

from ..db import Database
from ..util import now_str

STATE_KEY = "display_state_json"


def _state(conn) -> dict:
    data = Database.get_json_setting(conn, STATE_KEY, None)
    return data if isinstance(data, dict) else {"mode": "idle"}


def _save(conn, state: dict) -> None:
    Database.set_setting(conn, STATE_KEY, state)


def set_follow(conn, order_id: int) -> None:
    order = conn.execute("SELECT id, status FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order or order["status"] not in ("open", "bill_requested"):
        return
    _save(conn, {"mode": "bill", "order_id": int(order_id), "at": now_str()})


def set_idle(conn) -> None:
    _save(conn, {"mode": "idle", "at": now_str()})


def set_thankyou(conn, order: dict) -> None:
    """``order`` is a serialized (just closed) order."""
    _save(conn, {
        "mode": "thankyou",
        "order_id": order.get("id"),
        "order_no": order.get("order_no", ""),
        "receipt_no": order.get("receipt_no", ""),
        "table_name": order.get("table_name"),
        "total_centavos": order.get("total_centavos", 0),
        "change_centavos": order.get("change_centavos", 0),
        "at": now_str(),
    })


def on_order_voided(conn, order_id: int) -> None:
    st = _state(conn)
    if st.get("mode") == "bill" and int(st.get("order_id") or 0) == int(order_id):
        set_idle(conn)


def on_orders_merged(conn, source_id: int, target_id: int) -> None:
    st = _state(conn)
    if st.get("mode") == "bill" and int(st.get("order_id") or 0) == int(source_id):
        _save(conn, {"mode": "bill", "order_id": int(target_id), "at": now_str()})


def build_payload(conn) -> dict:
    from .orders import serialize_order  # local import to avoid a circular import

    state = _state(conn)
    mode = state.get("mode", "idle")
    payload = {
        "mode": mode,
        "shop_name": Database.get_setting(conn, "shop_name", "CafePOS"),
        "shop_address": Database.get_setting(conn, "shop_address", ""),
        "currency": Database.get_setting(conn, "currency", "₱"),
        "welcome_text": Database.get_setting(conn, "display_welcome_text", ""),
        "thankyou_text": Database.get_setting(conn, "display_thankyou_text", ""),
        "thanks_seconds": _int_setting(conn, "display_thanks_seconds", 15),
        "server_time": now_str(),
    }
    if mode == "bill":
        order_id = state.get("order_id")
        order = None
        if order_id:
            try:
                order = serialize_order(conn, int(order_id))
            except Exception:  # noqa: BLE001 - order vanished → back to idle
                order = None
        if not order or order["status"] not in ("open", "bill_requested"):
            payload["mode"] = "idle"
            return payload
        payload["order"] = {
            "id": order["id"],
            "order_no": order["order_no"],
            "table_name": order["table_name"],
            "type": order["type"],
            "guests": order["guests"],
            "status": order["status"],
            "opened_at": order["opened_at"],
            "items": [
                {
                    "name": it["name"],
                    "qty": it["qty"],
                    "modifiers": [m.get("name", "") for m in it.get("modifiers") or []],
                    "note": it.get("note", ""),
                    "comped": bool(it.get("comped")),
                    "seat": it.get("seat", 1),
                    "line_total_centavos": it.get("line_total_centavos", 0),
                    "status": it.get("status", "pending"),
                }
                for it in order["items"]
                if it["status"] != "voided"
            ],
            "subtotal_centavos": order["subtotal_centavos"],
            "discount_centavos": order["discount_centavos"],
            "service_centavos": order["service_centavos"],
            "tax_centavos": order["tax_centavos"],
            "total_centavos": order["total_centavos"],
            "discount_type": order.get("discount_type"),
            "discount_value": order.get("discount_value"),
            "tax_rate": order.get("tax_rate"),
            "tax_mode": order.get("tax_mode"),
        }
    elif mode == "thankyou":
        payload["thanks"] = {
            "order_id": state.get("order_id"),
            "order_no": state.get("order_no", ""),
            "receipt_no": state.get("receipt_no", ""),
            "table_name": state.get("table_name"),
            "total_centavos": state.get("total_centavos", 0),
            "change_centavos": state.get("change_centavos", 0),
            "at": state.get("at", ""),
        }
    return payload


def _int_setting(conn, key: str, default: int) -> int:
    try:
        return int(Database.get_setting(conn, key, str(default)) or default)
    except ValueError:
        return default


def display_enabled(conn) -> bool:
    return Database.get_setting(conn, "customer_display_enabled", "0") == "1"


def display_url_path(conn) -> str:
    key = Database.get_setting(conn, "customer_display_key", "")
    return f"/display?key={key}" if key else "/display"
