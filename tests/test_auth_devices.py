from __future__ import annotations

from conftest import ADMIN_PIN, BARISTA_PIN, CASHIER_PIN, MANAGER_PIN, SERVER_PIN


def test_health_and_info_are_public(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["app"] == "CafePOS" and body["local"] is True
    info = client.get("/api/info").json()
    assert info["shop_name"] == "Brew & Bean Cafe"
    assert info["protocol"] == 1


def test_directory_never_leaks_pins(client):
    r = client.get("/api/auth/directory")
    assert r.status_code == 200
    text = r.text.lower()
    for staff in r.json()["staff"]:
        assert set(staff.keys()) == {"id", "name", "role", "is_active"}
    assert "pin" not in text.replace("pin_hash", "") or "pin_hash" not in text
    assert "pbkdf2" not in text


def test_login_success_and_failure(client):
    bad = client.post("/api/auth/login", json={"pin": "0000"})
    assert bad.status_code == 401 and bad.json()["error"] == "invalid_pin"
    assert client.post("/api/auth/login", json={"pin": ""}).status_code == 401
    ok = client.post("/api/auth/login", json={"pin": CASHIER_PIN})
    assert ok.status_code == 200
    data = ok.json()
    assert data["staff"]["name"] == "Cashier" and data["staff"]["role"] == "cashier"
    assert data["staff_token"]
    me = client.get("/api/auth/me", headers={"X-Staff-Token": data["staff_token"]})
    assert me.status_code == 200
    assert me.json()["staff"]["role"] == "cashier"
    assert client.post("/api/auth/logout", headers={"X-Staff-Token": data["staff_token"]}).status_code == 200
    # token is dead after logout
    assert client.get("/api/auth/me", headers={"X-Staff-Token": data["staff_token"]}).status_code == 401


def test_requires_authentication(client):
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/orders", json={"table_id": 1}).status_code == 401
    assert client.get("/api/audit").status_code == 401


def test_local_device_token(client):
    r = client.post("/api/devices/local")
    assert r.status_code == 200
    d = r.json()
    assert d["device"]["kind"] == "main_pos" and d["local"] is True and d["device_token"]
    # same token on every call
    assert client.post("/api/devices/local").json()["device_token"] == d["device_token"]
    # token authenticates state reads without a staff session
    assert client.get("/api/state", headers={"X-Device-Token": d["device_token"]}).status_code == 200


def test_device_only_cannot_mutate_orders(client):
    token = client.post("/api/devices/local").json()["device_token"]
    r = client.post("/api/orders", json={"table_id": 1}, headers={"X-Device-Token": token})
    assert r.status_code == 403


def test_pairing_code_flow(client, api):
    admin = api.headers(ADMIN_PIN)
    # cashier may not create pairing codes
    assert client.post("/api/devices/pairing-code", json={}, headers=api.headers(CASHIER_PIN)).status_code == 403
    r = client.post("/api/devices/pairing-code", json={"name": "Tablet-1"}, headers=admin)
    assert r.status_code == 200, r.text
    pending = r.json()
    assert pending["name"] == "Tablet-1" and len(pending["pairing_code"]) == 6 and pending["is_paired"] is False

    # wrong code
    assert client.post("/api/devices/pair", json={"code": "000000", "model": "Tab A7"}).status_code == 401

    paired = client.post("/api/devices/pair", json={
        "code": pending["pairing_code"], "name": "Tablet-1", "model": "Samsung Tab A7", "app_version": "1.0.0",
    })
    assert paired.status_code == 200, paired.text
    body = paired.json()
    assert body["device"]["name"] == "Tablet-1" and body["device"]["is_paired"] is True
    token = body["device_token"]
    # code is single-use
    assert client.post("/api/devices/pair", json={"code": pending["pairing_code"]}).status_code == 401
    # the new device token works for reading state
    assert client.get("/api/state", headers={"X-Device-Token": token}).status_code == 200
    # and shows up in the device list
    devices = client.get("/api/devices", headers=admin).json()["devices"]
    tablet = next(d for d in devices if d["name"] == "Tablet-1")
    assert tablet["model"] == "Samsung Tab A7" and "token" not in tablet


def test_pairing_auto_names_and_rejects_duplicates(client, api):
    admin = api.headers(ADMIN_PIN)
    d1 = client.post("/api/devices/pairing-code", json={}, headers=admin).json()
    assert d1["name"] == "Tablet-1"
    paired = client.post("/api/devices/pair", json={"code": d1["pairing_code"]}).json()
    assert paired["device"]["name"] == "Tablet-1"
    d2 = client.post("/api/devices/pairing-code", json={}, headers=admin).json()
    assert d2["name"] == "Tablet-2"
    # trying to create a code for a name that is already paired fails
    r = client.post("/api/devices/pairing-code", json={"name": "Tablet-1"}, headers=admin)
    assert r.status_code == 409 and r.json()["error"] == "device_name_taken"
    # v2: unpaired code can still be overwritten by generating another code
    d3 = client.post("/api/devices/pairing-code", json={"name": "Tablet-2"}, headers=admin).json()
    assert d3["pairing_code"] != d2["pairing_code"]


def test_pairing_code_expiry(client, api, app):
    admin = api.headers(ADMIN_PIN)
    pending = client.post("/api/devices/pairing-code", json={"name": "Tablet-Old"}, headers=admin).json()
    with app.state.db.tx() as conn:
        conn.execute("UPDATE devices SET pairing_expires_at='2000-01-01 00:00:00' WHERE id=?", (pending["id"],))
    r = client.post("/api/devices/pair", json={"code": pending["pairing_code"]})
    assert r.status_code == 401
    assert "expired" in r.json()["message"].lower()


def test_revoke_and_rename_device(client, api):
    admin = api.headers(ADMIN_PIN)
    pending = client.post("/api/devices/pairing-code", json={}, headers=admin).json()
    paired = client.post("/api/devices/pair", json={"code": pending["pairing_code"]}).json()
    token = paired["device_token"]
    device_id = paired["device"]["id"]
    r = client.patch(f"/api/devices/{device_id}", json={"name": "Patio-1"}, headers=admin)
    assert r.status_code == 200 and r.json()["name"] == "Patio-1"
    # revoking invalidates the token
    r = client.patch(f"/api/devices/{device_id}", json={"revoked": True}, headers=admin)
    assert r.status_code == 200 and r.json()["revoked"] is True
    assert client.get("/api/state", headers={"X-Device-Token": token}).status_code == 401
    # main POS device can never be revoked or deleted
    devices = client.get("/api/devices", headers=admin).json()["devices"]
    main = next(d for d in devices if d["kind"] == "main_pos")
    assert client.patch(f"/api/devices/{main['id']}", json={"revoked": True}, headers=admin).status_code == 422
    assert client.delete(f"/api/devices/{main['id']}", headers=admin).status_code == 422


def test_staff_management_and_pin_rules(client, api):
    admin = api.headers(ADMIN_PIN)
    # cashier cannot manage staff
    assert client.post("/api/admin/staff", json={"name": "X", "role": "cashier", "pin": "4321"}, headers=api.headers(CASHIER_PIN)).status_code == 403
    # invalid PIN formats
    assert client.post("/api/admin/staff", json={"name": "New", "role": "cashier", "pin": "12"}, headers=admin).status_code == 422
    assert client.post("/api/admin/staff", json={"name": "New", "role": "cashier", "pin": "abcd"}, headers=admin).status_code == 422
    # duplicate PIN
    r = client.post("/api/admin/staff", json={"name": "New", "role": "cashier", "pin": CASHIER_PIN}, headers=admin)
    assert r.status_code == 409 and r.json()["error"] == "pin_in_use"
    created = client.post("/api/admin/staff", json={"name": "Joy", "role": "server", "pin": "4321"}, headers=admin)
    assert created.status_code == 200, created.text
    sid = created.json()["id"]
    # new PIN works for login
    assert client.post("/api/auth/login", json={"pin": "4321"}).json()["staff"]["name"] == "Joy"
    # update role + PIN
    r = client.patch(f"/api/admin/staff/{sid}", json={"role": "cashier", "pin": "55555"}, headers=admin)
    assert r.status_code == 200 and r.json()["role"] == "cashier"
    assert client.post("/api/auth/login", json={"pin": "55555"}).status_code == 200
    assert client.post("/api/auth/login", json={"pin": "4321"}).status_code == 401
    # deactivated staff cannot log in
    client.patch(f"/api/admin/staff/{sid}", json={"is_active": False}, headers=admin)
    assert client.post("/api/auth/login", json={"pin": "55555"}).status_code == 401
    # last admin cannot be demoted
    staff = client.get("/api/admin/staff", headers=admin).json()["staff"]
    admin_row = next(s for s in staff if s["role"] == "admin")
    r = client.patch(f"/api/admin/staff/{admin_row['id']}", json={"role": "cashier"}, headers=admin)
    assert r.status_code == 422 and r.json()["error"] == "last_admin"


def test_role_permissions(client, api):
    # barista may not create orders or checkout
    r = client.post("/api/orders", json={"type": "takeaway"}, headers=api.headers(BARISTA_PIN))
    assert r.status_code == 403
    # server may open orders but not checkout or see reports
    r = client.post("/api/orders", json={"type": "takeaway"}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200
    assert client.get("/api/reports/x", headers=api.headers(SERVER_PIN)).status_code == 403
    assert client.post("/api/reports/z", json={}, headers=api.headers(MANAGER_PIN)).status_code == 200
    # cashier cannot change settings or menu
    assert client.put("/api/admin/settings", json={"shop_name": "X"}, headers=api.headers(CASHIER_PIN)).status_code == 403
    assert client.post("/api/admin/products", json={"name": "X"}, headers=api.headers(CASHIER_PIN)).status_code == 403
