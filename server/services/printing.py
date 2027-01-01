"""Ticket / bill / receipt rendering and ESC/POS printer transports.

Printer modes (per printer, stored as JSON in settings):
  browser  — job stays "pending"; the main POS web UI fetches it, shows a
             58/80mm-formatted preview and opens the browser print dialog.
  network  — raw ESC/POS bytes are sent over TCP to a Wi-Fi/Ethernet thermal
             printer (most common: port 9100).
  windows  — raw ESC/POS bytes are sent to an installed Windows printer queue
             through winspool.drv (USB printers shared as a printer queue).
  off      — job is recorded as "skipped".
"""
from __future__ import annotations

import json
import socket
import sqlite3
import sys

from ..db import Database, audit
from ..errors import not_found, unprocessable
from ..util import money_text, now_str

DEFAULT_PRINTER = {"mode": "browser", "width": 42, "host": "", "port": 9100, "printer_name": ""}
PRINTER_KEYS = {"receipt": "printer_receipt", "bar": "printer_bar", "kitchen": "printer_kitchen"}
VALID_MODES = ("browser", "network", "windows", "off")
METHOD_LABELS = {"cash": "Cash", "card": "Card", "gcash": "GCash", "ewallet": "E-Wallet", "other": "Other"}


def printer_config(conn: sqlite3.Connection, station: str) -> dict:
    key = PRINTER_KEYS.get(station, "printer_receipt")
    cfg = dict(DEFAULT_PRINTER)
    stored = Database.get_json_setting(conn, key, None)
    if isinstance(stored, dict):
        cfg.update(stored)
    try:
        cfg["width"] = max(24, min(64, int(cfg.get("width") or 42)))
    except (TypeError, ValueError):
        cfg["width"] = 42
    if cfg.get("mode") not in VALID_MODES:
        cfg["mode"] = "browser"
    return cfg


def _plain(text: str) -> str:
    """ESC/POS code pages have no peso sign; use PHP."""
    return str(text).replace("₱", "PHP ")


def wrap_line(text: str, width: int) -> list[str]:
    text = _plain(text)
    if len(text) <= width:
        return [text]
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
        while len(current) > width:  # single very long word
            lines.append(current[:width])
            current = current[width:]
    if current:
        lines.append(current)
    return lines or [""]


def center(text: str, width: int) -> str:
    text = _plain(text)
    if len(text) >= width:
        return text[:width]
    pad = width - len(text)
    left = pad // 2
    return " " * left + text + " " * (pad - left)


def two_col(left: str, right: str, width: int) -> str:
    left, right = _plain(left), _plain(right)
    space = width - len(right)
    if space <= 0:
        return (left + " " + right)[-width:]
    if len(left) > space - 1:
        left = left[: max(0, space - 1)]
    return left + " " * (width - len(left) - len(right)) + right


def rule(width: int, char: str = "-") -> str:
    return char * width


def _item_modifier_lines(item: dict, show_price: bool = False) -> list[str]:
    lines = []
    for mod in item.get("modifiers") or []:
        delta = mod.get("price_delta_centavos", 0) if show_price else 0
        suffix = f" (+{money_text(delta)})" if delta else ""
        lines.append(f"+ {mod.get('name', '')}{suffix}")
    return lines


def render_ticket_text(ticket: dict, width: int = 42) -> str:
    """Kitchen / bar ticket (no prices). ``ticket`` is a plain dict."""
    station = ticket.get("station", "bar")
    lines: list[str] = []
    lines.append(center("*** BAR TICKET ***" if station == "bar" else "*** KITCHEN TICKET ***", width))
    lines.append(center(f"Ticket #{ticket.get('ticket_no', 0):03d}", width))
    lines.append(rule(width, "="))
    where = ticket.get("table_name") or ("TAKE-OUT" if ticket.get("order_type") == "takeaway" else "")
    lines.append(two_col(f"Order {ticket.get('order_no', '')}", where, width))
    if ticket.get("guests"):
        lines.append(two_col(f"Guests: {ticket.get('guests')}", f"Server: {ticket.get('server_name', '')}", width))
    lines.append(ticket.get("created_at", ""))
    lines.append(rule(width))
    for item in ticket.get("items", []):
        prefix = f"{item.get('qty', 1)}x "
        name_lines = wrap_line(f"{prefix}{item.get('name', '')}", width)
        lines.extend(name_lines)
        if item.get("comped"):
            lines.append("  ** COMP **")
        for ml in _item_modifier_lines(item):
            lines.append("  " + ml)
        if item.get("note"):
            lines.append("  >> " + _plain(item["note"]))
        if item.get("seat"):
            lines.append(f"  (Seat {item['seat']})")
    lines.append(rule(width, "="))
    lines.append(center("END OF TICKET", width))
    return "\n".join(lines) + "\n"


