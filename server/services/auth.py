"""Staff PIN sessions, device pairing and access checks."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from ..config import (
    APP_NAME,
    PAIRING_CODE_MINUTES,
    SESSION_HOURS,
    STAFF_ROLES,
    VERSION,
)
from ..db import Database, audit
from ..errors import bad_request, conflict, forbidden, not_found, unauthorized, unprocessable
from ..security import hash_pin, is_valid_pin, new_pairing_code, new_token, verify_pin
from ..util import future_str, now, now_str, parse_time

# Which staff roles may do what
ROLE_PERMS: dict[str, set[str]] = {
    "admin": {"order", "checkout", "void_approve", "kds", "menu", "tables", "staff", "devices", "settings", "reports", "printers", "discount"},
    "manager": {"order", "checkout", "void_approve", "kds", "menu", "tables", "staff", "devices", "settings", "reports", "printers", "discount"},
    "cashier": {"order", "checkout", "kds", "discount"},
    "barista": {"kds"},
    "server": {"order", "kds"},
}


@dataclass
class Ctx:
    device: dict | None = None
    staff: dict | None = None
    ip: str = ""

    @property
    def actor(self) -> str:
        if self.staff:
            return self.staff["name"]
        if self.device:
            return self.device["name"]
        return "system"

    @property
    def role(self) -> str:
        return self.staff["role"] if self.staff else "device"

    def is_device_kind(self, kind: str) -> bool:
        return bool(self.device and self.device.get("kind") == kind)

    def can(self, perm: str) -> bool:
        if self.device and self.device.get("kind") == "main_pos" and self.staff is None:
            # The main POS must always have a signed-in staff member for
            # accountability; device token alone only unlocks read/print.
            return perm in ("printers",)
        if not self.staff:
            return False
        return perm in ROLE_PERMS.get(self.staff["role"], set())

    def require(self, perm: str) -> None:
        if not self.can(perm):
            raise forbidden(f"Your role ({self.role}) is not allowed to do this ({perm})", "forbidden")


def public_staff(staff: sqlite3.Row | dict) -> dict:
    return {
        "id": staff["id"],
        "name": staff["name"],
        "role": staff["role"],
        "is_active": bool(staff["is_active"]),
    }


def _staff_row_to_public(row: sqlite3.Row) -> dict:
    return public_staff(row)


# ---------------------------------------------------------------------------
# Staff sessions
# ---------------------------------------------------------------------------
def login(db: Database, pin: str, device_id: int | None = None, ip: str = "") -> dict:
    pin = (pin or "").strip()
    if not pin:
        raise unauthorized("Enter your PIN", "invalid_pin")
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM staff WHERE is_active=1 ORDER BY id").fetchall()
    match = next((r for r in rows if verify_pin(pin, r["pin_hash"])), None)
    if not match:
        raise unauthorized("Incorrect PIN", "invalid_pin")
    token = new_token()
    created = now_str()
    expires = future_str(hours=SESSION_HOURS)
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO staff_sessions(token, staff_id, device_id, created_at, expires_at, last_seen_at) "
            "VALUES (?,?,?,?,?,?)",
            (token, match["id"], device_id, created, expires, created),
        )
        conn.execute("DELETE FROM staff_sessions WHERE expires_at < ?", (created,))
    return {
        "staff_token": token,
        "expires_at": expires,
        "staff": _staff_row_to_public(match),
        "pins": public_pin_directory(rows),
    }


def public_pin_directory(rows: list[sqlite3.Row] | None = None) -> list[dict]:
    """Names shown on the PIN screen (never PINs or hashes)."""
    if rows is None:
        return []
    return [public_staff(r) for r in rows if r["is_active"]]


def logout(db: Database, staff_token: str | None) -> None:
    if not staff_token:
        return
    with db.tx() as conn:
        conn.execute("DELETE FROM staff_sessions WHERE token=?", (staff_token,))


def resolve_ctx(
    db: Database,
    device_token: str | None,
    staff_token: str | None,
    ip: str = "",
) -> Ctx:
    ctx = Ctx(ip=ip)
    stamp = now_str()
    if device_token or staff_token:
        with db.tx() as conn:
            if device_token:
                row = conn.execute(
                    "SELECT * FROM devices WHERE token=? AND revoked=0", (device_token,)
                ).fetchone()
                if row:
                    ctx.device = dict(row)
                    if not row["is_paired"]:
                        ctx.device = None
                    else:
                        conn.execute(
                            "UPDATE devices SET last_seen_at=?, last_ip=? WHERE id=?",
                            (stamp, ip, row["id"]),
                        )
            if staff_token:
                srow = conn.execute(
                    "SELECT s.token, s.expires_at, st.* FROM staff_sessions s "
                    "JOIN staff st ON st.id = s.staff_id WHERE s.token=?",
                    (staff_token,),
                ).fetchone()
                if srow and srow["is_active"] and srow["expires_at"] >= stamp:
                    ctx.staff = {
                        "id": srow["id"],
                        "name": srow["name"],
                        "role": srow["role"],
                        "is_active": srow["is_active"],
                    }
                    conn.execute(
                        "UPDATE staff_sessions SET last_seen_at=? WHERE token=?", (stamp, staff_token)
                    )
    return ctx


# ---------------------------------------------------------------------------
# Devices & pairing
# ---------------------------------------------------------------------------
def _device_public(row: sqlite3.Row | dict, include_secret: bool = False) -> dict:
    data = {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "is_paired": bool(row["is_paired"]),
        "revoked": bool(row["revoked"]),
        "model": row["model"],
        "app_version": row["app_version"],
        "last_ip": row["last_ip"],
        "last_seen_at": row["last_seen_at"],
        "created_at": row["created_at"],
        "online": False,
    }
    if not row["is_paired"] and row["pairing_code"]:
        data["pairing_code"] = row["pairing_code"]
        data["pairing_expires_at"] = row["pairing_expires_at"]
    if include_secret:
        data["token"] = row["token"]
    return data


def ensure_main_device(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM devices WHERE kind='main_pos' ORDER BY id LIMIT 1").fetchone()
    if row:
        return row
    conn.execute(
        "INSERT INTO devices(name, kind, token, is_paired, model, created_at) VALUES (?,?,?,?,?,?)",
        ("MAIN-POS", "main_pos", new_token(), 1, "Windows PC", now_str()),
    )
    return conn.execute("SELECT * FROM devices WHERE kind='main_pos' ORDER BY id LIMIT 1").fetchone()


def local_device_token(db: Database, ip: str) -> dict:
    """Return the main-POS device token. Only callable from localhost."""
    with db.tx() as conn:
        row = ensure_main_device(conn)
        conn.execute(
            "UPDATE devices SET last_seen_at=?, last_ip=? WHERE id=?", (now_str(), ip, row["id"])
        )
        return _device_public(row, include_secret=True)


def list_devices(db: Database) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM devices ORDER BY kind='main_pos' DESC, id").fetchall()
    return [_device_public(r) for r in rows]


def _pick_tablet_name(conn: sqlite3.Connection, requested: str | None) -> str:
    if requested and requested.strip():
        name = requested.strip()[:40]
        existing = conn.execute("SELECT * FROM devices WHERE name=?", (name,)).fetchone()
        if existing and (existing["is_paired"] or existing["revoked"]):
            raise conflict(f"A device named '{name}' already exists", "device_name_taken")
        return name
    n = 1
    while True:
        name = f"Tablet-{n}"
        existing = conn.execute("SELECT * FROM devices WHERE name=?", (name,)).fetchone()
        if not existing:
            return name
        n += 1


def create_pairing_code(db: Database, ctx: Ctx, name: str | None = None, kind: str = "tablet") -> dict:
    if kind not in ("tablet", "kds"):
        raise unprocessable("kind must be 'tablet' or 'kds'", "invalid_kind")
    with db.tx() as conn:
        # one active pairing code per pending device; clear stale pending rows
        conn.execute(
            "DELETE FROM devices WHERE is_paired=0 AND (pairing_expires_at IS NULL OR pairing_expires_at < ?)",
            (now_str(),),
        )
        target = None
        if name and name.strip():
            existing = conn.execute("SELECT * FROM devices WHERE name=?", (name.strip(),)).fetchone()
            if existing and existing["is_paired"] and not existing["revoked"]:
                raise conflict(f"'{name.strip()}' is already paired. Revoke it first to re-pair.", "device_name_taken")
            if existing and existing["is_paired"] and existing["revoked"]:
                target = existing
            elif existing:
                target = existing
        if target is not None:
            code = new_pairing_code()
            expires = future_str(minutes=PAIRING_CODE_MINUTES)
            conn.execute(
                "UPDATE devices SET pairing_code=?, pairing_expires_at=?, revoked=0, kind=?, is_paired=0 WHERE id=?",
                (code, expires, kind, target["id"]),
            )
            device_id = target["id"]
        else:
            new_name = _pick_tablet_name(conn, name)
            code = new_pairing_code()
            expires = future_str(minutes=PAIRING_CODE_MINUTES)
            cur = conn.execute(
                "INSERT INTO devices(name, kind, token, is_paired, pairing_code, pairing_expires_at, created_at) "
                "VALUES (?,?,?,0,?,?,?)",
                (new_name, kind, new_token(), code, expires, now_str()),
            )
            device_id = cur.lastrowid
        row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        audit(conn, ctx, "pairing_code_created", "device", device_id, {"name": row["name"]})
        return _device_public(row)


def pair_device(
    db: Database,
    code: str,
    name: str | None = None,
    model: str = "",
    app_version: str = "",
    ip: str = "",
) -> dict:
    code = (code or "").strip()
    with db.tx() as conn:
        row = conn.execute(
            "SELECT * FROM devices WHERE pairing_code=? AND is_paired=0 AND revoked=0", (code,)
        ).fetchone()
        if not row or (row["pairing_expires_at"] or "") < now_str():
            raise unauthorized("Pairing code is invalid or has expired. Generate a new code on the main POS.", "invalid_pairing_code")
        final_name = row["name"]
        if name and name.strip() and name.strip() != row["name"]:
            wanted = name.strip()[:40]
            clash = conn.execute("SELECT * FROM devices WHERE name=? AND id<>?", (wanted, row["id"])).fetchone()
            if clash:
                raise conflict(f"A device named '{wanted}' already exists", "device_name_taken")
            final_name = wanted
        token = new_token()
        conn.execute(
            "UPDATE devices SET name=?, token=?, is_paired=1, pairing_code=NULL, pairing_expires_at=NULL, "
            "model=?, app_version=?, last_ip=?, last_seen_at=? WHERE id=?",
            (final_name, token, (model or "")[:80], (app_version or "")[:20], ip, now_str(), row["id"]),
        )
        updated = conn.execute("SELECT * FROM devices WHERE id=?", (row["id"],)).fetchone()
        audit(conn, None, "device_paired", "device", row["id"], {"name": final_name, "model": model})
        return {
            "device": _device_public(updated),
            "device_token": token,
            "server": server_info(conn),
        }


def update_device(db: Database, ctx: Ctx, device_id: int, data: dict) -> dict:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not row:
            raise not_found("Device")
        if row["kind"] == "main_pos" and data.get("revoked"):
            raise unprocessable("The main POS device cannot be revoked", "cannot_revoke_main")
        if "name" in data and data["name"]:
            new_name = str(data["name"]).strip()[:40]
            clash = conn.execute("SELECT id FROM devices WHERE name=? AND id<>?", (new_name, device_id)).fetchone()
            if clash:
                raise conflict(f"A device named '{new_name}' already exists", "device_name_taken")
            conn.execute("UPDATE devices SET name=? WHERE id=?", (new_name, device_id))
        if "kind" in data and data["kind"] in ("tablet", "kds") and row["kind"] != "main_pos":
            conn.execute("UPDATE devices SET kind=? WHERE id=?", (data["kind"], device_id))
        if data.get("revoked") is True and not row["revoked"]:
            # revoke + force re-pair with a fresh token
            conn.execute(
                "UPDATE devices SET revoked=1, is_paired=0, token=?, pairing_code=NULL WHERE id=?",
                (new_token(), device_id),
            )
            conn.execute("DELETE FROM staff_sessions WHERE device_id=?", (device_id,))
        updated = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        audit(conn, ctx, "device_updated", "device", device_id, {"name": updated["name"], "revoked": bool(updated["revoked"])})
    return _device_public(updated)


def delete_device(db: Database, ctx: Ctx, device_id: int) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not row:
            raise not_found("Device")
        if row["kind"] == "main_pos":
            raise unprocessable("The main POS device cannot be deleted", "cannot_delete_main")
        conn.execute("DELETE FROM devices WHERE id=?", (device_id,))
        audit(conn, ctx, "device_deleted", "device", device_id, {"name": row["name"]})


def server_info(conn: sqlite3.Connection | None = None, extra: dict | None = None) -> dict:
    info = {
        "app": APP_NAME,
        "version": VERSION,
        "protocol": 1,
    }
    if conn is not None:
        info["shop_name"] = Database.get_setting(conn, "shop_name", "")
        info["state_rev"] = int(Database.get_setting(conn, "state_rev", "0") or "0")
        info["business_date"] = now().strftime("%Y-%m-%d")
    if extra:
        info.update(extra)
    return info


# ---------------------------------------------------------------------------
# Admin: staff management
# ---------------------------------------------------------------------------
def list_staff(db: Database) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM staff ORDER BY id").fetchall()
    return [public_staff(r) for r in rows]


def _check_role(role: str) -> None:
    if role not in STAFF_ROLES:
        raise unprocessable(f"Role must be one of {', '.join(STAFF_ROLES)}", "invalid_role")


def _check_pin_free(conn: sqlite3.Connection, pin: str, exclude_id: int | None = None) -> None:
    for row in conn.execute("SELECT id, pin_hash FROM staff WHERE is_active=1").fetchall():
        if row["id"] != exclude_id and verify_pin(pin, row["pin_hash"]):
            raise conflict("That PIN is already used by another staff member", "pin_in_use")


def create_staff(db: Database, ctx: Ctx, name: str, role: str, pin: str) -> dict:
    name = (name or "").strip()
    if len(name) < 2:
        raise unprocessable("Name is required", "invalid_name")
    _check_role(role)
    if not is_valid_pin(str(pin)):
        raise unprocessable("PIN must be 4 to 6 digits", "invalid_pin_format")
    pin = str(pin)
    with db.tx() as conn:
        _check_pin_free(conn, pin)
        stamp = now_str()
        cur = conn.execute(
            "INSERT INTO staff(name, role, pin_hash, is_active, created_at, updated_at) VALUES (?,?,?,1,?,?)",
            (name, role, hash_pin(pin), stamp, stamp),
        )
        row = conn.execute("SELECT * FROM staff WHERE id=?", (cur.lastrowid,)).fetchone()
        audit(conn, ctx, "staff_created", "staff", row["id"], {"name": name, "role": role})
        return public_staff(row)


def update_staff(db: Database, ctx: Ctx, staff_id: int, data: dict) -> dict:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        if not row:
            raise not_found("Staff member")
        name = row["name"]
        role = row["role"]
        is_active = row["is_active"]
        if "name" in data and data["name"] is not None:
            name = str(data["name"]).strip()
            if len(name) < 2:
                raise unprocessable("Name is required", "invalid_name")
        if "role" in data and data["role"] is not None:
            _check_role(data["role"])
            role = data["role"]
        if "is_active" in data and data["is_active"] is not None:
            is_active = 1 if data["is_active"] else 0
        # keep at least one active admin
        if row["role"] == "admin" and row["is_active"] and (role != "admin" or not is_active):
            others = conn.execute(
                "SELECT COUNT(*) AS n FROM staff WHERE role='admin' AND is_active=1 AND id<>?", (staff_id,)
            ).fetchone()["n"]
            if others == 0:
                raise unprocessable("At least one active admin is required", "last_admin")
        if data.get("pin"):
            new_pin = str(data["pin"])
            if not is_valid_pin(new_pin):
                raise unprocessable("PIN must be 4 to 6 digits", "invalid_pin_format")
            _check_pin_free(conn, new_pin, exclude_id=staff_id)
            conn.execute("UPDATE staff SET pin_hash=? WHERE id=?", (hash_pin(new_pin), staff_id))
            if staff_id == (ctx.staff or {}).get("id") and new_pin != data.get("pin"):
                pass
        conn.execute(
            "UPDATE staff SET name=?, role=?, is_active=?, updated_at=? WHERE id=?",
            (name, role, is_active, now_str(), staff_id),
        )
        if not is_active:
            conn.execute("DELETE FROM staff_sessions WHERE staff_id=?", (staff_id,))
        updated = conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        detail = {"name": name, "role": role, "is_active": bool(is_active)}
        if data.get("pin"):
            detail["pin_changed"] = True
        audit(conn, ctx, "staff_updated", "staff", staff_id, detail)
        return public_staff(updated)


def delete_staff(db: Database, ctx: Ctx, staff_id: int) -> None:
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
        if not row:
            raise not_found("Staff member")
        if row["role"] == "admin":
            others = conn.execute(
                "SELECT COUNT(*) AS n FROM staff WHERE role='admin' AND is_active=1 AND id<>?", (staff_id,)
            ).fetchone()["n"]
            if others == 0:
                raise unprocessable("At least one active admin is required", "last_admin")
        conn.execute("DELETE FROM staff WHERE id=?", (staff_id,))
        audit(conn, ctx, "staff_deleted", "staff", staff_id, {"name": row["name"]})


def verify_manager_pin(db: Database, ctx: Ctx, manager_pin: str | None) -> dict:
    """Approve a sensitive action.

    A signed-in manager/admin can approve directly. Anyone else (or a device
    with no staff session) must supply a manager/admin PIN.
    """
    if ctx.staff and ctx.staff["role"] in ("admin", "manager") and not manager_pin:
        return {"approver": ctx.staff["name"], "approver_id": ctx.staff["id"], "via": "session"}
    pin = (manager_pin or "").strip()
    if pin:
        with db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM staff WHERE is_active=1 AND role IN ('admin','manager') ORDER BY id"
            ).fetchall()
        for row in rows:
            if verify_pin(pin, row["pin_hash"]):
                return {"approver": row["name"], "approver_id": row["id"], "via": "pin"}
        raise forbidden("Manager PIN is incorrect", "invalid_manager_pin")
    raise forbidden("Manager approval is required. Enter a manager PIN.", "manager_pin_required")
