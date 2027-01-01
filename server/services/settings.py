"""Shop settings: branding, tax, printers, customer display, backups, VNC, Telegram, updates."""
from __future__ import annotations

import re

from ..db import Database, audit
from ..errors import unprocessable
from ..security import new_token
from . import backup as backup_svc
from . import display as display_svc
from . import notifications as notify_svc
from . import remote as remote_svc
from . import updater as updater_svc
from .printing import DEFAULT_PRINTER, VALID_MODES, PRINTER_KEYS, printer_config

PUBLIC_KEYS = (
    "shop_name", "shop_address", "shop_phone", "shop_tin", "receipt_header", "receipt_footer",
    "bill_footer", "currency", "tax_mode", "tax_rate", "service_charge_rate",
)
TEXT_KEYS = (
    "shop_name", "shop_address", "shop_phone", "shop_tin", "receipt_header", "receipt_footer",
    "bill_footer", "currency", "display_welcome_text", "display_thankyou_text",
    "vnc_host", "update_repo", "update_api_base", "telegram_chat_id", "telegram_api_base",
)
BOOL_KEYS = (
    "customer_display_enabled", "backup_enabled", "vnc_enabled", "telegram_enabled",
    "telegram_on_order", "telegram_on_sale", "telegram_on_void", "update_check_enabled",
)
INT_RANGES = {
    "display_thanks_seconds": (3, 120),
    "backup_interval_minutes": (1, 1440),
    "backup_keep": (1, 100),
    "vnc_port": (1, 65535),
}
URL_KEYS = ("update_api_base", "telegram_api_base")
MASK = "••••••••"
PRINTER_LABELS = {"receipt": "Receipt / Bill printer", "bar": "Bar ticket printer", "kitchen": "Kitchen ticket printer"}
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")


def _bool(conn, key: str, default: str = "0") -> bool:
    return Database.get_setting(conn, key, default) == "1"


def settings_public(conn) -> dict:
    data = {k: Database.get_setting(conn, k, "") for k in TEXT_KEYS if k in (
        "shop_name", "shop_address", "shop_phone", "shop_tin", "receipt_header", "receipt_footer",
        "bill_footer", "currency",
    )}
    for k in ("tax_rate", "service_charge_rate"):
        try:
            data[k] = float(Database.get_setting(conn, k, "0") or 0)
        except ValueError:
            data[k] = 0.0
    data["tax_mode"] = Database.get_setting(conn, "tax_mode", "inclusive")
    data["printers"] = {station: printer_config(conn, station) for station in PRINTER_KEYS}
    data["customer_display_enabled"] = display_svc.display_enabled(conn)
    return data


def admin_view(conn) -> dict:
    """Full admin settings (secrets masked) for the Admin screens."""
    data = settings_public(conn)
    token = Database.get_setting(conn, "telegram_bot_token", "")
    data["display"] = {
        "enabled": display_svc.display_enabled(conn),
        "key": Database.get_setting(conn, "customer_display_key", ""),
        "welcome_text": Database.get_setting(conn, "display_welcome_text", ""),
        "thankyou_text": Database.get_setting(conn, "display_thankyou_text", ""),
        "thanks_seconds": _int(conn, "display_thanks_seconds", 15),
        "url_path": display_svc.display_url_path(conn),
    }
    data["backup"] = {
        "enabled": _bool(conn, "backup_enabled", "1"),
        "interval_minutes": _int(conn, "backup_interval_minutes", 60),
        "keep": _int(conn, "backup_keep", 14),
        "last_backup_at": Database.get_setting(conn, "last_backup_at", ""),
        "last_backup_file": Database.get_setting(conn, "last_backup_file", ""),
    }
    vnc = remote_svc.vnc_config(conn)
    data["vnc"] = vnc
    data["telegram"] = {
        "enabled": _bool(conn, "telegram_enabled"),
        "chat_id": Database.get_setting(conn, "telegram_chat_id", ""),
        "on_order": _bool(conn, "telegram_on_order", "1"),
        "on_sale": _bool(conn, "telegram_on_sale", "1"),
        "on_void": _bool(conn, "telegram_on_void", "1"),
        "api_base": Database.get_setting(conn, "telegram_api_base", "https://api.telegram.org"),
        "has_token": bool(token),
        "token_hint": notify_svc.mask_token(token),
    }
    data["update"] = {
        "enabled": _bool(conn, "update_check_enabled", "1"),
        "repo": Database.get_setting(conn, "update_repo", "FloroCompeJR/cafe-pos"),
        "api_base": Database.get_setting(conn, "update_api_base", "https://api.github.com"),
        "last_check": Database.get_setting(conn, "update_last_check", ""),
        "cache": Database.get_json_setting(conn, "update_cache_json", None),
    }
    return data


def get_settings(db: Database) -> dict:
    with db.read() as conn:
        return admin_view(conn)


