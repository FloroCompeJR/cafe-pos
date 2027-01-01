from __future__ import annotations

from conftest import ADMIN_PIN, BARISTA_PIN, CASHIER_PIN, MANAGER_PIN, SERVER_PIN


def test_open_order_occupies_table_and_prevents_double_billing(client, api):
    t = api.table("T3")
    r = client.post("/api/orders", json={"table_id": t["id"], "guests": 3}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200
    order = r.json()
    assert order["table_name"] == "T3" and order["status"] == "open" and order["guests"] == 3
    assert order["order_no"].endswith("-001") and order["rev"] == 1
    assert order["server_name"] == "Cashier"
    # second attempt on the same table returns the active bill
    r2 = client.post("/api/orders", json={"table_id": t["id"]}, headers=api.headers(SERVER_PIN))
    assert r2.status_code == 409 and r2.json()["error"] == "table_in_use"
    assert r2.json()["order"]["id"] == order["id"]
    # snapshot reflects occupied state
    state = api.state()
    t3 = next(x for x in state["tables"] if x["name"] == "T3")
    assert t3["state"] == "occupied" and t3["order_id"] == order["id"] and t3["guests"] == 3


def test_takeaway_order_needs_no_table(client, api):
    r = client.post("/api/orders", json={"type": "takeaway"}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200
    o = r.json()
    assert o["type"] == "takeaway" and o["table_id"] is None and o["table_name"] is None
    # a table_id forces dine-in
    r2 = client.post("/api/orders", json={"type": "takeaway", "table_id": api.table("T1")["id"]}, headers=api.headers(SERVER_PIN))
    assert r2.json()["type"] == "dine_in"


def test_required_and_invalid_modifiers_are_rejected(client, api):
    order = api.open_order("T3")
    latte = api.product("Latte")
    # missing Size/Temperature/Sweetness
    r = client.post(f"/api/orders/{order['id']}/items",
                    json={"items": [{"product_id": latte["id"], "qty": 1, "modifier_ids": []}]},
                    headers=api.headers(CASHIER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "missing_required_modifier"
    # too many single-select modifiers (two sizes)
    size_group = next(g for g in api.state()["modifier_groups"] if g["name"] == "Size")
    two_sizes = [size_group["modifiers"][0]["id"], size_group["modifiers"][1]["id"]]
    r = client.post(f"/api/orders/{order['id']}/items",
                    json={"items": [{"product_id": latte["id"], "qty": 1, "modifier_ids": two_sizes}]},
                    headers=api.headers(CASHIER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "invalid_modifiers"
    # modifier that belongs to a group not attached to the product (Croissant has no Size group)
    croissant = api.product("Butter Croissant")
    r = client.post(f"/api/orders/{order['id']}/items",
                    json={"items": [{"product_id": croissant["id"], "qty": 1, "modifier_ids": [size_group["modifiers"][0]["id"]]}]},
                    headers=api.headers(CASHIER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "invalid_modifiers"
    # no partial writes happened
    cur = client.get(f"/api/orders/{order['id']}", headers=api.headers()).json()
    assert cur["items"] == [] and cur["rev"] == 1


def test_add_items_prices_modifiers_and_totals(client, api):
    order = api.open_order("T3")
    res = api.latte(order["id"], qty=2)  # Medium +3000, Iced, Regular sweetness -> 19000
    cur = res["order"]
    item = cur["items"][0]
    assert item["unit_price_centavos"] == 19000 and item["line_total_centavos"] == 38000
    assert item["status"] == "pending" and item["station"] == "bar" and item["course"] == "drinks"
    assert {m["group"] for m in item["modifiers"]} == {"Size", "Temperature", "Sweetness"}
    assert cur["subtotal_centavos"] == 38000 and cur["total_centavos"] == 38000
    # VAT is inclusive: 38000 * 12 / 112 = 4071.43 -> 4071
    assert cur["tax_centavos"] == 4071 and cur["balance_centavos"] == 38000
    assert cur["rev"] == 2

    # multiple items in one request, incl. kitchen item
    sandwich = api.product("Club Sandwich")
    r = client.post(f"/api/orders/{order['id']}/items",
                    json={"items": [
                        {"product_id": sandwich["id"], "qty": 1, "note": "no onions"},
                        {"product_id": api.product("Classic Cold Brew")["id"], "qty": 1, "seat": 2,
                         "modifier_ids": api.mod_ids(api.product("Classic Cold Brew"), size="Large", sweetness="Regular")},
                    ]},
                    headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200, r.text
    cur = r.json()["order"]
    names = [i["name"] for i in cur["items"]]
    assert names == ["Latte", "Club Sandwich", "Classic Cold Brew"]
    sand = cur["items"][1]
    assert sand["station"] == "kitchen" and sand["course"] == "food" and sand["note"] == "no onions"
    cold = cur["items"][2]
    assert cold["seat"] == 2 and cold["unit_price_centavos"] == 15000 + 5000  # Large
    assert cur["subtotal_centavos"] == 38000 + 22000 + 20000


def test_discount_exclusive_tax_and_service_charge(client, api):
    admin = api.headers(ADMIN_PIN)
    r = client.put("/api/admin/settings", json={"tax_rate": 10, "tax_mode": "exclusive", "service_charge_rate": 5}, headers=admin)
    assert r.status_code == 200, r.text
    order = api.open_order("T4")
    api.add(order["id"], "Butter Croissant", 2)  # 24000
    res = api.latte(order["id"], 1)  # 19000 -> subtotal 43000
    cur = res["order"]
    assert cur["tax_mode"] == "exclusive" and cur["tax_rate"] == 10.0 and cur["service_rate"] == 5.0
    # subtotal 43000; service 5% = 2150; tax 10% of 45150 = 4515; total 49665
    assert cur["subtotal_centavos"] == 43000 and cur["total_centavos"] == 49665
    # apply 10% discount: 4300; base 38700; service 5% = 1935; tax 10% of 40635 = 4064 (4063.5 -> half up); total 44699
    r = client.post(f"/api/orders/{order['id']}/discount", json={"type": "percent", "value": 10, "reason": "Senior"}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200, r.text
    cur = r.json()["order"]
    assert cur["discount_centavos"] == 4300
    assert cur["service_centavos"] == 1935
    assert cur["tax_centavos"] == 4064
    assert cur["total_centavos"] == 38700 + 1935 + 4064 == 44699
    # fixed amount discount
    r = client.post(f"/api/orders/{order['id']}/discount", json={"type": "amount", "value": 5000, "reason": "Goodwill"}, headers=api.headers(CASHIER_PIN))
    cur = r.json()["order"]
    assert cur["discount_centavos"] == 5000
    base = 38000
    assert cur["service_centavos"] == round(base * 5 / 100)
    # amount larger than subtotal is rejected
    r = client.post(f"/api/orders/{order['id']}/discount", json={"type": "amount", "value": 999999}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 422
    # percent > 100 rejected
    assert client.post(f"/api/orders/{order['id']}/discount", json={"type": "percent", "value": 120}, headers=api.headers(CASHIER_PIN)).status_code == 422
    # clear discount
    r = client.post(f"/api/orders/{order['id']}/discount", json={"type": None}, headers=api.headers(CASHIER_PIN))
    cur = r.json()["order"]
    assert cur["discount_centavos"] == 0 and cur["discount_type"] is None
    # 43000 + 5% service 2150 = 45150; tax 10% = 4515; total 49665
    assert cur["total_centavos"] == 43000 + 2150 + 4515 == 49665
    # discount is audited
    entries = client.get("/api/audit", params={"action": "discount_changed"}, headers=admin).json()["entries"]
    assert entries and entries[0]["actor"] == "Cashier"


def test_later_rate_changes_do_not_rewrite_open_bills(client, api):
    order = api.open_order("T5")
    api.add(order["id"], "Ensaymada", 1)
    client.put("/api/admin/settings", json={"tax_mode": "none", "service_charge_rate": 10}, headers=api.headers(ADMIN_PIN))
    res = api.add(order["id"], "Ensaymada", 1)
    assert res["order"]["service_centavos"] == 0  # old bill keeps its snapshot
    new_order = api.open_order("T6")
    res = api.add(new_order["id"], "Ensaymada", 1)
    assert res["order"]["service_centavos"] == 950  # new bill uses the new service charge


def test_stale_rev_on_additive_add_warns_but_keeps_items(client, api):
    order = api.open_order("T3")
    first = api.add(order["id"], "Ensaymada", 1, rev=1)
    assert "warning" not in first
    # second tablet still thinks rev == 1
    res = api.add(order["id"], "Banana Bread", 1, rev=1)
    assert res["order"]["active_item_count"] == 2
    assert res["warning"]["code"] == "order_changed"
    assert res["warning"]["current_rev"] == 2 and res["order"]["rev"] == 3
    # with the fresh rev there is no warning
    res = api.add(order["id"], "Cheese Roll", 1, rev=res["order"]["rev"])
    assert "warning" not in res


def test_fire_creates_tickets_and_print_jobs(client, api):
    order = api.open_order("T3")
    api.latte(order["id"], 1)  # bar
    sandwich = api.product("Club Sandwich")
    client.post(f"/api/orders/{order['id']}/items",
                json={"items": [{"product_id": sandwich["id"], "qty": 1, "note": "cut in half"}]},
                headers=api.headers(CASHIER_PIN))
    cur = client.get(f"/api/orders/{order['id']}", headers=api.headers()).json()
    # stale rev -> 409 conflict with the current order
    r = client.post(f"/api/orders/{order['id']}/fire", json={"order_rev": 1}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "conflict"
    assert r.json()["order"]["rev"] == cur["rev"] and r.json()["current_rev"] == cur["rev"]

    res = api.fire(order["id"])
    assert len(res["tickets"]) == 2
    stations = {t["station"]: t for t in res["tickets"]}
    assert set(stations) == {"bar", "kitchen"}
    bar = stations["bar"]
    assert "BAR TICKET" in bar["text"] and "1x Latte" in bar["text"] and "+ Medium (16oz)" in bar["text"]
    assert "T3" in bar["text"] and order["order_no"] in bar["text"]
    kitchen = stations["kitchen"]
    assert "KITCHEN TICKET" in kitchen["text"] and "1x Club Sandwich" in kitchen["text"] and ">> cut in half" in kitchen["text"]
    assert "PHP" not in bar["text"]  # tickets never show prices
    assert bar["text"].count("#") >= 1
    items = res["order"]["items"]
    assert all(i["status"] == "fired" and i["ticket_id"] and i["fired_at"] for i in items)
    assert res["order"]["pending_count"] == 0

    # tickets appear in the KDS feed
    tickets = api.state()["tickets"]
    assert len(tickets) == 2 and all(t["state"] == "new" for t in tickets)
    # firing again with nothing pending
    r = client.post(f"/api/orders/{order['id']}/fire", json={}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "nothing_to_fire"


def test_fire_filter_by_station_and_held_items(client, api):
    order = api.open_order("T3")
    api.latte(order["id"], 1)
    sandwich = api.product("Club Sandwich")
    client.post(f"/api/orders/{order['id']}/items",
                json={"items": [{"product_id": sandwich["id"], "qty": 1}]}, headers=api.headers(CASHIER_PIN))
    res = api.fire(order["id"], stations=["bar"])
    assert len(res["tickets"]) == 1 and res["tickets"][0]["station"] == "bar"
    statuses = {i["name"]: i["status"] for i in res["order"]["items"]}
    assert statuses == {"Latte": "fired", "Club Sandwich": "pending"}
    # held item can still be edited before it is fired
    held = next(i for i in res["order"]["items"] if i["station"] == "kitchen")
    r = client.patch(f"/api/orders/{order['id']}/items/{held['id']}", json={"qty": 3, "order_rev": res["order"]["rev"]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200 and r.json()["order"]["items"][1]["qty"] == 3
    res2 = api.fire(order["id"])
    assert res2["tickets"][0]["station"] == "kitchen" and res2["tickets"][0]["ticket_no"] == 2


def test_edit_and_remove_pending_items_only(client, api):
    order = api.open_order("T3")
    res = api.latte(order["id"], 1)
    item = res["order"]["items"][0]
    # add a vanilla syrup via edit
    vanilla = next(m["id"] for g in api.state()["modifier_groups"] if g["name"] == "Syrups" for m in g["modifiers"] if m["name"] == "Vanilla")
    base_mods = [m["modifier_id"] for m in item["modifiers"]]
    r = client.patch(f"/api/orders/{order['id']}/items/{item['id']}",
                     json={"qty": 3, "modifier_ids": base_mods + [vanilla], "note": "extra hot", "order_rev": res["order"]["rev"]},
                     headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200, r.text
    upd = r.json()["order"]["items"][0]
    assert upd["qty"] == 3 and upd["note"] == "extra hot" and upd["unit_price_centavos"] == 21500 and upd["line_total_centavos"] == 64500
    # stale rev on edit -> 409
    r = client.patch(f"/api/orders/{order['id']}/items/{item['id']}", json={"qty": 1, "order_rev": 1}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 409
    # fire then try to edit -> locked
    fired = api.fire(order["id"])
    r = client.patch(f"/api/orders/{order['id']}/items/{item['id']}", json={"qty": 1, "order_rev": fired["order"]["rev"]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "item_locked"
    # removing a fired item is also locked
    r = client.delete(f"/api/orders/{order['id']}/items/{item['id']}", params={"order_rev": fired["order"]["rev"]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "item_locked"
    # a pending item can be removed outright
    res = api.add(order["id"], "Ensaymada", 1)
    pending = res["order"]["items"][-1]
    r = client.delete(f"/api/orders/{order['id']}/items/{pending['id']}", params={"order_rev": res["order"]["rev"]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200 and len(r.json()["order"]["items"]) == 1


def test_void_and_comp_require_manager_pin(client, api):
    order = api.open_order("T3")
    api.latte(order["id"], 1)
    res = api.add(order["id"], "Banana Bread", 2)
    cur = res["order"]
    fired = api.fire(order["id"])
    latte = next(i for i in fired["order"]["items"] if i["name"] == "Latte")
    banana = next(i for i in fired["order"]["items"] if i["name"] == "Banana Bread")
    rev = fired["order"]["rev"]

    # cashier without manager PIN -> 403
    r = client.post(f"/api/orders/{order['id']}/items/{latte['id']}/void",
                    json={"kind": "void", "reason": "spilled", "order_rev": rev}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 403 and r.json()["error"] == "manager_pin_required"
    # wrong PIN
    r = client.post(f"/api/orders/{order['id']}/items/{latte['id']}/void",
                    json={"kind": "void", "reason": "spilled", "order_rev": rev, "manager_pin": "9999"}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 403 and r.json()["error"] == "invalid_manager_pin"
    # reason required
    r = client.post(f"/api/orders/{order['id']}/items/{latte['id']}/void",
                    json={"kind": "void", "reason": " ", "order_rev": rev, "manager_pin": MANAGER_PIN}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "reason_required"
    # cashier + manager PIN works; latte is voided
    r = client.post(f"/api/orders/{order['id']}/items/{latte['id']}/void",
                    json={"kind": "void", "reason": "spilled", "order_rev": rev, "manager_pin": MANAGER_PIN}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200, r.text
    cur = r.json()["order"]
    assert r.json()["approved_by"] == "Manager"
    latte_now = next(i for i in cur["items"] if i["id"] == latte["id"])
    assert latte_now["status"] == "voided" and latte_now["void_kind"] == "void" and latte_now["line_total_centavos"] == 0
    assert "Manager" in latte_now["voided_by"] and "Cashier" in latte_now["voided_by"]
    assert cur["subtotal_centavos"] == 22000  # only Banana Bread x2 (11000 each)
    # voided item vanishes from KDS
    kds_before = api.state()["tickets"]
    assert sum(1 for t in kds_before for i in t["items"] if i["id"] == latte["id"]) == 0

    # comp: a manager session approves without PIN; item stays on KDS, price becomes 0
    r = client.post(f"/api/orders/{order['id']}/items/{banana['id']}/void",
                    json={"kind": "comp", "reason": "burnt", "order_rev": cur["rev"]}, headers=api.headers(MANAGER_PIN))
    assert r.status_code == 200, r.text
    cur = r.json()["order"]
    banana_now = next(i for i in cur["items"] if i["id"] == banana["id"])
    assert banana_now["comped"] is True and banana_now["status"] == "fired" and banana_now["void_kind"] == "comp"
    assert banana_now["line_total_centavos"] == 0 and cur["subtotal_centavos"] == 0 and cur["total_centavos"] == 0
    kds = api.state()["tickets"]
    assert any(i["id"] == banana["id"] and i["comped"] for t in kds for i in t["items"])

    # void log is written
    entries = client.get("/api/audit", headers=api.headers(ADMIN_PIN)).json()["entries"]
    actions = [e["action"] for e in entries]
    assert "item_voided" in actions and "item_comped" in actions
    void_entry = next(e for e in entries if e["action"] == "item_voided")
    assert void_entry["detail"]["value_centavos"] == 19000 and void_entry["detail"]["approved_by"] == "Manager"


def test_kds_ready_and_served_flow(client, api):
    order = api.open_order("T3")
    api.latte(order["id"], 1)
    fired = api.fire(order["id"])
    item = fired["order"]["items"][0]
    ticket = fired["tickets"][0]
    # barista device / staff can mark ready
    r = client.post(f"/api/orders/{order['id']}/items/{item['id']}/status", json={"status": "ready"}, headers=api.headers(BARISTA_PIN))
    assert r.status_code == 200 and r.json()["order"]["items"][0]["status"] == "ready"
    assert api.state()["tickets"][0]["state"] == "ready"
    # ready -> ready is an invalid transition
    r = client.post(f"/api/tickets/{ticket['id']}/status", json={"status": "ready"}, headers=api.headers(BARISTA_PIN))
    assert r.status_code == 409
    # mark the whole ticket served
    r = client.post(f"/api/tickets/{ticket['id']}/status", json={"status": "served"}, headers=api.headers(BARISTA_PIN))
    assert r.status_code == 200 and r.json()["order"]["items"][0]["status"] == "served"
    assert api.state()["tickets"] == []  # ticket leaves the KDS once served
    # pending items cannot be marked ready
    res = api.add(order["id"], "Ensaymada", 1)
    p = res["order"]["items"][-1]
    r = client.post(f"/api/orders/{order['id']}/items/{p['id']}/status", json={"status": "ready"}, headers=api.headers(BARISTA_PIN))
    assert r.status_code == 409 and r.json()["error"] == "invalid_transition"


def test_a_paired_kds_device_can_update_tickets_without_staff_login(client, api):
    admin = api.headers(ADMIN_PIN)
    pending = client.post("/api/devices/pairing-code", json={"name": "Bar-Screen", "kind": "kds"}, headers=admin).json()
    kds_token = client.post("/api/devices/pair", json={"code": pending["pairing_code"]}).json()["device_token"]
    order = api.open_order("T3")
    api.add(order["id"], "Butter Croissant", 1)
    fired = api.fire(order["id"])
    ticket = fired["tickets"][0]
    r = client.post(f"/api/tickets/{ticket['id']}/status", json={"status": "ready"}, headers={"X-Device-Token": kds_token})
    assert r.status_code == 200
    # but a KDS device can never open orders or checkout
    assert client.post("/api/orders", json={"type": "takeaway"}, headers={"X-Device-Token": kds_token}).status_code == 403
    # a tablet device (not kds) without staff login cannot update tickets either
    pending2 = client.post("/api/devices/pairing-code", json={"name": "Tablet-9"}, headers=admin).json()
    tab_token = client.post("/api/devices/pair", json={"code": pending2["pairing_code"]}).json()["device_token"]
    assert client.post(f"/api/tickets/{ticket['id']}/status", json={"status": "served"}, headers={"X-Device-Token": tab_token}).status_code == 403


def test_ticket_reprint_creates_new_print_job(client, api):
    order = api.open_order("T3")
    api.add(order["id"], "Ensaymada", 1)
    fired = api.fire(order["id"])
    ticket = fired["tickets"][0]
    r = client.post(f"/api/tickets/{ticket['id']}/reprint", headers=api.headers(BARISTA_PIN))
    assert r.status_code == 200
    assert r.json()["print_job"]["kind"] == "ticket" and r.json()["print_job"]["payload_text"] == ticket["text"]
    jobs = client.get("/api/print/jobs", headers=api.headers()).json()["jobs"]
    assert len([j for j in jobs if j["ticket_id"] == ticket["id"]]) == 2


def test_request_bill_and_print(client, api):
    order = api.open_order("T3", guests=2)
    api.latte(order["id"], 1)
    r = client.post(f"/api/orders/{order['id']}/bill", headers=api.headers(SERVER_PIN))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order"]["status"] == "bill_requested"
    assert "CUSTOMER BILL" in body["bill_text"] and "TOTAL" in body["bill_text"] and "Latte" in body["bill_text"]
    assert "OFFICIAL RECEIPT" not in body["bill_text"].upper()  # a bill, not a receipt
    assert body["print_job"]["kind"] == "bill" and body["print_job"]["status"] == "pending"
    t3 = next(x for x in api.state()["tables"] if x["name"] == "T3")
    assert t3["state"] == "bill_requested"
    # items can still be added after the bill is printed
    res = api.add(order["id"], "Ensaymada", 1)
    assert res["order"]["status"] == "bill_requested" and res["order"]["active_item_count"] == 2
    # empty orders cannot request a bill
    o2 = api.open_order("T4")
    r = client.post(f"/api/orders/{o2['id']}/bill", headers=api.headers(SERVER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "empty_order"


def test_transfer_between_tables(client, api):
    order = api.open_order("T3")
    api.latte(order["id"], 1)
    t5 = api.table("T5")
    cur = client.get(f"/api/orders/{order['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{order['id']}/transfer", json={"table_id": t5["id"], "order_rev": cur["rev"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200 and r.json()["order"]["table_name"] == "T5"
    state = api.state()
    assert next(t for t in state["tables"] if t["name"] == "T3")["state"] == "available"
    assert next(t for t in state["tables"] if t["name"] == "T5")["state"] == "occupied"
    # transferring to an occupied table is refused
    api.open_order("T6")
    t6 = api.table("T6")
    cur = client.get(f"/api/orders/{order['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{order['id']}/transfer", json={"table_id": t6["id"], "order_rev": cur["rev"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "table_in_use"
    # takeaway bill can be moved onto a table
    take = client.post("/api/orders", json={"type": "takeaway"}, headers=api.headers(SERVER_PIN)).json()
    t1 = api.table("T1")
    r = client.post(f"/api/orders/{take['id']}/transfer", json={"table_id": t1["id"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200
    assert r.json()["order"]["type"] == "dine_in" and r.json()["order"]["table_name"] == "T1"


def test_merge_orders(client, api):
    src = api.open_order("T3")
    api.latte(src["id"], 1)  # 19000
    api.add(src["id"], "Ensaymada", 1)  # 9500
    tgt = api.open_order("T5")
    api.add(tgt["id"], "Butter Croissant", 1)  # 12000
    src_now = client.get(f"/api/orders/{src['id']}", headers=api.headers()).json()
    tgt_now = client.get(f"/api/orders/{tgt['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{src['id']}/merge",
                    json={"target_order_id": tgt["id"], "order_rev": src_now["rev"], "target_rev": tgt_now["rev"]},
                    headers=api.headers(SERVER_PIN))
    assert r.status_code == 200, r.text
    target = r.json()["order"]
    assert sorted(i["name"] for i in target["items"]) == ["Butter Croissant", "Ensaymada", "Latte"]
    assert target["subtotal_centavos"] == 12000 + 19000 + 9500
    merged = r.json()["merged_order"]
    assert merged["status"] == "merged" and merged["total_centavos"] == 0 and merged["items"] == []
    state = api.state()
    assert next(t for t in state["tables"] if t["name"] == "T3")["state"] == "available"
    assert next(t for t in state["tables"] if t["name"] == "T5")["state"] == "occupied"
    # cannot merge a bill with a payment recorded
    pay = client.post(f"/api/orders/{target['id']}/payments", json={"method": "cash", "amount_centavos": 1000, "order_rev": target["rev"]}, headers=api.headers(CASHIER_PIN))
    assert pay.status_code == 200, pay.text
    other = api.open_order("T6")
    r = client.post(f"/api/orders/{other['id']}/merge", json={"target_order_id": target["id"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200  # source has no payment, target may
    assert r.json()["order"]["paid_centavos"] == 1000 and r.json()["order"]["balance_centavos"] == r.json()["order"]["total_centavos"] - 1000
    # a bill that already has a payment recorded cannot itself be merged away
    fresh = api.open_order("W1")
    cur = client.get(f"/api/orders/{target['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{target['id']}/merge", json={"target_order_id": fresh["id"], "order_rev": cur["rev"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "has_payments"


def test_split_by_item_and_by_seat(client, api):
    order = api.open_order("T3")
    api.latte(order["id"], 1)  # 19000
    res = api.add(order["id"], "Ensaymada", 2)  # 19000
    items = res["order"]["items"]
    ensaymada = items[1]
    rev = res["order"]["rev"]
    # cannot split off every item
    r = client.post(f"/api/orders/{order['id']}/split", json={"item_ids": [i["id"] for i in items], "order_rev": rev}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 422 and r.json()["error"] == "split_all_items"
    # split the ensaymadas to a new takeaway bill
    r = client.post(f"/api/orders/{order['id']}/split", json={"item_ids": [ensaymada["id"]], "order_rev": rev}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200, r.text
    source = r.json()["order"]
    new = r.json()["new_order"]
    assert source["subtotal_centavos"] == 19000 and [i["name"] for i in source["items"]] == ["Latte"]
    assert new["type"] == "takeaway" and new["subtotal_centavos"] == 19000 and [i["name"] for i in new["items"]] == ["Ensaymada"]
    assert new["items"][0]["status"] == "pending"
    # split by seat onto another table
    cur = client.get(f"/api/orders/{source['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{source['id']}/items", json={"items": [
        {"product_id": api.product("Banana Bread")["id"], "qty": 1, "seat": 2},
        {"product_id": api.product("Cheese Roll")["id"], "qty": 1, "seat": 2},
    ], "order_rev": cur["rev"]}, headers=api.headers(SERVER_PIN))
    cur = r.json()["order"]
    t7 = api.table("W1")
    r = client.post(f"/api/orders/{source['id']}/split", json={"seats": [2], "target_table_id": t7["id"], "order_rev": cur["rev"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200, r.text
    new2 = r.json()["new_order"]
    assert new2["table_name"] == "W1" and new2["type"] == "dine_in"
    assert sorted(i["name"] for i in new2["items"]) == ["Banana Bread", "Cheese Roll"]
    assert [i["name"] for i in r.json()["order"]["items"]] == ["Latte"]
    assert next(t for t in api.state()["tables"] if t["name"] == "W1")["state"] == "occupied"
    # splitting onto an occupied table is refused
    t8 = api.table("W2")
    o8 = api.open_order("W2")
    cur = client.get(f"/api/orders/{source['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{source['id']}/items", json={"items": [{"product_id": api.product("Ensaymada")["id"], "qty": 1}]}, headers=api.headers(SERVER_PIN))
    cur = r.json()["order"]
    r = client.post(f"/api/orders/{source['id']}/split", json={"item_ids": [cur["items"][-1]["id"]], "target_table_id": t8["id"], "order_rev": cur["rev"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "table_in_use"
    # split is blocked once a payment exists on the bill being split
    cur = client.get(f"/api/orders/{source['id']}", headers=api.headers()).json()
    pay = client.post(f"/api/orders/{source['id']}/payments", json={"method": "cash", "amount_centavos": 500, "order_rev": cur["rev"]}, headers=api.headers(CASHIER_PIN))
    assert pay.status_code == 200, pay.text
    r = client.post(f"/api/orders/{source['id']}/split", json={"seats": [1], "order_rev": pay.json()["order"]["rev"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "has_payments"


def test_void_whole_order_requires_manager_and_frees_table(client, api):
    order = api.open_order("T4")
    api.latte(order["id"], 1)
    r = client.post(f"/api/orders/{order['id']}/void", json={"reason": "walked out"}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 403 and r.json()["error"] == "manager_pin_required"
    r = client.post(f"/api/orders/{order['id']}/void", json={"reason": "walked out", "manager_pin": ADMIN_PIN}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200 and r.json()["order"]["status"] == "voided"
    assert api.state()["orders"] == []
    t4 = next(t for t in api.state()["tables"] if t["name"] == "T4")
    assert t4["state"] == "available"
    # table can be reused immediately
    r = client.post("/api/orders", json={"table_id": t4["id"]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200
    # closed bills cannot be changed
    r = client.post(f"/api/orders/{order['id']}/items", json={"items": [{"product_id": api.product("Ensaymada")["id"], "qty": 1}]}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "order_closed"


def test_action_id_makes_retries_idempotent(client, api):
    order = api.open_order("T3")
    prod = api.product("Ensaymada")
    payload = {"items": [{"product_id": prod["id"], "qty": 2}], "action_id": "act-001", "order_rev": order["rev"]}
    r1 = client.post(f"/api/orders/{order['id']}/items", json=payload, headers=api.headers(SERVER_PIN))
    assert r1.status_code == 200 and r1.json()["order"]["active_item_count"] == 1
    # tablet reconnects and replays the same queued action
    r2 = client.post(f"/api/orders/{order['id']}/items", json=payload, headers=api.headers(SERVER_PIN))
    assert r2.status_code == 200
    assert r2.json()["_replayed"] is True
    assert r2.json()["order"]["active_item_count"] == 1  # not added twice
    assert r2.json()["order"]["rev"] == r1.json()["order"]["rev"]
    # a failed action is NOT recorded, so it can be retried
    bad = {"items": [{"product_id": api.product("Latte")["id"], "qty": 1, "modifier_ids": []}], "action_id": "act-002"}
    assert client.post(f"/api/orders/{order['id']}/items", json=bad, headers=api.headers(SERVER_PIN)).status_code == 422
    fixed = {**bad, "items": [{"product_id": api.product("Ensaymada")["id"], "qty": 1}]}
    r = client.post(f"/api/orders/{order['id']}/items", json=fixed, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200 and "_replayed" not in r.json()
    assert r.json()["order"]["active_item_count"] == 2
    # same action_id on a state-changing action (fire) is also replayed safely
    cur = r.json()["order"]
    fire_payload = {"order_rev": cur["rev"], "action_id": "act-fire-1"}
    f1 = client.post(f"/api/orders/{order['id']}/fire", json=fire_payload, headers=api.headers(SERVER_PIN))
    f2 = client.post(f"/api/orders/{order['id']}/fire", json=fire_payload, headers=api.headers(SERVER_PIN))
    assert f1.status_code == 200 and f2.status_code == 200
    assert f2.json()["_replayed"] is True and len(f2.json()["tickets"]) == 1
    assert len(api.state()["tickets"]) == 1
