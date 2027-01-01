from __future__ import annotations

import pytest

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN, SERVER_PIN


def _enable_display(client, api, **extra):
    body = {
        "customer_display_enabled": True,
        "display_welcome_text": "Welcome to Brew & Bean!",
        "display_thankyou_text": "Salamat po! Come again.",
        "display_thanks_seconds": 12,
        **extra,
    }
    r = client.put("/api/admin/settings", json=body, headers=api.headers(ADMIN_PIN))
    assert r.status_code == 200, r.text
    return r.json()


def test_display_disabled_by_default_and_key_created_on_enable(client, api):
    r = client.get("/api/display/state", params={"key": "anything"})
    assert r.status_code == 403 and r.json()["error"] == "display_disabled"
    assert api.state()["settings"]["customer_display_enabled"] is False
    s = _enable_display(client, api)
    assert s["display"]["enabled"] is True
    key = s["display"]["key"]
    assert len(key) >= 24 and s["display"]["url_path"] == f"/display?key={key}"
    assert s["display"]["welcome_text"] == "Welcome to Brew & Bean!" and s["display"]["thanks_seconds"] == 12
    assert api.state()["settings"]["customer_display_enabled"] is True
    # the customer-facing state is public with the key, but never exposes staff/orders lists
    st = client.get("/api/display/state", params={"key": key})
    assert st.status_code == 200
    payload = st.json()
    assert payload["mode"] == "idle" and payload["shop_name"] == "Brew & Bean Cafe"
    assert payload["welcome_text"] == "Welcome to Brew & Bean!"
    assert "orders" not in payload and "staff" not in payload
    # wrong key rejected
    assert client.get("/api/display/state", params={"key": "nope"}).status_code == 403
    assert client.get("/api/display/state").status_code == 403
    # display page is served
    page = client.get("/display")
    assert page.status_code == 200 and "CafePOS" in page.text


