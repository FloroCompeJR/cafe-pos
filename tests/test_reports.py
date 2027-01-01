from __future__ import annotations

import csv
import io
import json

from conftest import CASHIER_PIN, MANAGER_PIN, SERVER_PIN


def _seed_sales(client, api):
    # Bill 1: dine-in T3 -> Latte x2 with extra vanilla syrup, paid cash with change
    o1 = api.open_order("T3", guests=2)
    latte = api.product("Latte")
    mods = api.mod_ids(latte, size="Medium", temperature="Iced", sweetness="Regular", syrups="Vanilla")
    client.post(f"/api/orders/{o1['id']}/items", json={"items": [
        {"product_id": latte["id"], "qty": 2, "modifier_ids": mods, "seat": 1},
    ]}, headers=api.headers(SERVER_PIN))
    cur = client.get(f"/api/orders/{o1['id']}", headers=api.headers()).json()
    # 215.00 x 2 = 430.00 ; 10% discount -> 43.00 ; total 387.00 ; pay 400.00 cash -> 13.00 change
    client.post(f"/api/orders/{o1['id']}/discount", json={"type": "percent", "value": 10, "reason": "Regular"}, headers=api.headers(CASHIER_PIN))
    cur = client.get(f"/api/orders/{o1['id']}", headers=api.headers()).json()
    api.pay_and_close(o1["id"], tendered=40000)
    # Bill 2: takeaway -> 2 Butter Croissant (240.00) split cash 100 + gcash 140
    o2 = client.post("/api/orders", json={"type": "takeaway"}, headers=api.headers(SERVER_PIN)).json()
    croissant = api.product("Butter Croissant")
    client.post(f"/api/orders/{o2['id']}/items", json={"items": [{"product_id": croissant["id"], "qty": 2}]}, headers=api.headers(SERVER_PIN))
    cur = client.get(f"/api/orders/{o2['id']}", headers=api.headers()).json()
    r = client.post(f"/api/orders/{o2['id']}/checkout", json={"order_rev": cur["rev"], "payments": [
        {"method": "cash", "amount_centavos": 10000, "tendered_centavos": 10000},
        {"method": "gcash", "amount_centavos": 14000, "reference": "GC-555"},
    ]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200, r.text
    # Bill 3: open order with a void + comp + an item still pending (not counted in sales)
    o3 = api.open_order("T5")
    bb = api.product("Banana Bread")
    client.post(f"/api/orders/{o3['id']}/items", json={"items": [
        {"product_id": bb["id"], "qty": 2}, {"product_id": api.product("Ensaymada")["id"], "qty": 1},
        {"product_id": api.product("Cheese Roll")["id"], "qty": 1},
    ]}, headers=api.headers(SERVER_PIN))
    cur = client.get(f"/api/orders/{o3['id']}", headers=api.headers()).json()
    fired = api.fire(o3["id"])
    ens = next(i for i in fired["order"]["items"] if i["name"] == "Ensaymada")
    cheese = next(i for i in fired["order"]["items"] if i["name"] == "Cheese Roll")
    r = client.post(f"/api/orders/{o3['id']}/items/{ens['id']}/void", json={
        "kind": "void", "reason": "dropped", "order_rev": fired["order"]["rev"], "manager_pin": MANAGER_PIN}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/orders/{o3['id']}/items/{cheese['id']}/void", json={
        "kind": "comp", "reason": "manager treat", "order_rev": r.json()["order"]["rev"], "manager_pin": MANAGER_PIN}, headers=api.headers(SERVER_PIN))
    assert r.status_code == 200, r.text
    return o1, o2, o3


def test_x_report_totals_breakdowns_and_void_log(client, api):
    o1, o2, o3 = _seed_sales(client, api)
    h = api.headers(MANAGER_PIN)
    rep = client.get("/api/reports/x", headers=h).json()
    s = rep["summary"]
    assert s["orders_count"] == 2
    assert s["guests"] == 3  # dine-in 2 guests + takeaway default 1
    assert s["gross_sales_centavos"] == 43000 + 24000
    assert s["discounts_centavos"] == 4300
    assert s["service_charge_centavos"] == 0
    # inclusive VAT: 38700*12/112 = 4146.43 -> 4146 ; 24000*12/112 = 2571.43 -> 2571
    assert s["tax_centavos"] == 4146 + 2571
    assert s["net_sales_centavos"] == 38700 + 24000
    assert s["avg_ticket_centavos"] == (38700 + 24000) // 2
    assert s["collected_centavos"] == 62700
    assert s["void_items_count"] == 1 and s["void_items_value_centavos"] == 9500
    assert s["comp_items_count"] == 1 and s["comp_items_value_centavos"] == 9000
    assert s["change_centavos"] == 1300

    pays = {p["method"]: p for p in rep["payments"]}
    assert pays["cash"]["amount_centavos"] == 10000 + 38700 and pays["cash"]["count"] == 2
    assert pays["gcash"]["amount_centavos"] == 14000 and pays["gcash"]["count"] == 1
    assert pays["card"]["amount_centavos"] == 0

    top = {t["name"]: t for t in rep["top_items"]}
    assert top["Latte"]["qty"] == 2 and top["Latte"]["sales_centavos"] == 43000 and top["Latte"]["orders"] == 1
    assert top["Butter Croissant"]["qty"] == 2
    # voided and comped items of the open bill are not "sold"
    assert "Ensaymada" not in top and "Cheese Roll" not in top and "Banana Bread" not in top
    mods = {(m["group"], m["name"]): m for m in rep["top_modifiers"]}
    assert mods[("Syrups", "Vanilla")]["qty"] == 2 and mods[("Syrups", "Vanilla")]["revenue_centavos"] == 5000
    assert mods[("Size", "Medium (16oz)")]["qty"] == 2

    cats = {c["category"]: c for c in rep["categories"]}
    assert cats["Espresso"]["sales_centavos"] == 43000 and cats["Pastries"]["sales_centavos"] == 24000
    assert rep["order_types"]["dine_in"]["orders"] == 1 and rep["order_types"]["takeaway"]["sales_centavos"] == 24000
    hours = {h["hour"]: h for h in rep["sales_by_hour"] if h["orders"]}
    assert len(hours) == 1 and next(iter(hours.values()))["orders"] == 2
    assert rep["open_orders"]["count"] == 1 and rep["open_orders"]["total_centavos"] == 22000  # 2x Banana Bread 110.00

    actions = [v["action"] for v in rep["void_log"]]
    assert "item_voided" in actions and "item_comped" in actions
    void_row = next(v for v in rep["void_log"] if v["action"] == "item_voided")
    assert void_row["detail"]["reason"] == "dropped" and void_row["detail"]["approved_by"] == "Manager"
    assert any(d["detail"].get("reason") == "Regular" for d in rep["discount_log"])
    assert rep["archived"] is False


def test_z_report_archive_and_exports(client, api):
    _seed_sales(client, api)
    h = api.headers(MANAGER_PIN)
    day = client.get("/api/reports/x", headers=h).json()["date"]
    # cashier cannot archive or read reports
    assert client.get("/api/reports/x", headers=api.headers(CASHIER_PIN)).status_code == 403
    assert client.post("/api/reports/z", json={"date": day}, headers=api.headers(CASHIER_PIN)).status_code == 403
    # no Z yet
    assert client.get("/api/reports/z", params={"date": day}, headers=h).status_code == 404
    z = client.post("/api/reports/z", json={"date": day}, headers=h)
    assert z.status_code == 200, z.text
    data = z.json()
    assert data["archived"] is True and data["closed_by"] == "Manager" and data["summary"]["net_sales_centavos"] == 62700
    again = client.get("/api/reports/z", params={"date": day}, headers=h).json()
    assert again["closed_by"] == "Manager" and again["summary"]["orders_count"] == 2
    # after closing, the default X/report view returns the archived Z snapshot; ?live=1 forces a fresh reading
    arch = client.get("/api/reports/x", params={"date": day}, headers=h).json()
    assert arch["archived"] is True and arch["closed_by"] == "Manager" and arch["summary"]["net_sales_centavos"] == 62700
    live = client.get("/api/reports/x", params={"date": day, "live": 1}, headers=h).json()
    assert live["archived"] is False and live["summary"]["net_sales_centavos"] == 62700
    # z close is audited and appears in daily summaries
    days = client.get("/api/reports/daily", headers=h).json()["days"]
    today = next(d for d in days if d["date"] == day)
    assert today["orders"] == 2 and today["net_sales_centavos"] == 62700 and today["z_closed"] is True
    # future dates cannot be closed
    assert client.post("/api/reports/z", json={"date": "2999-01-01"}, headers=h).status_code == 422
    # sales list
    sales = client.get("/api/reports/sales", params={"date": day}, headers=h).json()["sales"]
    assert len(sales) == 2 and all(s["status"] == "closed" for s in sales)
    assert {s["payments_summary"].get("gcash", 0) for s in sales} == {0, 14000}

    # JSON export
    r = client.get("/api/reports/export", params={"date": day, "format": "json", "type": "z"}, headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    assert "attachment" in r.headers["content-disposition"]
    exp = r.json()
    assert exp["summary"]["net_sales_centavos"] == 62700 and len(exp["top_items"]) == 2
    # CSV exports
    r = client.get("/api/reports/export", params={"date": day, "format": "csv", "type": "sales"}, headers=h)
    assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 2
    by_type = {row["type"]: row for row in rows}
    assert by_type["dine_in"]["total"] == "387.00" and by_type["dine_in"]["discount"] == "43.00" and by_type["dine_in"]["change"] == "13.00"
    assert by_type["takeaway"]["gcash"] == "140.00" and by_type["takeaway"]["cash"] == "100.00"
    r = client.get("/api/reports/export", params={"date": day, "format": "csv", "type": "items"}, headers=h)
    rows = list(csv.DictReader(io.StringIO(r.text)))
    latte_rows = [row for row in rows if row["item"] == "Latte"]
    assert len(latte_rows) == 1 and latte_rows[0]["qty"] == "2" and latte_rows[0]["line_total"] == "430.00"
    assert "Vanilla" in latte_rows[0]["modifiers"]
    r = client.get("/api/reports/export", params={"date": day, "format": "csv", "type": "z"}, headers=h)
    assert r.status_code == 200 and "summary" in r.text
    # invalid format/date
    assert client.get("/api/reports/export", params={"format": "xml"}, headers=h).status_code == 422
    assert client.get("/api/reports/x", params={"date": "01/01/2027"}, headers=h).status_code == 422
    # audit log includes z reading
    entries = client.get("/api/audit", params={"date": day}, headers=h).json()["entries"]
    assert any(e["action"] == "z_reading" for e in entries)
