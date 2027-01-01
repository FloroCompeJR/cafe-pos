from __future__ import annotations

from conftest import BARISTA_PIN, CASHIER_PIN, MANAGER_PIN, SERVER_PIN


def test_cash_checkout_with_change_frees_table_and_prints_receipt(client, api):
    order = api.open_order("T3", guests=2)
    res = api.latte(order["id"], 2)  # 19000 x 2 = 38000
    rev = res["order"]["rev"]
    # tendered 500.00 for a 380.00 bill -> 120.00 change
    r = client.post(
        f"/api/orders/{order['id']}/checkout",
        json={"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 38000, "tendered_centavos": 50000}]},
        headers=api.headers(CASHIER_PIN),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    closed = body["order"]
    assert closed["status"] == "closed" and closed["closed_by"] == "Cashier"
    assert closed["receipt_no"].startswith("R-") and closed["receipt_no"].endswith("-0001")
    assert closed["change_centavos"] == 12000 and closed["paid_centavos"] == 38000
    assert closed["payments"][0]["change_centavos"] == 12000 and closed["payments"][0]["tendered_centavos"] == 50000
    assert body["change_centavos"] == 12000
    receipt = body["receipt_text"]
    assert "OFFICIAL RECEIPT" in receipt and "Latte" in receipt and "TOTAL" in receipt and "PHP 380.00" in receipt
    assert "Change" in receipt and "PHP 120.00" in receipt and "Thank you for visiting" in receipt
    assert "T3" in receipt and closed["receipt_no"] in receipt
    job = body["print_job"]
    assert job["kind"] == "receipt" and job["payload_text"] == receipt and job["status"] == "pending"

    state = api.state()
    assert all(o["id"] != order["id"] for o in state["orders"])
    t3 = next(t for t in state["tables"] if t["name"] == "T3")
    assert t3["state"] == "available" and t3["order_id"] is None
    # receipt can be fetched later
    r = client.get(f"/api/orders/{order['id']}/receipt", headers=api.headers())
    assert r.status_code == 200 and r.json()["receipt_text"] == receipt
    # a closed bill rejects further changes and payments
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"payments": []}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 409 and r.json()["error"] == "order_closed"
    # table can be opened again for a new bill
    r = client.post("/api/orders", json={"table_id": t3["id"]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200 and r.json()["order_no"].endswith("-002")


def test_payment_validation_errors(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Ensaymada", 2)  # 19000
    rev = res["order"]["rev"]
    url = f"/api/orders/{order['id']}/checkout"
    h = api.headers(CASHIER_PIN)
    # wrong total
    r = client.post(url, json={"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 10000, "tendered_centavos": 10000}]}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "payment_mismatch" and r.json()["remaining_centavos"] == 19000
    # cash tendered below amount
    r = client.post(url, json={"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 19000, "tendered_centavos": 15000}]}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "cash_short"
    # invalid method / zero amount
    assert client.post(url, json={"order_rev": rev, "payments": [{"method": "bitcoin", "amount_centavos": 19000}]}, headers=h).status_code == 422
    assert client.post(url, json={"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 0}]}, headers=h).status_code == 422
    # stale rev -> conflict with current bill so the tablet can refresh
    r = client.post(url, json={"order_rev": 1, "payments": [{"method": "cash", "amount_centavos": 19000}]}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "conflict" and r.json()["order"]["rev"] == rev
    # nothing was recorded by any failed attempt
    cur = client.get(f"/api/orders/{order['id']}", headers=h).json()
    assert cur["status"] == "open" and cur["payments"] == [] and cur["paid_centavos"] == 0

    # role guards: server and barista cannot take payment; nor can a device alone
    payload = {"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 19000}]}
    assert client.post(url, json=payload, headers=api.headers(SERVER_PIN)).status_code == 403
    assert client.post(url, json=payload, headers=api.headers(BARISTA_PIN)).status_code == 403
    assert client.post(url, json=payload, headers={"X-Device-Token": api.device_token}).status_code == 403
    # empty order cannot be checked out
    empty = api.open_order("T4")
    r = client.post(f"/api/orders/{empty['id']}/checkout", json={"payments": []}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "empty_order"


def test_split_payment_methods(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Pesto Pasta", 2)  # 48000
    rev = res["order"]["rev"]
    r = client.post(
        f"/api/orders/{order['id']}/checkout",
        json={"order_rev": rev, "payments": [
            {"method": "cash", "amount_centavos": 20000, "tendered_centavos": 20000},
            {"method": "gcash", "amount_centavos": 18000, "reference": "GC-778812"},
            {"method": "card", "amount_centavos": 10000, "reference": "**** 4242"},
        ]},
        headers=api.headers(CASHIER_PIN),
    )
    assert r.status_code == 200, r.text
    o = r.json()["order"]
    assert [p["method"] for p in o["payments"]] == ["cash", "gcash", "card"]
    assert o["paid_centavos"] == 48000 and o["balance_centavos"] == 0
    assert "GCash [GC-778812]" in r.json()["receipt_text"] and "Card [**** 4242]" in r.json()["receipt_text"]


def test_partial_payments_then_completion(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Club Sandwich", 2)  # 44000
    rev = res["order"]["rev"]
    h = api.headers(CASHIER_PIN)
    # partial cash payment 200.00
    r = client.post(f"/api/orders/{order['id']}/payments", json={"method": "cash", "amount_centavos": 20000, "tendered_centavos": 20000, "order_rev": rev}, headers=h)
    assert r.status_code == 200, r.text
    o = r.json()["order"]
    assert o["paid_centavos"] == 20000 and o["balance_centavos"] == 24000 and o["status"] == "open"
    # paying more than the remaining balance is rejected
    r = client.post(f"/api/orders/{order['id']}/payments", json={"method": "cash", "amount_centavos": 24001, "order_rev": o["rev"]}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "amount_exceeds_balance"
    # checkout asking for the full 440 again is wrong: only the 240 balance is due
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"order_rev": o["rev"], "payments": [{"method": "cash", "amount_centavos": 44000}]}, headers=h)
    assert r.status_code == 422 and r.json()["remaining_centavos"] == 24000
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"order_rev": o["rev"], "payments": [{"method": "gcash", "amount_centavos": 24000, "reference": "GC-1"}]}, headers=h)
    assert r.status_code == 200, r.text
    o = r.json()["order"]
    assert len(o["payments"]) == 2 and o["paid_centavos"] == 44000 and o["status"] == "closed"


def test_zero_total_bill_closes_without_payment(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Ensaymada", 1)  # 9500
    h = api.headers(CASHIER_PIN)
    r = client.post(f"/api/orders/{order['id']}/discount", json={"type": "percent", "value": 100, "reason": "On the house"}, headers=h)
    assert r.json()["order"]["total_centavos"] == 0 and r.json()["order"]["discount_centavos"] == 9500
    rev = r.json()["order"]["rev"]
    # sending money for a zero bill is refused
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"order_rev": rev, "payments": [{"method": "cash", "amount_centavos": 100}]}, headers=h)
    assert r.status_code == 422
    # closing with no payments succeeds
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"order_rev": rev, "payments": []}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order"]["status"] == "closed" and body["order"]["total_centavos"] == 0 and body["change_centavos"] == 0
    assert "Discount (100%)" in body["receipt_text"] and "PHP 95.00" in body["receipt_text"]
    # partial payment endpoint refuses zero bills
    o2 = api.open_order("T4")
    res = api.add(o2["id"], "Ensaymada", 1)
    client.post(f"/api/orders/{o2['id']}/discount", json={"type": "amount", "value": 9500}, headers=h)
    r = client.post(f"/api/orders/{o2['id']}/payments", json={"method": "cash", "amount_centavos": 100}, headers=h)
    assert r.status_code == 422 and r.json()["error"] == "nothing_to_pay"


def test_comped_bill_can_be_closed(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Ensaymada", 1)
    item = res["order"]["items"][0]
    r = client.post(f"/api/orders/{order['id']}/items/{item['id']}/void",
                    json={"kind": "comp", "reason": "staff meal", "order_rev": res["order"]["rev"]}, headers=api.headers(MANAGER_PIN))
    assert r.status_code == 200 and r.json()["order"]["total_centavos"] == 0 and r.json()["order"]["subtotal_centavos"] == 0
    r = client.post(f"/api/orders/{order['id']}/checkout", json={"payments": [], "order_rev": r.json()["order"]["rev"]}, headers=api.headers(CASHIER_PIN))
    assert r.status_code == 200 and "COMP" in r.json()["receipt_text"] and "PHP 0.00" in r.json()["receipt_text"]


def test_checkout_replay_with_action_id_does_not_double_charge(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Ensaymada", 1)
    payload = {"order_rev": res["order"]["rev"], "action_id": "pay-1", "payments": [{"method": "cash", "amount_centavos": 9500, "tendered_centavos": 10000}]}
    r1 = client.post(f"/api/orders/{order['id']}/checkout", json=payload, headers=api.headers(CASHIER_PIN))
    assert r1.status_code == 200
    r2 = client.post(f"/api/orders/{order['id']}/checkout", json=payload, headers=api.headers(CASHIER_PIN))
    assert r2.status_code == 200 and r2.json()["_replayed"] is True
    assert r2.json()["order"]["receipt_no"] == r1.json()["order"]["receipt_no"]
    jobs = client.get("/api/print/jobs", headers=api.headers()).json()["jobs"]
    assert len([j for j in jobs if j["kind"] == "receipt"]) == 1