def _order_header(lines: list[str], settings: dict, width: int, doc_title: str) -> None:
    lines.append(center(settings.get("shop_name", "CafePOS"), width))
    for part in (settings.get("shop_address", ""),):
        if part:
            for ln in wrap_line(part, width):
                lines.append(center(ln, width))
    if settings.get("shop_phone"):
        lines.append(center(f"Tel: {settings['shop_phone']}", width))
    if settings.get("shop_tin"):
        lines.append(center(f"TIN: {settings['shop_tin']}", width))
    lines.append(rule(width, "="))
    lines.append(center(doc_title, width))
    lines.append(rule(width, "="))


def _order_totals_lines(order: dict, width: int) -> list[str]:
    lines = []
    lines.append(two_col("Subtotal", money_text(order.get("subtotal_centavos", 0)), width))
    if order.get("discount_centavos"):
        label = "Discount"
        if order.get("discount_type") == "percent":
            label += f" ({order.get('discount_value')}%)"
        lines.append(two_col(label, "-" + money_text(order["discount_centavos"]), width))
    if order.get("service_centavos"):
        lines.append(two_col("Service charge", money_text(order["service_centavos"]), width))
    if order.get("tax_centavos"):
        label = "VAT (incl.)" if order.get("tax_mode") == "inclusive" else "Tax"
        lines.append(two_col(label, money_text(order["tax_centavos"]), width))
    lines.append(rule(width))
    lines.append(two_col("TOTAL", money_text(order.get("total_centavos", 0)), width))
    return lines


def _order_items_lines(items: list[dict], width: int) -> list[str]:
    lines: list[str] = []
    for item in items:
        if item.get("status") == "voided":
            continue
        if item.get("comped"):
            right = "COMP"
        else:
            right = money_text(item.get("line_total_centavos", 0))
        lines.append(two_col(f"{item['qty']}x {item['name']}", right, width))
        if item.get("unit_price_centavos") and item["qty"] > 1 and not item.get("comped"):
            lines.append(two_col(f"   @ {money_text(item['unit_price_centavos'])}", "", width))
        for mod in item.get("modifiers") or []:
            delta = mod.get("price_delta_centavos", 0)
            suffix = f" {money_text(delta)}" if delta else ""
            lines.append(two_col(f"   + {mod.get('name', '')}", suffix, width))
        if item.get("note"):
            lines.append(f"   >> {_plain(item['note'])}")
    return lines


def render_bill_text(order: dict, items: list[dict], settings: dict, width: int = 42) -> str:
    """Customer bill (not a receipt, no payments)."""
    lines: list[str] = []
    _order_header(lines, settings, width, "CUSTOMER BILL")
    lines.append(two_col(f"Order: {order['order_no']}", order.get("table_name") or order.get("type", ""), width))
    if order.get("guests"):
        lines.append(two_col(f"Guests: {order['guests']}", f"Server: {order.get('server_name', '')}", width))
    lines.append(order.get("opened_at", ""))
    lines.append(rule(width))
    lines.extend(_order_items_lines(items, width))
    lines.append(rule(width))
    lines.extend(_order_totals_lines(order, width))
    lines.append(rule(width))
    footer = settings.get("bill_footer", "")
    if footer:
        for ln in wrap_line(footer, width):
            lines.append(center(ln, width))
    return "\n".join(lines) + "\n"


