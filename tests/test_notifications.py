from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN, SERVER_PIN

from server.db import Database
from server.services import notifications as notify_svc

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij"


class FakeTelegram:
    def __init__(self):
        self.messages: list[dict] = []
        self.fail = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = {}
                owner.messages.append({"path": self.path, "body": body})
                if owner.fail:
                    data = json.dumps({"ok": False, "description": "simulated telegram failure"}).encode()
                    self.send_response(500)
                else:
                    data = json.dumps({"ok": True, "result": {"message_id": len(owner.messages)}}).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):  # silence test output
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def tg():
    fake = FakeTelegram()
    try:
        yield fake
    finally:
        fake.close()


def _enable(client, api, base, pin=ADMIN_PIN, **overrides):
    body = {
        "telegram_enabled": True, "telegram_bot_token": TOKEN, "telegram_chat_id": "-100777",
        "telegram_api_base": base, "telegram_on_order": True, "telegram_on_sale": True, "telegram_on_void": True,
        **overrides,
    }
    r = client.put("/api/admin/settings", json=body, headers=api.headers(pin))
    assert r.status_code == 200, r.text
    return r.json()


def test_disabled_by_default_and_settings_mask_the_token(client, api, app, tg):
    s = client.get("/api/admin/settings", headers=api.headers(ADMIN_PIN)).json()
    assert s["telegram"]["enabled"] is False and s["telegram"]["has_token"] is False
    # bad token format rejected
    r = client.put("/api/admin/settings", json={"telegram_bot_token": "not-a-token"}, headers=api.headers(ADMIN_PIN))
    assert r.status_code == 422 and r.json()["error"] == "invalid_telegram_token"
    r = client.put("/api/admin/settings", json={"telegram_api_base": "ftp://nope"}, headers=api.headers(ADMIN_PIN))
    assert r.status_code == 422
    s = _enable(client, api, tg.base)
    assert s["telegram"]["enabled"] is True and s["telegram"]["has_token"] is True
    assert s["telegram"]["token_hint"] == "••••ghij"
    # the raw token never leaves the server through the admin endpoints
    view = client.get("/api/admin/notifications", headers=api.headers(MANAGER_PIN))
    assert view.status_code == 200
    assert TOKEN not in view.text and "ABCDEFGHIJKLMNOPQRSTUVWXYZ" not in view.text
    # blank / masked token fields keep the saved token
    r = client.put("/api/admin/settings", json={"telegram_bot_token": "", "telegram_chat_id": "-100888"}, headers=api.headers(ADMIN_PIN))
    assert r.status_code == 200 and r.json()["telegram"]["has_token"] is True and r.json()["telegram"]["chat_id"] == "-100888"
    r = client.put("/api/admin/settings", json={"telegram_bot_token": "••••••••"}, headers=api.headers(ADMIN_PIN))
    assert r.json()["telegram"]["has_token"] is True
    # doing nothing while disabled queues nothing
    client.put("/api/admin/settings", json={"telegram_enabled": False}, headers=api.headers(ADMIN_PIN))
    order = api.open_order("T1")
    assert notify_svc.recent_queue(app.state.db, 10) == []


