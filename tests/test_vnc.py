from __future__ import annotations

import socket
import threading
import time

import pytest

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN

from server.services import remote as remote_svc

BANNER = b"RFB 003.008\n"


class FakeVncServer:
    """Tiny TCP server that behaves like the first bytes of a VNC server (RFB banner + echo)."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.received = b""
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        self.sock.settimeout(0.3)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        try:
            conn.sendall(BANNER)
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                self.received += data
                conn.sendall(data)  # echo
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass


@pytest.fixture()
def fake_vnc():
    remote_svc.revoke_all()
    srv = FakeVncServer()
    try:
        yield srv
    finally:
        srv.close()
        remote_svc.revoke_all()


def _enable(client, api, port, **extra):
    body = {"vnc_enabled": True, "vnc_host": "127.0.0.1", "vnc_port": port, **extra}
    r = client.put("/api/admin/settings", json=body, headers=api.headers(ADMIN_PIN))
    assert r.status_code == 200, r.text
    return r.json()


def test_vnc_disabled_by_default_and_page_is_served(client, api, fake_vnc):
    page = client.get("/vnc")
    assert page.status_code == 200 and "CafePOS" in page.text
    r = client.post("/api/remote/session", json={"pin": MANAGER_PIN})
    assert r.status_code == 403 and r.json()["error"] == "vnc_disabled"
    s = client.get("/api/admin/settings", headers=api.headers(ADMIN_PIN)).json()
    assert s["vnc"]["enabled"] is False and s["vnc"]["host"] == "127.0.0.1" and s["vnc"]["port"] == 5900
    # connection test to the fake VNC server works even before enabling remote access
    client.put("/api/admin/settings", json={"vnc_host": "127.0.0.1", "vnc_port": fake_vnc.port}, headers=api.headers(ADMIN_PIN))
    r = client.post("/api/remote/test", headers=api.headers(MANAGER_PIN))
    assert r.status_code == 200 and r.json()["ok"] is True
    # closed port reports an error instead of crashing
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    dead_port = closed.getsockname()[1]
    closed.close()
    r = client.post("/api/remote/test", json={"port": dead_port}, headers=api.headers(MANAGER_PIN))
    assert r.json()["ok"] is False and r.json()["error"]
    # settings validation
    assert client.put("/api/admin/settings", json={"vnc_port": 70000}, headers=api.headers(ADMIN_PIN)).status_code == 422
    assert client.put("/api/admin/settings", json={"vnc_enabled": True, "vnc_host": ""}, headers=api.headers(ADMIN_PIN)).status_code == 422


def test_remote_session_requires_manager_and_proxies_vnc_bytes(client, api, fake_vnc):
    _enable(client, api, fake_vnc.port)
    # only an admin/manager PIN (or their signed-in session) can get a session token
    assert client.post("/api/remote/session", json={"pin": CASHIER_PIN}).status_code == 403
    assert client.post("/api/remote/session", json={"pin": "9999"}).status_code == 403
    assert client.post("/api/remote/session", json={}).status_code == 401  # not signed in at all
    r = client.post("/api/remote/session", json={"pin": MANAGER_PIN})
    assert r.status_code == 200, r.text
    sess = r.json()
    assert sess["ws_path"].startswith("/vnc/ws?token=") and sess["expires_in"] == 600 and sess["port"] == fake_vnc.port
    # a signed-in manager can also request a session without re-entering the PIN
    r2 = client.post("/api/remote/session", json={}, headers=api.headers(MANAGER_PIN))
    assert r2.status_code == 200 and r2.json()["ws_path"].startswith("/vnc/ws?token=")

    # WebSocket <-> TCP proxy pipes the RFB banner and arbitrary bytes in both directions
    with client.websocket_connect(sess["ws_path"]) as ws:
        assert ws.receive_bytes() == BANNER
        ws.send_bytes(b"RFB-client-hello")
        assert ws.receive_bytes() == b"RFB-client-hello"
        ws.send_bytes(bytes(range(256)))
        assert ws.receive_bytes() == bytes(range(256))
    deadline = time.time() + 2
    while b"RFB-client-hello" not in fake_vnc.received and time.time() < deadline:
        time.sleep(0.02)
    assert b"RFB-client-hello" in fake_vnc.received

    # session tokens are validated; garbage or expired tokens are rejected
    assert remote_svc.validate_session(sess["token"].split("=")[-1]) is True
    with pytest.raises(Exception):
        with client.websocket_connect("/vnc/ws?token=not-a-real-token") as ws:
            ws.receive_bytes()
    # revoking (disabling VNC) invalidates sessions immediately
    client.put("/api/admin/settings", json={"vnc_enabled": False}, headers=api.headers(ADMIN_PIN))
    with pytest.raises(Exception):
        with client.websocket_connect(sess["ws_path"]) as ws:
            ws.receive_bytes()
    # audit trail records the remote session
    entries = client.get("/api/audit", params={"action": "remote_vnc_session"}, headers=api.headers(ADMIN_PIN)).json()["entries"]
    assert entries and entries[0]["detail"]["actor"] == "Manager"
    # cashier cannot use the test endpoint
    assert client.post("/api/remote/test", headers=api.headers(CASHIER_PIN)).status_code == 403


def test_vnc_unreachable_server_closes_ws_cleanly(client, api):
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    dead_port = closed.getsockname()[1]
    closed.close()
    _enable(client, api, dead_port)
    sess = client.post("/api/remote/session", json={"pin": ADMIN_PIN}).json()
    with pytest.raises(Exception):
        with client.websocket_connect(sess["ws_path"]) as ws:
            ws.receive_bytes()


def test_expired_session_token_is_refused(client, api, fake_vnc):
    _enable(client, api, fake_vnc.port)
    sess = client.post("/api/remote/session", json={"pin": MANAGER_PIN}).json()
    token = sess["ws_path"].split("token=")[-1]
    with remote_svc._lock:  # noqa: SLF001
        remote_svc._sessions[token] = time.time() - 5
    assert remote_svc.validate_session(token) is False
    with pytest.raises(Exception):
        with client.websocket_connect(sess["ws_path"]) as ws:
            ws.receive_bytes()