def render_receipt_text(
    order: dict, items: list[dict], payments: list[dict], settings: dict, receipt_no: str, width: int = 42
) -> str:
    lines: list[str] = []
    _order_header(lines, settings, width, "OFFICIAL RECEIPT")
    lines.append(two_col(f"Receipt: {receipt_no}", "", width))
    lines.append(two_col(f"Order: {order['order_no']}", order.get("table_name") or "TAKE-OUT", width))
    lines.append(two_col(f"Date: {order.get('closed_at', '')}", "", width))
    lines.append(two_col(f"Cashier: {order.get('closed_by', '')}", f"Guests: {order.get('guests', 1)}", width))
    if order.get("discount_reason"):
        lines.append(two_col("Discount note", order["discount_reason"][: width - 14], width))
    lines.append(rule(width))
    lines.extend(_order_items_lines(items, width))
    lines.append(rule(width))
    lines.extend(_order_totals_lines(order, width))
    if payments:
        lines.append(rule(width))
        for p in payments:
            label = METHOD_LABELS.get(p["method"], p["method"])
            if p.get("reference"):
                label += f" [{p['reference']}]"
            lines.append(two_col(label, money_text(p["amount_centavos"]), width))
            if p["method"] == "cash" and p.get("tendered_centavos", 0) > p["amount_centavos"]:
                lines.append(two_col("  Cash tendered", money_text(p["tendered_centavos"]), width))
                lines.append(two_col("  Change", money_text(p.get("change_centavos", 0)), width))
    if order.get("change_centavos"):
        lines.append(two_col("CHANGE", money_text(order["change_centavos"]), width))
    lines.append(rule(width, "="))
    if settings.get("tax_mode") == "exclusive" and order.get("tax_centavos"):
        lines.append(center(f"VATable sale includes VAT of {money_text(order['tax_centavos'])}", width))
    for ln in wrap_line(settings.get("receipt_footer", ""), width):
        lines.append(center(ln, width))
    lines.append(center("This serves as your official receipt.", width))
    return "\n".join(lines) + "\n"


def to_escpos(text: str, cut: bool = True, open_drawer: bool = False) -> bytes:
    """Encode plain receipt text into ESC/POS bytes."""
    body = _plain(text).encode("cp437", errors="replace")
    data = b"\x1b@" + body  # ESC @ = initialise
    if open_drawer:
        data += b"\x1b\x70\x00\x19\xfa"  # ESC p 0 25 250 = pulse pin 2
    if cut:
        data += b"\n\n\n" + b"\x1d\x56\x42\x00"  # GS V B 0 = feed + partial cut
    return data


# ---------------------------------------------------------------------------
# Transports
# ---------------------------------------------------------------------------
def _send_network(host: str, port: int, data: bytes, timeout: float = 4.0) -> None:
    with socket.create_connection((host, int(port)), timeout=timeout) as sock:
        sock.sendall(data)


def _send_windows(printer_name: str, data: bytes) -> None:
    """Send raw bytes to a Windows printer queue (USB / shared printer)."""
    if sys.platform != "win32":
        raise RuntimeError("Windows raw printing is only available on Windows")
    import ctypes
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

    class DOC_INFO_1(ctypes.Structure):
        _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR), ("pDatatype", wintypes.LPWSTR)]

    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    winspool.OpenPrinterW.restype = wintypes.BOOL
    winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(DOC_INFO_1)]
    winspool.StartDocPrinterW.restype = wintypes.DWORD
    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]

    handle = wintypes.HANDLE()
    if not winspool.OpenPrinterW(printer_name, ctypes.byref(handle), None):
        raise RuntimeError(f"Cannot open printer '{printer_name}' (error {ctypes.get_last_error()})")
    try:
        doc = DOC_INFO_1("CafePOS Receipt", None, "RAW")
        if not winspool.StartDocPrinterW(handle, 1, ctypes.byref(doc)):
            raise RuntimeError("StartDocPrinter failed")
        try:
            winspool.StartPagePrinter(handle)
            written = wintypes.DWORD(0)
            buf = ctypes.create_string_buffer(data, len(data))
            if not winspool.WritePrinter(handle, buf, len(data), ctypes.byref(written)):
                raise RuntimeError("WritePrinter failed")
            winspool.EndPagePrinter(handle)
        finally:
            winspool.EndDocPrinter(handle)
    finally:
        winspool.ClosePrinter(handle)


