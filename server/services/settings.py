"""Shop settings and printer configuration."""
from __future__ import annotations

from ..db import Database, audit
from ..errors import unprocessable
from .printing import DEFAULT_PRINTER, VALID_MODES, PRINTER_KEYS, printer_config

PUBLIC_KEYS = (
    "shop_name", "shop_address", "shop_phone", "shop_tin", "receipt_header", "receipt_footer",
    "bill_footer", "currency", "tax_mode", "tax_rate", "service_charge_rate",
)
TEXT_KEYS = ("shop_name", "shop_address", "shop_phone", "shop_tin", "receipt_header", "receipt_footer", "bill_footer", "currency")
PRINTER_LABELS = {"receipt": "Receipt / Bill printer", "bar": "Bar ticket printer", "kitchen": "Kitchen ticket printer"}


def settings_public(conn) -> dict:
    data = {k: Database.get_setting(conn, k, "") for k in TEXT_KEYS}
    for k in ("tax_rate", "service_charge_rate"):
        try:
            data[k] = float(Database.get_setting(conn, k, "0") or 0)
        except ValueError:
            data[k] = 0.0
    data["tax_mode"] = Database.get_setting(conn, "tax_mode", "inclusive")
    data["printers"] = {station: printer_config(conn, station) for station in PRINTER_KEYS}
    return data


def get_settings(db: Database) -> dict:
    with db.read() as conn:
        return settings_public(conn)


def _validate_printer(station: str, cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        raise unprocessable(f"Printer '{station}' configuration must be an object", "invalid_printer")
    out = dict(DEFAULT_PRINTER)
    out.update(cfg)
    if out["mode"] not in VALID_MODES:
        raise unprocessable(f"Printer '{station}' mode must be one of {', '.join(VALID_MODES)}", "invalid_printer")
    try:
        out["width"] = int(out.get("width") or 42)
    except (TypeError, ValueError):
        raise unprocessable(f"Printer '{station}' width must be a number", "invalid_printer")
    if not (24 <= out["width"] <= 64):
        raise unprocessable(f"Printer '{station}' width must be between 24 and 64 characters", "invalid_printer")
    try:
        out["port"] = int(out.get("port") or 9100)
    except (TypeError, ValueError):
        raise unprocessable(f"Printer '{station}' port must be a number", "invalid_printer")
    if not (1 <= out["port"] <= 65535):
        raise unprocessable("Printer port out of range", "invalid_printer")
    out["host"] = str(out.get("host") or "").strip()[:120]
    out["printer_name"] = str(out.get("printer_name") or "").strip()[:120]
    if out["mode"] == "network" and not out["host"]:
        raise unprocessable(f"Printer '{station}' needs a host/IP address for network mode", "invalid_printer")
    if out["mode"] == "windows" and not out["printer_name"]:
        raise unprocessable(f"Printer '{station}' needs a Windows printer name for windows mode", "invalid_printer")
    return out


def update_settings(db: Database, ctx, data: dict) -> dict:
    if not isinstance(data, dict):
        raise unprocessable("Settings payload must be an object", "invalid_settings")
    with db.tx() as conn:
        for key in TEXT_KEYS:
            if key in data and data[key] is not None:
                Database.set_setting(conn, key, str(data[key]).strip()[:240])
        if "tax_mode" in data and data["tax_mode"] is not None:
            if data["tax_mode"] not in ("inclusive", "exclusive", "none"):
                raise unprocessable("tax_mode must be inclusive, exclusive or none", "invalid_tax_mode")
            Database.set_setting(conn, "tax_mode", data["tax_mode"])
        for key in ("tax_rate", "service_charge_rate"):
            if key in data and data[key] is not None:
                try:
                    val = float(data[key])
                except (TypeError, ValueError):
                    raise unprocessable(f"{key} must be a number", "invalid_rate")
                if not (0 <= val <= 100):
                    raise unprocessable(f"{key} must be between 0 and 100", "invalid_rate")
                Database.set_setting(conn, key, f"{val:g}")
        printers = data.get("printers")
        if printers is not None:
            if not isinstance(printers, dict):
                raise unprocessable("printers must be an object", "invalid_printer")
            for station, cfg in printers.items():
                if station not in PRINTER_KEYS:
                    raise unprocessable(f"Unknown printer '{station}'", "invalid_printer")
                clean = _validate_printer(station, cfg)
                Database.set_setting(conn, PRINTER_KEYS[station], clean)
        audit(conn, ctx, "settings_updated", "settings", None, {"keys": sorted(data.keys())})
        return settings_public(conn)