def _int(conn, key: str, default: int) -> int:
    try:
        return int(Database.get_setting(conn, key, str(default)) or default)
    except ValueError:
        return default


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes", "on")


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
    changed: list[str] = []
    with db.tx() as conn:
        # ---- plain text keys
        for key in TEXT_KEYS:
            if key in data and data[key] is not None:
                value = str(data[key]).strip()[:300 if key.startswith("display_") else 240]
                if key in URL_KEYS:
                    if not re.match(r"^https?://[^\s/]+", value):
                        raise unprocessable(f"{key} must start with http:// or https://", "invalid_url")
                    value = value.rstrip("/")
                if key == "update_repo" and value and not REPO_RE.match(value):
                    raise unprocessable("update_repo must look like owner/repository", "invalid_repo")
                if key == "vnc_host" and not value:
                    raise unprocessable("VNC host cannot be empty", "invalid_vnc_host")
                Database.set_setting(conn, key, value)
                changed.append(key)
        if "tax_mode" in data and data["tax_mode"] is not None:
            if data["tax_mode"] not in ("inclusive", "exclusive", "none"):
                raise unprocessable("tax_mode must be inclusive, exclusive or none", "invalid_tax_mode")
            Database.set_setting(conn, "tax_mode", data["tax_mode"])
            changed.append("tax_mode")
        for key in ("tax_rate", "service_charge_rate"):
            if key in data and data[key] is not None:
                try:
                    val = float(data[key])
                except (TypeError, ValueError):
                    raise unprocessable(f"{key} must be a number", "invalid_rate")
                if not (0 <= val <= 100):
                    raise unprocessable(f"{key} must be between 0 and 100", "invalid_rate")
                Database.set_setting(conn, key, f"{val:g}")
                changed.append(key)
        # ---- booleans
        for key in BOOL_KEYS:
            if key in data and data[key] is not None:
                Database.set_setting(conn, key, "1" if _as_bool(data[key]) else "0")
                changed.append(key)
        # ---- integers with ranges
        for key, (lo, hi) in INT_RANGES.items():
            if key in data and data[key] is not None:
                try:
                    val = int(data[key])
                except (TypeError, ValueError):
                    raise unprocessable(f"{key} must be a whole number", "invalid_number")
                if not (lo <= val <= hi):
                    raise unprocessable(f"{key} must be between {lo} and {hi}", "invalid_number")
                Database.set_setting(conn, key, str(val))
                changed.append(key)
        # ---- telegram token (secret: blank or mask keeps the saved value)
        if data.get("telegram_clear_token"):
            Database.set_setting(conn, "telegram_bot_token", "")
            changed.append("telegram_bot_token")
        elif "telegram_bot_token" in data and data["telegram_bot_token"] is not None:
            raw = str(data["telegram_bot_token"]).strip()
            if raw and raw != MASK and not set(raw) <= {"•", "*"}:
                if not re.match(r"^\d{6,}:[A-Za-z0-9_-]{20,}$", raw):
                    raise unprocessable("That doesn't look like a Telegram bot token (expected 123456:ABC…)", "invalid_telegram_token")
                Database.set_setting(conn, "telegram_bot_token", raw)
                changed.append("telegram_bot_token")
        # ---- customer display key is created on first enable
        if _bool(conn, "customer_display_enabled") and not Database.get_setting(conn, "customer_display_key", ""):
            Database.set_setting(conn, "customer_display_key", new_token())
            changed.append("customer_display_key")
        # ---- VNC sanity checks after merge with stored values
        vnc = remote_svc.vnc_config(conn)
        if vnc["enabled"]:
            if not vnc["host"]:
                raise unprocessable("VNC host is required when remote access is enabled", "invalid_vnc_host")
            if not (1 <= vnc["port"] <= 65535):
                raise unprocessable("VNC port must be between 1 and 65535", "invalid_vnc_port")
        # ---- printers
        printers = data.get("printers")
        if printers is not None:
            if not isinstance(printers, dict):
                raise unprocessable("printers must be an object", "invalid_printer")
            for station, cfg in printers.items():
                if station not in PRINTER_KEYS:
                    raise unprocessable(f"Unknown printer '{station}'", "invalid_printer")
                clean = _validate_printer(station, cfg)
                Database.set_setting(conn, PRINTER_KEYS[station], clean)
            changed.append("printers")
        audit(conn, ctx, "settings_updated", "settings", None, {"keys": sorted(set(changed))})
        return admin_view(conn)


def rotate_display_key(db: Database, ctx) -> dict:
    with db.tx() as conn:
        key = new_token()
        Database.set_setting(conn, "customer_display_key", key)
        audit(conn, ctx, "display_key_rotated", "settings", None, {})
        return {"key": key, "url_path": f"/display?key={key}"}