def test_follow_bill_shows_items_modifiers_and_total_then_thankyou(client, api):
    s = _enable_display(client, api)
    key = s["display"]["key"]
    order = api.open_order("T3", guests=2)
    api.latte(order["id"], 2)  # 19000 x 2
    # following requires a signed-in staff member (a device token alone is not enough)
    r = client.post("/api/display/follow", json={"order_id": order["id"]}, headers={"X-Device-Token": api.device_token})
    assert r.status_code == 403
    assert client.post("/api/display/follow", json={"order_id": order["id"]}).status_code == 401
    r = client.post("/api/display/follow", json={"order_id": order["id"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200, r.text
    state = client.get("/api/display/state", params={"key": key}).json()
    assert state["mode"] == "bill"
    disp = state["order"]
    assert disp["table_name"] == "T3" and disp["guests"] == 2 and len(disp["items"]) == 1
    item = disp["items"][0]
    assert item["name"] == "Latte" and item["qty"] == 2 and "Medium (16oz)" in item["modifiers"] and "Iced" in item["modifiers"]
    assert disp["total_centavos"] == 38000 and disp["subtotal_centavos"] == 38000
    assert "order_no" in disp and "payments" not in disp and "server_name" not in disp

    # WebSocket display gets hello + live updates, and no staff-only state snapshots
    with client.websocket_connect(f"/ws/display?key={key}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "display" and hello["state"]["mode"] == "bill"
        assert hello["state"]["order"]["table_name"] == "T3"
        # adding an item pushes a display update
        api.add(order["id"], "Ensaymada", 1, pin=SERVER_PIN)
        evt = ws.receive_json()
        assert evt["type"] == "display" and evt["reason"] == "order.items_added"
        assert evt["state"]["mode"] == "bill" and len(evt["state"]["order"]["items"]) == 2
        assert evt["state"]["order"]["total_centavos"] == 38000 + 9500
        # ping/pong
        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        assert pong["type"] == "pong"

    # paying shows the thank-you screen with the change due
    api.pay_and_close(order["id"], pin=CASHIER_PIN, tendered=50000)
    state = client.get("/api/display/state", params={"key": key}).json()
    assert state["mode"] == "thankyou"
    thanks = state["thanks"]
    assert thanks["total_centavos"] == 47500 and thanks["change_centavos"] == 2500
    assert thanks["table_name"] == "T3" and thanks["receipt_no"].startswith("R-")
    assert state["thankyou_text"] == "Salamat po! Come again."
    # clearing goes back to the welcome screen
    assert client.post("/api/display/clear", headers=api.headers(SERVER_PIN)).status_code == 200
    assert client.get("/api/display/state", params={"key": key}).json()["mode"] == "idle"


def test_display_ws_pushes_checkout_thankyou_and_void_resets(client, api):
    key = _enable_display(client, api)["display"]["key"]
    order = api.open_order("T5", pin=SERVER_PIN)
    api.add(order["id"], "Ensaymada", 1, pin=SERVER_PIN)
    client.post("/api/display/follow", json={"order_id": order["id"]}, headers=api.headers(SERVER_PIN))
    with client.websocket_connect(f"/ws/display?key={key}") as ws:
        assert ws.receive_json()["state"]["mode"] == "bill"
        api.pay_and_close(order["id"], tendered=10000)
        evt = ws.receive_json()
        assert evt["reason"] == "order.closed" and evt["state"]["mode"] == "thankyou"
        assert evt["state"]["thanks"]["change_centavos"] == 500
    # voiding a followed bill returns the screen to idle
    o2 = api.open_order("T6", pin=SERVER_PIN)
    api.add(o2["id"], "Ensaymada", 1, pin=SERVER_PIN)
    client.post("/api/display/follow", json={"order_id": o2["id"]}, headers=api.headers(SERVER_PIN))
    assert client.get("/api/display/state", params={"key": key}).json()["mode"] == "bill"
    r = client.post(f"/api/orders/{o2['id']}/void", json={"reason": "test", "manager_pin": MANAGER_PIN}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200
    assert client.get("/api/display/state", params={"key": key}).json()["mode"] == "idle"


def test_disabling_display_or_rotating_key_cuts_access(client, api):
    admin = api.headers(ADMIN_PIN)
    key = _enable_display(client, api)["display"]["key"]
    r = client.post("/api/admin/display/rotate-key", headers=admin)
    assert r.status_code == 200
    new_key = r.json()["key"]
    assert new_key != key and len(new_key) >= 24
    assert client.get("/api/display/state", params={"key": key}).status_code == 403
    assert client.get("/api/display/state", params={"key": new_key}).status_code == 200
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/display?key=wrong") as ws:
            ws.receive_json()
    # rotating the key is manager/admin only
    assert client.post("/api/admin/display/rotate-key", headers=api.headers(CASHIER_PIN)).status_code == 403
    # disabling the display blocks the public state immediately
    r = client.put("/api/admin/settings", json={"customer_display_enabled": False}, headers=admin)
    assert r.status_code == 200 and r.json()["display"]["enabled"] is False
    assert client.get("/api/display/state", params={"key": new_key}).status_code == 403
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/display?key={new_key}") as ws:
            ws.receive_json()


def test_display_settings_validation(client, api):
    admin = api.headers(ADMIN_PIN)
    assert client.put("/api/admin/settings", json={"display_thanks_seconds": 1}, headers=admin).status_code == 422
    assert client.put("/api/admin/settings", json={"display_thanks_seconds": 999}, headers=admin).status_code == 422
    r = client.put("/api/admin/settings", json={"display_welcome_text": "Hi!", "display_thankyou_text": "Bye!"}, headers=admin)
    assert r.status_code == 200 and r.json()["display"]["welcome_text"] == "Hi!"
    # display follow ignores closed bills and validates ids
    order = api.open_order("T1", pin=SERVER_PIN)
    api.add(order["id"], "Ensaymada", 1, pin=SERVER_PIN)
    api.pay_and_close(order["id"])
    r = client.post("/api/display/follow", json={"order_id": order["id"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200  # accepted but nothing shown
    assert client.post("/api/display/follow", json={"order_id": "abc"}, headers=api.headers(SERVER_PIN)).status_code == 422