def test_order_sale_and_void_notifications_are_sent(client, api, app, tg):
    _enable(client, api, tg.base)
    db = app.state.db
    order = api.open_order("T3", guests=2)
    rows = notify_svc.recent_queue(db)
    assert len(rows) == 1 and rows[0]["kind"] == "order" and rows[0]["status"] == "pending" and rows[0]["order_id"] == order["id"]
    assert "New order" in rows[0]["text"] and "Table T3" in rows[0]["text"] and "2 guest" in rows[0]["text"] and "Cashier" in rows[0]["text"]

    result = notify_svc.process_queue_once(db, timeout=3)
    assert result["sent"] == 1 and result["failed"] == 0
    assert len(tg.messages) == 1
    m = tg.messages[0]
    assert m["path"] == f"/bot{TOKEN}/sendMessage"
    assert m["body"]["chat_id"] == "-100777" and "New order" in m["body"]["text"] and m["body"]["disable_web_page_preview"] is True
    assert notify_svc.recent_queue(db)[0]["status"] == "sent" and notify_svc.recent_queue(db)[0]["sent_at"]

    # sale notification
    api.latte(order["id"], 2)  # 380.00
    api.pay_and_close(order["id"], tendered=40000)
    rows = notify_svc.recent_queue(db)
    sale = next(r for r in rows if r["kind"] == "sale")
    assert "Sale completed" in sale["text"] and "Receipt R-" in sale["text"] and "Total: ₱380.00" in sale["text"]
    assert "CASH ₱380.00" in sale["text"] and "Change: ₱20.00" in sale["text"] and "Latte" in sale["text"]
    notify_svc.process_queue_once(db, timeout=3)
    assert any("Sale completed" in m["body"]["text"] for m in tg.messages)

    # comp notification (manager approval)
    o2 = api.open_order("T5")
    res = api.add(o2["id"], "Banana Bread", 2)
    fired = api.fire(o2["id"])
    item = next(i for i in fired["order"]["items"] if i["name"] == "Banana Bread")
    r = client.post(
        f"/api/orders/{o2['id']}/items/{item['id']}/void",
        json={"kind": "comp", "reason": "Manager treat", "order_rev": fired["order"]["rev"]},
        headers=api.headers(MANAGER_PIN),
    )
    assert r.status_code == 200, r.text
    void_row = next(x for x in notify_svc.recent_queue(db) if x["kind"] == "void")
    assert "Comped item" in void_row["text"] and "Banana Bread" in void_row["text"] and "Manager treat" in void_row["text"]
    notify_svc.process_queue_once(db, timeout=3)
    assert any("Comped item" in m["body"]["text"] for m in tg.messages)

    # voiding the whole bill also notifies
    r = client.post(f"/api/orders/{o2['id']}/void", json={"reason": "walked out", "manager_pin": MANAGER_PIN}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200
    assert any("Bill voided" in x["text"] and "walked out" in x["text"] for x in notify_svc.recent_queue(db) if x["kind"] == "void")


def test_event_toggles_and_retry_behaviour(client, api, app, tg):
    db = app.state.db
    _enable(client, api, tg.base, telegram_on_order=False)
    o = api.open_order("T2")
    assert notify_svc.recent_queue(db) == []  # order toggle is off
    api.add(o["id"], "Ensaymada", 1)
    api.pay_and_close(o["id"])
    sale = notify_svc.recent_queue(db)
    assert len(sale) == 1 and sale[0]["kind"] == "sale"

    # failed sends are retried with backoff, then marked failed after 3 attempts
    tg.fail = True
    notify_svc.process_queue_once(db, timeout=3)
    row = notify_svc.recent_queue(db)[0]
    assert row["status"] == "pending" and row["attempts"] == 1 and "simulated telegram failure" in row["last_error"]
    assert row["next_attempt_at"] > row["created_at"]
    # not due yet
    assert notify_svc.process_queue_once(db, timeout=3)["sent"] == 0
    with db.tx() as conn:
        conn.execute("UPDATE notify_queue SET next_attempt_at='2000-01-01 00:00:00' WHERE id=?", (row["id"],))
    notify_svc.process_queue_once(db, timeout=3)
    row = notify_svc.recent_queue(db)[0]
    assert row["status"] == "pending" and row["attempts"] == 2
    with db.tx() as conn:
        conn.execute("UPDATE notify_queue SET next_attempt_at='2000-01-01 00:00:00' WHERE id=?", (row["id"],))
    notify_svc.process_queue_once(db, timeout=3)
    row = notify_svc.recent_queue(db)[0]
    assert row["status"] == "failed" and row["attempts"] == 3 and row["last_error"]
    # failed rows are never retried again
    tg.fail = False
    with db.tx() as conn:
        conn.execute("UPDATE notify_queue SET next_attempt_at='2000-01-01 00:00:00' WHERE id=?", (row["id"],))
    assert notify_svc.process_queue_once(db, timeout=3)["sent"] == 0
    # a message queued while enabled is kept (not dropped) if the bot is disabled before it is sent
    client.put("/api/admin/settings", json={"telegram_enabled": True, "telegram_on_order": True}, headers=api.headers(ADMIN_PIN))
    o2 = api.open_order("T2")
    pending = [r for r in notify_svc.recent_queue(db) if r["kind"] == "order" and r["order_id"] == o2["id"]]
    assert len(pending) == 1 and pending[0]["status"] == "pending"
    client.put("/api/admin/settings", json={"telegram_enabled": False}, headers=api.headers(ADMIN_PIN))
    res = notify_svc.process_queue_once(db, timeout=3)
    assert res["skipped"] >= 1 and res["sent"] == 0
    still = next(r for r in notify_svc.recent_queue(db) if r["kind"] == "order" and r["order_id"] == o2["id"])
    assert still["status"] == "pending" and still["attempts"] == 0
    # while disabled nothing new is queued
    api.open_order("T1")
    assert not [r for r in notify_svc.recent_queue(db) if r["kind"] == "order" and r["text"].find("Table T1") >= 0]
    # re-enabling lets the queued message go out
    tg.fail = False
    client.put("/api/admin/settings", json={"telegram_enabled": True}, headers=api.headers(ADMIN_PIN))
    res = notify_svc.process_queue_once(db, timeout=3)
    assert res["sent"] >= 1
    sent_row = next(r for r in notify_svc.recent_queue(db) if r["kind"] == "order" and r["order_id"] == o2["id"])
    assert sent_row["status"] == "sent"


def test_test_message_endpoint_and_permissions(client, api, app, tg):
    _enable(client, api, tg.base)
    h = api.headers(MANAGER_PIN)
    assert client.post("/api/admin/notifications/test", headers=api.headers(CASHIER_PIN)).status_code == 403
    r = client.post("/api/admin/notifications/test", headers=h)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert len(tg.messages) == 1 and "test notification" in tg.messages[0]["body"]["text"]
    view = client.get("/api/admin/notifications", headers=h).json()
    assert view["queue"] and view["queue"][0]["kind"] == "test" and view["queue"][0]["status"] == "sent"
    # telegram API failure is reported back cleanly
    tg.fail = True
    r = client.post("/api/admin/notifications/test", headers=h)
    assert r.status_code == 200 and r.json()["ok"] is False and "simulated" in r.json()["error"]
    # without token/chat a test fails gracefully
    client.put("/api/admin/settings", json={"telegram_clear_token": True}, headers=api.headers(ADMIN_PIN))
    r = client.post("/api/admin/notifications/test", headers=h)
    assert r.json()["ok"] is False and "not configured" in r.json()["error"]
