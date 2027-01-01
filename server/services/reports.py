"""X / Z reports, void log, sales history and CSV/JSON exports."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from collections import defaultdict

from ..db import Database, audit
from ..errors import not_found, unprocessable
from ..util import now_str, today_str
from .orders import parse_mods

METHOD_LABELS = {"cash": "Cash", "card": "Card", "gcash": "GCash", "ewallet": "E-Wallet", "other": "Other"}


def _one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> sqlite3.Row:
    return conn.execute(sql, params).fetchone()


def _date_key(date: str) -> str:
    date = (date or "").strip()
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise unprocessable("date must be YYYY-MM-DD", "invalid_date")
    return date


def _report_data(conn: sqlite3.Connection, date: str) -> dict:
    date = _date_key(date)
    closed = conn.execute(
        "SELECT * FROM orders WHERE business_date=? AND status='closed' ORDER BY closed_at, id", (date,)
    ).fetchall()
    order_ids = [o["id"] for o in closed]

    totals = {
        "orders_count": len(closed),
        "guests": sum(o["guests"] or 0 for o in closed),
        "gross_sales_centavos": sum(o["subtotal_centavos"] for o in closed),
        "discounts_centavos": sum(o["discount_centavos"] for o in closed),
        "service_charge_centavos": sum(o["service_centavos"] for o in closed),
        "tax_centavos": sum(o["tax_centavos"] for o in closed),
        "net_sales_centavos": sum(o["total_centavos"] for o in closed),
        "avg_ticket_centavos": (sum(o["total_centavos"] for o in closed) // len(closed)) if closed else 0,
        "change_centavos": sum(o["change_centavos"] for o in closed),
    }

    # payments on closed bills of that business date
    pay_rows = conn.execute(
        "SELECT p.method, COUNT(*) AS n, COALESCE(SUM(p.amount_centavos),0) AS amount, "
        "COALESCE(SUM(p.tendered_centavos),0) AS tendered "
        "FROM payments p JOIN orders o ON o.id=p.order_id "
        "WHERE o.business_date=? AND o.status='closed' GROUP BY p.method", (date,)
    ).fetchall()
    pay_map = {r["method"]: r for r in pay_rows}
    payments = []
    for method in ("cash", "card", "gcash", "ewallet", "other"):
        r = pay_map.get(method)
        payments.append({
            "method": method, "label": METHOD_LABELS[method],
            "count": r["n"] if r else 0,
            "amount_centavos": r["amount"] if r else 0,
            "tendered_centavos": r["tendered"] if r else 0,
        })
    totals["collected_centavos"] = sum(p["amount_centavos"] for p in payments)

    # items: top sellers / modifiers / categories / hourly
    top_items: dict[str, dict] = {}
    top_mods: dict[str, dict] = {}
    cats: dict[str, dict] = {}
    hourly = {h: {"hour": h, "orders": 0, "sales_centavos": 0} for h in range(24)}
    order_types = {"dine_in": {"orders": 0, "sales_centavos": 0}, "takeaway": {"orders": 0, "sales_centavos": 0}}

    for o in closed:
        hour = 0
        try:
            hour = int((o["closed_at"] or "00:00:00")[11:13])
        except ValueError:
            pass
        hourly[hour]["orders"] += 1
        hourly[hour]["sales_centavos"] += o["total_centavos"]
        ot = order_types.setdefault(o["type"], {"orders": 0, "sales_centavos": 0})
        ot["orders"] += 1
        ot["sales_centavos"] += o["total_centavos"]

    if order_ids:
        placeholders = ",".join("?" for _ in order_ids)
        items = conn.execute(
            f"SELECT * FROM order_items WHERE order_id IN ({placeholders}) ORDER BY id", order_ids
        ).fetchall()
        for it in items:
            if it["status"] == "voided" or it["comped"]:
                continue
            key = it["name"]
            ti = top_items.setdefault(key, {
                "name": it["name"], "category": it["category_name"], "qty": 0, "sales_centavos": 0, "orders": set(),
            })
            ti["qty"] += it["qty"]
            ti["sales_centavos"] += it["line_total_centavos"]
            ti["orders"].add(it["order_id"])
            cat = cats.setdefault(it["category_name"] or "Uncategorised", {"category": it["category_name"] or "Uncategorised", "qty": 0, "sales_centavos": 0})
            cat["qty"] += it["qty"]
            cat["sales_centavos"] += it["line_total_centavos"]
            for mod in parse_mods(it["modifiers_json"]):
                mkey = f"{mod.get('group', '')}: {mod.get('name', '')}"
                tm = top_mods.setdefault(mkey, {
                    "group": mod.get("group", ""), "name": mod.get("name", ""), "qty": 0,
                    "price_delta_centavos": mod.get("price_delta_centavos", 0),
                    "revenue_centavos": 0,
                })
                tm["qty"] += it["qty"]
                tm["revenue_centavos"] += mod.get("price_delta_centavos", 0) * it["qty"]

    top_items_list = sorted(
        ({**v, "orders": len(v["orders"])} for v in top_items.values()),
        key=lambda x: (-x["qty"], -x["sales_centavos"], x["name"]),
    )
    top_mods_list = sorted(top_mods.values(), key=lambda x: (-x["qty"], -x["revenue_centavos"], x["name"]))
    categories_list = sorted(cats.values(), key=lambda x: (-x["sales_centavos"], x["category"]))

    # voids & comps on bills of that business date
    vrow = _one(
        conn,
        "SELECT COALESCE(SUM(CASE WHEN i.void_kind='void' AND i.status='voided' THEN 1 ELSE 0 END),0) AS void_count, "
        "COALESCE(SUM(CASE WHEN i.void_kind='void' AND i.status='voided' THEN i.unit_price_centavos * i.qty ELSE 0 END),0) AS void_value, "
        "COALESCE(SUM(CASE WHEN i.comped=1 THEN 1 ELSE 0 END),0) AS comp_count, "
        "COALESCE(SUM(CASE WHEN i.comped=1 THEN i.unit_price_centavos * i.qty ELSE 0 END),0) AS comp_value "
        "FROM order_items i JOIN orders o ON o.id=i.order_id WHERE o.business_date=?",
        (date,),
    )
    totals.update({
        "void_items_count": vrow["void_count"], "void_items_value_centavos": vrow["void_value"],
        "comp_items_count": vrow["comp_count"], "comp_items_value_centavos": vrow["comp_value"],
    })
    vorders = _one(
        conn,
        "SELECT COUNT(*) AS n, COALESCE(SUM(subtotal_centavos - discount_centavos + service_centavos),0) AS v "
        "FROM orders WHERE business_date=? AND status='voided'",
        (date,),
    )
    totals["voided_orders_count"] = vorders["n"]
    totals["voided_orders_value_centavos"] = vorders["v"]
    totals["completed_after_voids_centavos"] = totals["net_sales_centavos"]

    # audit trail
    void_log_rows = conn.execute(
        "SELECT * FROM audit_log WHERE substr(at,1,10)=? AND action IN ('item_voided','item_comped','order_voided') "
        "ORDER BY id DESC LIMIT 200", (date,)
    ).fetchall()
    void_log = [{
        "at": r["at"], "actor": r["actor"], "role": r["role"], "device": r["device"],
        "action": r["action"], "detail": _safe_json(r["detail_json"]),
    } for r in void_log_rows]
    discount_rows = conn.execute(
        "SELECT * FROM audit_log WHERE substr(at,1,10)=? AND action='discount_changed' ORDER BY id DESC LIMIT 200",
        (date,),
    ).fetchall()
    discount_log = [{
        "at": r["at"], "actor": r["actor"], "detail": _safe_json(r["detail_json"]),
    } for r in discount_rows]

    open_row = _one(
        conn,
        "SELECT COUNT(*) AS n, COALESCE(SUM(total_centavos),0) AS t FROM orders WHERE business_date=? AND status IN ('open','bill_requested')",
        (date,),
    )
    open_orders = {"count": open_row["n"], "total_centavos": open_row["t"]}

    shop = {k: Database.get_setting(conn, k, "") for k in ("shop_name", "shop_address", "shop_phone", "shop_tin")}

    return {
        "date": date,
        "generated_at": now_str(),
        "shop": shop,
        "summary": totals,
        "payments": payments,
        "sales_by_hour": list(hourly.values()),
        "top_items": top_items_list,
        "top_modifiers": top_mods_list,
        "categories": categories_list,
        "order_types": order_types,
        "void_log": void_log,
        "discount_log": discount_log,
        "open_orders": open_orders,
        "archived": False,
        "closed_at": None,
        "closed_by": None,
    }


def _safe_json(raw: str) -> dict:
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def x_report(db: Database, date: str | None = None, live: bool = False) -> dict:
    """Report for a date.

    Once a Z-reading has been archived for the date, the default result is that
    archived snapshot (``archived: true``); pass ``live=True`` to force a fresh
    X-reading that includes any sales recorded after closing.
    """
    date = _date_key(date or today_str())
    with db.read() as conn:
        if not live:
            row = conn.execute("SELECT * FROM z_readings WHERE business_date=?", (date,)).fetchone()
            if row:
                data = json.loads(row["data_json"])
                data["archived"] = True
                data["closed_at"] = row["closed_at"]
                data["closed_by"] = row["closed_by"]
                return data
        return _report_data(conn, date)


def close_day_z(db: Database, ctx, date: str | None = None) -> dict:
    """Compute and archive the Z-reading for a business date."""
    date = _date_key(date or today_str())
    if date > today_str():
        raise unprocessable("Cannot close a future date", "invalid_date")
    with db.tx() as conn:
        data = _report_data(conn, date)
        data["archived"] = True
        data["closed_at"] = now_str()
        data["closed_by"] = ctx.actor
        conn.execute(
            "INSERT INTO z_readings(business_date, data_json, closed_at, closed_by) VALUES (?,?,?,?) "
            "ON CONFLICT(business_date) DO UPDATE SET data_json=excluded.data_json, closed_at=excluded.closed_at, closed_by=excluded.closed_by",
            (date, json.dumps(data, ensure_ascii=False), data["closed_at"], data["closed_by"]),
        )
        audit(conn, ctx, "z_reading", "report", None, {
            "date": date, "orders": data["summary"]["orders_count"], "net_sales_centavos": data["summary"]["net_sales_centavos"],
        })
        return data


def get_z(db: Database, date: str | None = None) -> dict:
    date = _date_key(date or today_str())
    with db.read() as conn:
        row = conn.execute("SELECT * FROM z_readings WHERE business_date=?", (date,)).fetchone()
    if not row:
        raise not_found("Z-reading for this date")
    data = json.loads(row["data_json"])
    data["archived"] = True
    data["closed_at"] = row["closed_at"]
    data["closed_by"] = row["closed_by"]
    return data


def daily_summaries(db: Database, date_from: str | None, date_to: str | None) -> list[dict]:
    date_to = _date_key(date_to or today_str())
    date_from = _date_key(date_from or date_to)
    with db.read() as conn:
        rows = conn.execute(
            "SELECT o.business_date AS date, COUNT(*) AS orders, COALESCE(SUM(o.total_centavos),0) AS net_sales_centavos, "
            "COALESCE(SUM(o.discount_centavos),0) AS discounts_centavos, COALESCE(SUM(o.tax_centavos),0) AS tax_centavos, "
            "COALESCE(SUM(o.service_centavos),0) AS service_centavos "
            "FROM orders o WHERE o.status='closed' AND o.business_date BETWEEN ? AND ? GROUP BY o.business_date ORDER BY o.business_date DESC",
            (date_from, date_to),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            z = conn.execute("SELECT closed_at, closed_by FROM z_readings WHERE business_date=?", (d["date"],)).fetchone()
            d["z_closed"] = bool(z)
            d["z_closed_at"] = z["closed_at"] if z else None
            d["z_closed_by"] = z["closed_by"] if z else None
            out.append(d)
        return out


def list_sales(db: Database, date: str | None = None) -> list[dict]:
    date = _date_key(date or today_str())
    with db.read() as conn:
        rows = conn.execute(
            "SELECT o.*, t.name AS table_name FROM orders o LEFT JOIN tables t ON t.id=o.table_id "
            "WHERE o.business_date=? AND o.status IN ('closed','voided') ORDER BY o.closed_at DESC, o.id DESC",
            (date,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            pays = conn.execute("SELECT method, SUM(amount_centavos) AS amount FROM payments WHERE order_id=? GROUP BY method", (r["id"],)).fetchall()
            d["payments_summary"] = {p["method"]: p["amount"] for p in pays}
            out.append(d)
        return out


def _sales_csv(conn: sqlite3.Connection, date: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "receipt_no", "order_no", "type", "table", "opened_at", "closed_at", "cashier", "status",
        "subtotal", "discount", "service_charge", "tax", "total", "cash", "card", "gcash", "ewallet", "other", "change",
    ])
    rows = conn.execute(
        "SELECT o.*, t.name AS table_name FROM orders o LEFT JOIN tables t ON t.id=o.table_id "
        "WHERE o.business_date=? AND o.status IN ('closed','voided') ORDER BY o.id", (date,)
    ).fetchall()
    for o in rows:
        pays = defaultdict(int)
        for p in conn.execute("SELECT method, amount_centavos FROM payments WHERE order_id=?", (o["id"],)).fetchall():
            pays[p["method"]] += p["amount_centavos"]
        w.writerow([
            o["receipt_no"] or "", o["order_no"], o["type"], o["table_name"] or "", o["opened_at"], o["closed_at"] or "",
            o["closed_by"], o["status"],
            f"{o['subtotal_centavos'] / 100:.2f}", f"{o['discount_centavos'] / 100:.2f}",
            f"{o['service_centavos'] / 100:.2f}", f"{o['tax_centavos'] / 100:.2f}", f"{o['total_centavos'] / 100:.2f}",
            *(f"{pays[m] / 100:.2f}" for m in ("cash", "card", "gcash", "ewallet", "other")),
            f"{o['change_centavos'] / 100:.2f}",
        ])
    return buf.getvalue()


def _items_csv(conn: sqlite3.Connection, date: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "receipt_no", "order_no", "closed_at", "table", "category", "item", "qty", "unit_price",
        "modifiers", "note", "status", "station", "line_total",
    ])
    rows = conn.execute(
        "SELECT i.*, o.receipt_no, o.order_no, o.closed_at, o.status AS order_status, t.name AS table_name "
        "FROM order_items i JOIN orders o ON o.id=i.order_id LEFT JOIN tables t ON t.id=o.table_id "
        "WHERE o.business_date=? AND o.status='closed' ORDER BY o.id", (date,)
    ).fetchall()
    for i in rows:
        mods = "; ".join(m.get("name", "") for m in parse_mods(i["modifiers_json"]))
        status = "comped" if i["comped"] else ("voided" if i["status"] == "voided" else "charged")
        w.writerow([
            i["receipt_no"], i["order_no"], i["closed_at"], i["table_name"] or "", i["category_name"], i["name"],
            i["qty"], f"{i['unit_price_centavos'] / 100:.2f}", mods, i["note"], status, i["station"],
            f"{i['line_total_centavos'] / 100:.2f}",
        ])
    return buf.getvalue()


def export_report(db: Database, date: str | None, fmt: str, kind: str) -> tuple[str, str, str]:
    """Return (filename, content_type, body)."""
    date = _date_key(date or today_str())
    fmt = (fmt or "json").lower()
    kind = (kind or "z").lower()
    if fmt not in ("json", "csv"):
        raise unprocessable("format must be json or csv", "invalid_format")
    if kind not in ("z", "sales", "items"):
        raise unprocessable("type must be z, sales or items", "invalid_type")
    with db.read() as conn:
        if fmt == "json":
            body = json.dumps(_report_data(conn, date), ensure_ascii=False, indent=2)
            return f"cafepos_{kind}_{date}.json", "application/json", body
        if kind == "z":
            data = _report_data(conn, date)
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["section", "item", "value"])
            for k, v in data["summary"].items():
                w.writerow(["summary", k, f"{v / 100:.2f}" if k.endswith("_centavos") else v])
            for p in data["payments"]:
                w.writerow(["payment", p["label"], f"{p['amount_centavos'] / 100:.2f}"])
            for t in data["top_items"]:
                w.writerow(["top_item", t["name"], f"{t['qty']} pcs / {t['sales_centavos'] / 100:.2f}"])
            for m in data["top_modifiers"]:
                w.writerow(["top_modifier", f"{m['group']}: {m['name']}", f"{m['qty']} pcs / {m['revenue_centavos'] / 100:.2f}"])
            body = buf.getvalue()
            return f"cafepos_zreport_{date}.csv", "text/csv", body
        if kind == "sales":
            return f"cafepos_sales_{date}.csv", "text/csv", _sales_csv(conn, date)
        return f"cafepos_items_{date}.csv", "text/csv", _items_csv(conn, date)
