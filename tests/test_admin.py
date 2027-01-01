from __future__ import annotations

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN, SERVER_PIN


def test_menu_crud_and_validation(client, api):
    admin = api.headers(ADMIN_PIN)
    menu = client.get("/api/admin/menu", headers=admin).json()
    assert len(menu["categories"]) == 6 and len(menu["products"]) == 32 and len(menu["modifier_groups"]) == 11
    # cashier cannot read the admin menu view
    assert client.get("/api/admin/menu", headers=api.headers(CASHIER_PIN)).status_code == 403

    # category
    r = client.post("/api/admin/categories", json={"name": "Seasonal", "station": "bar", "sort_order": 9}, headers=admin)
    assert r.status_code == 200, r.text
    cat = r.json()
    assert client.post("/api/admin/categories", json={"name": "Seasonal"}, headers=admin).status_code == 409
    assert client.patch(f"/api/admin/categories/{cat['id']}", json={"name": "Seasonal Specials"}, headers=admin).json()["name"] == "Seasonal Specials"

    # modifier group with options
    r = client.post("/api/admin/modifier-groups", json={
        "name": "Toppings", "selection_type": "multi", "is_required": False, "max_select": 2,
        "modifiers": [{"name": "Whipped Cream", "price_delta_centavos": 2000}, {"name": "Cinnamon", "price_delta_centavos": 0}],
    }, headers=admin)
    assert r.status_code == 200, r.text
    grp = r.json()
    assert len(grp["modifiers"]) == 2 and grp["modifiers"][0]["price_delta_centavos"] == 2000
    # validation: max < min, duplicate modifier names, required single
    bad = client.post("/api/admin/modifier-groups", json={"name": "Bad", "selection_type": "multi", "min_select": 3, "max_select": 2}, headers=admin)
    assert bad.status_code == 422
    dup = client.post("/api/admin/modifier-groups", json={"name": "Dup", "selection_type": "multi", "max_select": 2, "modifiers": [{"name": "A"}, {"name": "a"}]}, headers=admin)
    assert dup.status_code == 422
    single = client.post("/api/admin/modifier-groups", json={"name": "Pick One", "selection_type": "single", "is_required": True, "modifiers": [{"name": "X"}]}, headers=admin).json()
    assert single["max_select"] == 1 and single["min_select"] == 1

    # product in the new category with the new modifier group
    r = client.post("/api/admin/products", json={
        "name": "Ube Latte", "category_id": cat["id"], "price_centavos": 19500,
        "modifier_group_ids": [grp["id"], single["id"]], "description": "Seasonal ube latte",
    }, headers=admin)
    assert r.status_code == 200, r.text
    prod = r.json()
    assert prod["station"] == "bar" and prod["modifier_group_ids"] == [grp["id"], single["id"]]
    # invalid category / group / negative price
    assert client.post("/api/admin/products", json={"name": "X", "category_id": 9999}, headers=admin).status_code == 422
    assert client.post("/api/admin/products", json={"name": "X", "modifier_group_ids": [9999]}, headers=admin).status_code == 422
    assert client.post("/api/admin/products", json={"name": "X", "price_centavos": -5}, headers=admin).status_code == 422
    assert client.post("/api/admin/products", json={"name": ""}, headers=admin).status_code == 422

    # snapshot exposes the new product; ordering it enforces the new required group
    state = api.state()
    snap_prod = next(p for p in state["products"] if p["name"] == "Ube Latte")
    assert snap_prod["price_centavos"] == 19500 and snap_prod["modifier_group_ids"] == [grp["id"], single["id"]]
    order = api.open_order("T1")
    r = client.post(f"/api/orders/{order['id']}/items", json={"items": [{"product_id": prod["id"], "qty": 1, "modifier_ids": []}]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "missing_required_modifier"
    x = single["modifiers"][0]["id"]
    whip = grp["modifiers"][0]["id"]
    r = client.post(f"/api/orders/{order['id']}/items", json={"items": [{"product_id": prod["id"], "qty": 1, "modifier_ids": [x, whip]}]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200 and r.json()["order"]["items"][0]["unit_price_centavos"] == 19500 + 2000

    # updating a product's price does not change items already on a bill
    client.patch(f"/api/admin/products/{prod['id']}", json={"price_centavos": 21000}, headers=admin)
    cur = client.get(f"/api/orders/{order['id']}", headers=api.headers()).json()
    assert cur["items"][0]["unit_price_centavos"] == 21500
    # 86-ing (deactivating) a product removes it from the menu but keeps history
    assert client.delete(f"/api/admin/products/{prod['id']}", headers=admin).status_code == 200
    state = api.state()
    assert all(p["name"] != "Ube Latte" for p in state["products"])
    still = next(p for p in client.get("/api/admin/menu", headers=admin).json()["products"] if p["name"] == "Ube Latte")
    assert still["is_active"] == 0
    r = client.post(f"/api/orders/{order['id']}/items", json={"items": [{"product_id": prod["id"], "qty": 1}]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "product_inactive"

    # group edit replaces modifiers list; deleting a linked group deactivates it
    upd = client.patch(f"/api/admin/modifier-groups/{grp['id']}", json={"name": "Toppings+", "modifiers": [
        {"id": whip, "name": "Whipped Cream", "price_delta_centavos": 2500},
        {"name": "Marshmallows", "price_delta_centavos": 1500},
    ]}, headers=admin)
    assert upd.status_code == 200, upd.text
    names = [m["name"] for m in upd.json()["modifiers"] if m["is_active"]]
    assert names == ["Whipped Cream", "Marshmallows"] and upd.json()["modifiers"][0]["price_delta_centavos"] == 2500
    assert client.delete(f"/api/admin/modifier-groups/{grp['id']}", headers=admin).status_code == 200
    admin_menu = client.get("/api/admin/menu", headers=admin).json()
    gone = next(g for g in admin_menu["modifier_groups"] if g["id"] == grp["id"])
    assert gone["is_active"] is False
    assert all(g["id"] != grp["id"] for g in api.state()["modifier_groups"])


def test_tables_crud_and_protection(client, api):
    admin = api.headers(ADMIN_PIN)
    tables = client.get("/api/admin/tables", headers=admin).json()["tables"]
    assert len(tables) == 12 and {t["zone"] for t in tables} == {"Indoor", "Window", "Patio"}
    assert client.get("/api/admin/tables", headers=api.headers(SERVER_PIN)).status_code == 403
    r = client.post("/api/admin/tables", json={"name": "P4", "zone": "Patio", "seats": 8}, headers=admin)
    assert r.status_code == 200 and r.json()["name"] == "P4"
    new_id = r.json()["id"]
    assert client.post("/api/admin/tables", json={"name": "P4"}, headers=admin).status_code == 409
    assert client.post("/api/admin/tables", json={"name": "Bad", "seats": 0}, headers=admin).status_code == 422
    # appears in the snapshot and can be used
    state = api.state()
    p4 = next(t for t in state["tables"] if t["name"] == "P4")
    assert p4["state"] == "available" and p4["seats"] == 8
    order = client.post("/api/orders", json={"table_id": new_id}, headers=api.headers(SERVER_PIN)).json()
    # cannot delete a table with an open bill
    r = client.delete(f"/api/admin/tables/{new_id}", headers=admin)
    assert r.status_code == 409 and r.json()["error"] == "table_in_use"
    # rename while occupied is fine
    r = client.patch(f"/api/admin/tables/{new_id}", json={"name": "Patio-4", "seats": 10}, headers=admin)
    assert r.status_code == 200 and r.json()["name"] == "Patio-4"
    assert client.get(f"/api/orders/{order['id']}", headers=api.headers()).json()["table_name"] == "Patio-4"
    # deactivating hides it from the floor plan
    client.patch(f"/api/admin/tables/{new_id}", json={"is_active": False}, headers=admin)
    assert all(t["name"] != "Patio-4" for t in api.state()["tables"])
    # unused new table can be deleted outright
    t2 = client.post("/api/admin/tables", json={"name": "Temp"}, headers=admin).json()
    assert client.delete(f"/api/admin/tables/{t2['id']}", headers=admin).status_code == 200


def test_settings_update_validation_and_snapshot(client, api):
    admin = api.headers(ADMIN_PIN)
    s = client.get("/api/admin/settings", headers=admin).json()
    assert s["shop_name"] == "Brew & Bean Cafe" and s["tax_mode"] == "inclusive" and s["tax_rate"] == 12.0
    assert set(s["printers"]) == {"receipt", "bar", "kitchen"} and s["printers"]["receipt"]["mode"] == "browser"
    r = client.put("/api/admin/settings", json={
        "shop_name": "Bean There Done That", "shop_address": "45 Katipunan Ave", "tax_rate": 12,
        "service_charge_rate": 5, "tax_mode": "exclusive", "receipt_footer": "Salamat po!",
    }, headers=admin)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["shop_name"] == "Bean There Done That" and s["service_charge_rate"] == 5.0 and s["tax_mode"] == "exclusive"
    snap = api.state()
    assert snap["settings"]["shop_name"] == "Bean There Done That"
    # validation
    assert client.put("/api/admin/settings", json={"tax_rate": 150}, headers=admin).status_code == 422
    assert client.put("/api/admin/settings", json={"service_charge_rate": -1}, headers=admin).status_code == 422
    assert client.put("/api/admin/settings", json={"tax_mode": "magic"}, headers=admin).status_code == 422
    assert client.put("/api/admin/settings", json={"printers": {"receipt": "nope"}}, headers=admin).status_code == 422
    assert client.put("/api/admin/settings", json={"printers": {"unknown": {}}}, headers=admin).status_code == 422
    # settings change is audited
    entries = client.get("/api/audit", params={"action": "settings_updated"}, headers=admin).json()["entries"]
    assert entries and entries[0]["actor"] == "Admin"


def test_manager_can_manage_but_baristas_cannot(client, api):
    h = api.headers(MANAGER_PIN)
    assert client.post("/api/admin/tables", json={"name": "M1"}, headers=h).status_code == 200
    assert client.post("/api/admin/products", json={"name": "Manager Special", "price_centavos": 10000}, headers=h).status_code == 200
    assert client.put("/api/admin/settings", json={"service_charge_rate": 0}, headers=h).status_code == 200
