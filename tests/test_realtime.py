from __future__ import annotations

import pytest

from conftest import ADMIN_PIN, CASHIER_PIN

from server.config import VERSION


def _ws_url(api, staff_pin=None):
    url = f"/ws?device_token={api.device_token}"
    if staff_pin:
        url += f"&staff_token={api.staff_token(staff_pin)}"
    return url


def test_websocket_hello_ping_pong_and_broadcast(client, api):
    with client.websocket_connect(_ws_url(api, CASHIER_PIN)) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["server"]["version"] == VERSION
        snap = hello["snapshot"]
        assert len(snap["tables"]) == 12 and len(snap["products"]) == 32 and snap["orders"] == []
        assert snap["rev"] == 0 and "staff" in snap and "tickets" in snap
        assert hello["you"]["device"] == "MAIN-POS" and hello["you"]["staff"] == "Cashier"

        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        assert pong["type"] == "pong" and pong["rev"] == 0

        # an action on another device (here: HTTP) is pushed to the socket
        t3 = api.table("T3")
        r = client.post("/api/orders", json={"table_id": t3["id"], "guests": 2}, headers=api.headers(CASHIER_PIN))
        assert r.status_code == 200
        evt = ws.receive_json()
        assert evt["type"] == "state" and evt["reason"] == "order.created"
        assert evt["rev"] == 1 and evt["snapshot"]["rev"] == 1
        occupied = next(t for t in evt["snapshot"]["tables"] if t["name"] == "T3")
        assert occupied["state"] == "occupied" and occupied["guests"] == 2
        assert len(evt["snapshot"]["orders"]) == 1

        # firing also pushes a print_jobs event for the main POS print agent
        order = r.json()
        api.add(order["id"], "Ensaymada", 1)
        assert ws.receive_json()["reason"] == "order.items_added"
        fired = api.fire(order["id"])
        evt = ws.receive_json()
        assert evt["type"] == "state" and evt["reason"] == "order.fired"
        assert len(evt["snapshot"]["tickets"]) == 1
        pj = ws.receive_json()
        assert pj["type"] == "print_jobs" and len(pj["jobs"]) == 1
        assert pj["jobs"][0]["kind"] == "ticket" and pj["jobs"][0]["station"] == "none" or pj["jobs"][0]["station"] in ("bar", "kitchen", "none")
        assert set(pj["jobs"][0].keys()) == {"id", "kind", "station", "order_id", "ticket_id", "created_at", "created_by"}

        # checkout pushes state + print jobs (receipt)
        out = api.pay_and_close(order["id"], tendered=20000)
        evt = ws.receive_json()
        assert evt["reason"] == "order.closed"
        assert evt["snapshot"]["orders"] == [] and evt["snapshot"]["tickets"] == []
        assert all(t["state"] == "available" for t in evt["snapshot"]["tables"])
        pj = ws.receive_json()
        assert pj["type"] == "print_jobs" and len(pj["jobs"]) == 2  # ticket + receipt
        assert any(j["kind"] == "receipt" for j in pj["jobs"])


def test_two_clients_stay_in_sync(client, api):
    # pair a tablet and use it for the second connection
    admin = api.headers(ADMIN_PIN)
    pending = client.post("/api/devices/pairing-code", json={"name": "Tablet-1"}, headers=admin).json()
    paired = client.post("/api/devices/pair", json={"code": pending["pairing_code"]}).json()
    tablet_token = paired["device_token"]
    tablet_staff = client.post("/api/auth/login", json={"pin": CASHIER_PIN}).json()["staff_token"]
    with client.websocket_connect(f"/ws?device_token={api.device_token}") as main_ws, \
            client.websocket_connect(f"/ws?device_token={tablet_token}&staff_token={tablet_staff}") as tab_ws:
        hello_main = main_ws.receive_json()
        assert hello_main["type"] == "hello"
        base_rev = hello_main["snapshot"]["rev"]
        hello = tab_ws.receive_json()
        assert hello["type"] == "hello" and hello["you"]["device"] == "Tablet-1"
        assert hello["snapshot"]["rev"] == base_rev
        # tablet opens a table and adds an item
        t1 = api.table("T1")
        r = client.post("/api/orders", json={"table_id": t1["id"]}, headers={"X-Device-Token": tablet_token, "X-Staff-Token": tablet_staff})
        assert r.status_code == 200
        e1 = main_ws.receive_json()
        e2 = tab_ws.receive_json()
        assert e1["reason"] == e2["reason"] == "order.created" and e1["rev"] == e2["rev"] == base_rev + 1
        order = r.json()
        product = api.product("Ensaymada")
        r = client.post(f"/api/orders/{order['id']}/items", json={"items": [{"product_id": product["id"], "qty": 1}]},
                        headers={"X-Device-Token": tablet_token, "X-Staff-Token": tablet_staff})
        assert r.status_code == 200
        e1 = main_ws.receive_json()
        e2 = tab_ws.receive_json()
        assert e1["rev"] == e2["rev"] == base_rev + 2
        # main POS pays; both see it
        rev = e1["snapshot"]["orders"][0]["rev"]
        r = client.post(f"/api/orders/{order['id']}/checkout", json={"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 9500}]},
                        headers=api.headers(CASHIER_PIN))
        assert r.status_code == 200, r.text
        for ws in (main_ws, tab_ws):
            evt = ws.receive_json()
            assert evt["reason"] == "order.closed" and evt["snapshot"]["orders"] == []
            assert evt["rev"] == base_rev + 3
            pj = ws.receive_json()
            assert pj["type"] == "print_jobs"


def test_websocket_rejects_bad_tokens(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws?device_token=not-a-real-token") as ws:
            ws.receive_json()
    with pytest.raises(Exception):
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()


def test_revoked_device_socket_is_closed(client, api):
    admin = api.headers(ADMIN_PIN)
    pending = client.post("/api/devices/pairing-code", json={"name": "Tablet-1"}, headers=admin).json()
    paired = client.post("/api/devices/pair", json={"code": pending["pairing_code"]}).json()
    token, device_id = paired["device_token"], paired["device"]["id"]
    with client.websocket_connect(f"/ws?device_token={token}") as ws:
        assert ws.receive_json()["type"] == "hello"
        r = client.patch(f"/api/devices/{device_id}", json={"revoked": True}, headers=admin)
        assert r.status_code == 200
        # server closes the socket; further reads fail
        with pytest.raises(Exception):
            for _ in range(3):
                ws.receive_json()
    # after revocation the token no longer authorises HTTP either
    assert client.get("/api/state", headers={"X-Device-Token": token}).status_code == 401
