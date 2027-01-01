"""Remote screen access (VNC) over the LAN.

CafePOS doesn't embed a VNC server: install any VNC server on the POS PC
(TightVNC / UltraVNC / RealVNC on Windows, Screen Sharing on macOS) and point
CafePOS at it. The server exposes an authenticated WebSocket→TCP proxy at
``/vnc/ws`` that the bundled noVNC page (``/vnc``) connects to, so an
admin/manager can control the main POS from any browser on the shop Wi-Fi.

Access needs a short-lived session token issued only after an admin/manager
PIN (or their signed-in session).
"""
from __future__ import annotations

import socket
import threading
import time

from ..db import Database
from ..errors import forbidden, unprocessable
from ..security import new_token

SESSION_TTL_SECONDS = 600
_sessions: dict[str, float] = {}
_lock = threading.Lock()


def vnc_config(conn) -> dict:
    try:
        port = int(Database.get_setting(conn, "vnc_port", "5900") or 5900)
    except ValueError:
        port = 5900
    return {
        "enabled": Database.get_setting(conn, "vnc_enabled", "0") == "1",
        "host": (Database.get_setting(conn, "vnc_host", "127.0.0.1") or "127.0.0.1").strip(),
        "port": max(1, min(65535, port)),
    }


def issue_session(db: Database, actor: str, role: str, ttl: int = SESSION_TTL_SECONDS) -> dict:
    with db.read() as conn:
        cfg = vnc_config(conn)
    if not cfg["enabled"]:
        raise forbidden("Remote access (VNC) is turned off. Enable it in Admin → Display & remote.", "vnc_disabled")
    if role not in ("admin", "manager"):
        raise forbidden("Only an Admin or Manager can open a remote screen session", "forbidden")
    token = new_token()
    expires = time.time() + ttl
    with _lock:
        now_ts = time.time()
        for key in [k for k, v in _sessions.items() if v < now_ts]:
            _sessions.pop(key, None)
        _sessions[token] = expires
    with db.tx() as conn:
        from ..db import audit
        audit(conn, None, "remote_vnc_session", "remote", None, {"actor": actor, "role": role})
    return {"token": token, "ws_path": f"/vnc/ws?token={token}", "expires_in": ttl, "host": cfg["host"], "port": cfg["port"]}


def validate_session(token: str | None) -> bool:
    if not token:
        return False
    with _lock:
        exp = _sessions.get(token)
        if exp is None:
            return False
        if exp < time.time():
            _sessions.pop(token, None)
            return False
        return True


def revoke_all() -> None:
    with _lock:
        _sessions.clear()


def check_tcp(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, ""
    except OSError as exc:
        return False, str(exc)[:200]


def validate_vnc_settings(enabled: bool, host: str, port: int, check: bool = False) -> None:
    if port < 1 or port > 65535:
        raise unprocessable("VNC port must be between 1 and 65535", "invalid_vnc_port")
    if enabled and not host.strip():
        raise unprocessable("VNC host is required when remote access is enabled", "invalid_vnc_host")
    if check and enabled:
        ok, err = check_tcp(host.strip(), port)
        if not ok:
            raise unprocessable(f"Could not reach a VNC server at {host}:{port} — {err}", "vnc_unreachable")