def send_to_printer(cfg: dict, text: str, open_drawer: bool = False) -> tuple[str, str]:
    """Try to print directly. Returns (status, error)."""
    mode = cfg.get("mode", "browser")
    if mode == "off":
        return "skipped", ""
    if mode == "browser":
        return "pending", ""
    data = to_escpos(text, cut=True, open_drawer=open_drawer)
    try:
        if mode == "network":
            host = (cfg.get("host") or "").strip()
            if not host:
                return "failed", "No printer IP address configured"
            _send_network(host, int(cfg.get("port") or 9100), data)
            return "printed", ""
        if mode == "windows":
            name = (cfg.get("printer_name") or "").strip()
            if not name:
                return "failed", "No Windows printer name configured"
            _send_windows(name, data)
            return "printed", ""
    except Exception as exc:  # noqa: BLE001 - surface any transport failure on the job
        return "failed", str(exc)[:300]
    return "pending", ""


# ---------------------------------------------------------------------------
# Print jobs
# ---------------------------------------------------------------------------
def create_print_job(
    conn: sqlite3.Connection,
    ctx,
    kind: str,
    station: str,
    text: str,
    order_id: int | None = None,
    ticket_id: int | None = None,
    receipt_no: str = "",
) -> dict:
    """Insert a print job and, for network/windows printers, send it now.

    When the printer is in ``browser`` mode the job stays ``pending`` and the
    main POS picks it up over WebSocket and prints it through the browser.
    Receipts on cash drawers also open the drawer (ESC p) when direct-printing.
    """
    cfg = printer_config(conn, "receipt" if kind in ("receipt", "bill") else station)
    created_by = ctx.actor if ctx is not None else "system"
    cur = conn.execute(
        "INSERT INTO print_jobs(kind, station, order_id, ticket_id, payload_text, status, created_at, created_by) "
        "VALUES (?,?,?,?,?,'pending',?,?)",
        (kind, station, order_id, ticket_id, text, now_str(), created_by),
    )
    job_id = cur.lastrowid
    status, error = send_to_printer(cfg, text, open_drawer=(kind == "receipt"))
    if status != "pending":
        printed_at = now_str() if status == "printed" else None
        conn.execute(
            "UPDATE print_jobs SET status=?, error=?, printed_at=? WHERE id=?",
            (status, error, printed_at, job_id),
        )
    return dict(conn.execute("SELECT * FROM print_jobs WHERE id=?", (job_id,)).fetchone())


def list_print_jobs(db: Database, status: str | None = None, limit: int = 100) -> list[dict]:
    limit = max(1, min(500, int(limit)))
    with db.read() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM print_jobs WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM print_jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def update_print_job(db: Database, job_id: int, status: str, error: str = "") -> dict:
    if status not in ("pending", "printed", "failed", "skipped"):
        raise unprocessable("Invalid print job status", "invalid_status")
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM print_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise not_found("Print job")
        printed_at = now_str() if status == "printed" else row["printed_at"]
        conn.execute(
            "UPDATE print_jobs SET status=?, error=?, printed_at=? WHERE id=?",
            (status, error[:300], printed_at, job_id),
        )
        job = dict(conn.execute("SELECT * FROM print_jobs WHERE id=?", (job_id,)).fetchone())
    return job


def test_print(db: Database, ctx, station: str) -> dict:
    if station not in PRINTER_KEYS:
        raise unprocessable("station must be receipt, bar or kitchen", "invalid_station")
    settings = _settings_snapshot(db)
    width = printer_config_from_db(db, station)["width"]
    title = {"receipt": "RECEIPT PRINTER TEST", "bar": "BAR TICKET PRINTER TEST", "kitchen": "KITCHEN TICKET PRINTER TEST"}[station]
    lines = [center(settings.get("shop_name", "CafePOS"), width), rule(width, "="), center(title, width), rule(width, "=")]
    lines.append(two_col("Printer station", station, width))
    lines.append(two_col("Mode", printer_config_from_db(db, station)["mode"], width))
    lines.append(now_str())
    lines.append(center("If you can read this, printing works!", width))
    text = "\n".join(lines) + "\n"
    with db.tx() as conn:
        job = create_print_job(conn, ctx, "receipt" if station == "receipt" else "ticket", station, text)
        audit(conn, ctx, "printer_test", "printer", None, {"station": station, "status": job["status"]})
    return job


def printer_config_from_db(db: Database, station: str) -> dict:
    with db.read() as conn:
        return printer_config(conn, station)


def _settings_snapshot(db: Database) -> dict:
    with db.read() as conn:
        keys = ("shop_name", "shop_address", "shop_phone", "shop_tin", "receipt_footer", "bill_footer", "tax_mode")
        return {k: Database.get_setting(conn, k, "") for k in keys}
