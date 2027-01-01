"""Telegram bot notifications for orders, sales and voids.

Messages are written to ``notify_queue`` inside the same transaction as the
order/sale, then a background worker sends them to the Telegram Bot API with
retries (3 attempts, 30 s / 120 s backoff). Works offline: messages wait in the
queue until the internet comes back.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import timedelta

from ..config import VERSION
from ..db import Database
from ..util import now, now_str

MAX_ATTEMPTS = 3
RETRY_DELAYS = (30, 120)  # seconds before attempt 2 and 3


def _b(conn, key: str, default: str = "0") -> bool:
    return Database.get_setting(conn, key, default) == "1"


def telegram_config(conn) -> dict:
    return {
        "enabled": _b(conn, "telegram_enabled"),
        "token": Database.get_setting(conn, "telegram_bot_token", ""),
        "chat_id": Database.get_setting(conn, "telegram_chat_id", ""),
        "api_base": Database.get_setting(conn, "telegram_api_base", "https://api.telegram.org").rstrip("/"),
        "on_order": _b(conn, "telegram_on_order", "1"),
        "on_sale": _b(conn, "telegram_on_sale", "1"),
        "on_void": _b(conn, "telegram_on_void", "1"),
    }


def mask_token(token: str) -> str:
    token = token or ""
    if not token:
        return ""
    return "••••" + token[-4:] if len(token) > 4 else "••••"


def _peso(centavos: int) -> str:
    # telegram is UTF-8 so the peso sign is fine; format with comma thousands
    sign = "-" if centavos < 0 else ""
    c = abs(int(centavos))
    return f"{sign}₱{c // 100:,}.{c % 100:02d}"


def _where(order: dict) -> str:
    if order.get("table_name"):
        return f"Table {order['table_name']}"
    return "Takeaway" if order.get("type") == "takeaway" else "Dine-in"


def _items_summary(order: dict, limit: int = 8) -> str:
    items = [i for i in order.get("items") or [] if i.get("status") != "voided"]
    parts = []
    for it in items[:limit]:
        mods = ", ".join(m.get("name", "") for m in it.get("modifiers") or [])
        note = f" [{it['note']}]" if it.get("note") else ""
        parts.append(f"{it['qty']}× {it['name']}" + (f" ({mods})" if mods else "") + note)
    if len(items) > limit:
        parts.append(f"… +{len(items) - limit} more")
    return "; ".join(parts) if parts else "(no items yet)"


def _insert(conn, kind: str, text: str, order_id: int | None = None) -> int | None:
    cur = conn.execute(
        "INSERT INTO notify_queue(kind, order_id, text, status, attempts, created_at, next_attempt_at) "
        "VALUES (?,?,?, 'pending', 0, ?, ?)",
        (kind, order_id, text[:3800], now_str(), now_str()),
    )
    return cur.lastrowid


def _emit(conn, kind: str, text: str, order_id: int | None, toggle: str) -> int | None:
    cfg = telegram_config(conn)
    if not cfg["enabled"] or not cfg["token"] or not cfg["chat_id"] or not cfg[toggle]:
        return None
    return _insert(conn, kind, text, order_id)


def notify_order_opened(conn, order: dict) -> int | None:
    shop = Database.get_setting(conn, "shop_name", "CafePOS")
    lines = [
        f"🧾 New order · {shop}",
        f"#{order.get('order_no', '')} · {_where(order)} · {order.get('guests', 1)} guest(s)",
        f"Server: {order.get('server_name') or '—'}",
    ]
    if order.get("note"):
        lines.append(f"Note: {order['note']}")
    return _emit(conn, "order", "\n".join(lines), order.get("id"), "on_order")


def notify_order_items_added(conn, order: dict, new_items: list[dict]) -> int | None:
    """Optional extra ping when items are added to an open bill."""
    return None


def notify_sale(conn, order: dict) -> int | None:
    shop = Database.get_setting(conn, "shop_name", "CafePOS")
    lines = [
        f"✅ Sale completed · {shop}",
        f"Receipt {order.get('receipt_no', '')} · #{order.get('order_no', '')} · {_where(order)}",
        f"Items: {_items_summary(order)}",
        f"Total: {_peso(order.get('total_centavos', 0))}"
        + (f" (discount {_peso(order.get('discount_centavos', 0))})" if order.get("discount_centavos") else ""),
    ]
    pays = order.get("payments") or []
    if pays:
        lines.append("Paid: " + " · ".join(f"{p['method'].upper()} {_peso(p['amount_centavos'])}" for p in pays))
    if order.get("change_centavos"):
        lines.append(f"Change: {_peso(order['change_centavos'])}")
    lines.append(f"Cashier: {order.get('closed_by') or '—'}")
    return _emit(conn, "sale", "\n".join(lines), order.get("id"), "on_sale")


def notify_void(conn, text: str, order_id: int | None = None) -> int | None:
    return _emit(conn, "void", "⚠️ " + text, order_id, "on_void")


def enqueue_test(conn, text: str) -> int:
    return _insert(conn, "test", text, None)


# ---------------------------------------------------------------------------
# Transport + worker
# ---------------------------------------------------------------------------
def send_telegram_message(cfg: dict, text: str, timeout: float = 8.0) -> tuple[bool, str]:
    token = (cfg.get("token") or "").strip()
    chat_id = str(cfg.get("chat_id") or "").strip()
    api_base = (cfg.get("api_base") or "https://api.telegram.org").rstrip("/")
    if not token or not chat_id:
        return False, "Telegram bot token / chat id not configured"
    url = f"{api_base}/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": True}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw or "{}")
        if data.get("ok"):
            return True, ""
        return False, str(data.get("description") or "Telegram API returned ok=false")[:300]
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
            desc = body.get("description") or str(exc)
        except Exception:  # noqa: BLE001
            desc = str(exc)
        return False, desc[:300]
    except Exception as exc:  # noqa: BLE001 - network errors
        return False, str(exc)[:300]


def process_queue_once(db: Database, timeout: float = 8.0) -> dict:
    """Send due pending messages. Returns counts {sent, retried, failed, skipped}."""
    stamp = now_str()
    with db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM notify_queue WHERE status='pending' AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
            "ORDER BY id LIMIT 25",
            (stamp,),
        ).fetchall()
        cfg = telegram_config(conn)
    if not rows:
        return {"sent": 0, "retried": 0, "failed": 0, "skipped": 0}
    if not cfg["enabled"] or not cfg["token"] or not cfg["chat_id"]:
        # keep messages queued until the bot is enabled/configured again
        return {"sent": 0, "retried": 0, "failed": 0, "skipped": len(rows)}
    sent = retried = failed = 0
    for row in rows:
        ok, error = send_telegram_message(cfg, row["text"], timeout=timeout)
        attempts = int(row["attempts"]) + 1
        with db.tx() as conn:
            if ok:
                conn.execute(
                    "UPDATE notify_queue SET status='sent', attempts=?, sent_at=?, last_error='', next_attempt_at=NULL WHERE id=?",
                    (attempts, now_str(), row["id"]),
                )
                sent += 1
            elif attempts >= MAX_ATTEMPTS:
                conn.execute(
                    "UPDATE notify_queue SET status='failed', attempts=?, last_error=?, next_attempt_at=NULL WHERE id=?",
                    (attempts, error[:300], row["id"]),
                )
                failed += 1
            else:
                delay = RETRY_DELAYS[min(attempts - 1, len(RETRY_DELAYS) - 1)]
                retry_at = (now() + timedelta(seconds=delay)).strftime("%Y-%m-%d %H:%M:%S")
                conn.execute(
                    "UPDATE notify_queue SET attempts=?, last_error=?, next_attempt_at=? WHERE id=?",
                    (attempts, error[:300], retry_at, row["id"]),
                )
                retried += 1
    return {"sent": sent, "retried": retried, "failed": failed, "skipped": 0}


def recent_queue(db: Database, limit: int = 30) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM notify_queue ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def send_test(db: Database, timeout: float = 8.0) -> dict:
    with db.read() as conn:
        cfg = telegram_config(conn)
        shop = Database.get_setting(conn, "shop_name", "CafePOS")
    text = (
        f"✅ CafePOS test notification for {shop}\n"
        f"Version {VERSION} · {now_str()}\n"
        "If you can read this, Telegram notifications are working."
    )
    ok, error = send_telegram_message(cfg, text, timeout=timeout)
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO notify_queue(kind, order_id, text, status, attempts, last_error, created_at, sent_at, next_attempt_at) "
            "VALUES ('test', NULL, ?, ?, 1, ?, ?, ?, NULL)",
            (text, "sent" if ok else "failed", "" if ok else error[:300], now_str(), now_str() if ok else None),
        )
    return {"ok": ok, "error": error}
