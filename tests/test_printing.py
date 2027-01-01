from __future__ import annotations

import socket
import threading

from conftest import ADMIN_PIN, CASHIER_PIN, MANAGER_PIN

from server.services import printing


def test_escpos_encoding_and_cut():
    data = printing.to_escpos("Hello ₱100\nLine 2", cut=True, open_drawer=True)
    assert data.startswith(b"\x1b@")
    assert b"Hello PHP 100" in data
    assert b"\x1d\x56\x42\x00" in data
    assert b"\x1b\x70\x00\x19\xfa" in data
    assert printing.to_escpos("x", cut=False) == b"\x1b@x"


def test_wrap_and_center_helpers():
    assert printing.wrap_line("short", 40) == ["short"]
    lines = printing.wrap_line("one two three four five six seven eight", 12)
    assert all(len(line) <= 12 for line in lines) and " ".join(lines) == "one two three four five six seven eight"
    assert printing.center("TOTAL", 9) == "  TOTAL  "
    assert len(printing.two_col("Left", "Right", 20)) == 20
    assert printing.two_col("Left", "Right", 20).endswith("Right")
    assert printing.wrap_line("x" * 30, 10) == ["x" * 10, "x" * 10, "x" * 10]


def test_browser_printer_jobs_stay_pending_until_acknowledged(client, api):
    order = api.open_order("T3")
    res = api.add(order["id"], "Ensaymada", 1)
    bill = client.post(f"/api/orders/{order['id']}/bill", headers=api.headers(CASHIER_PIN)).json()
    job = bill["print_job"]
    assert job["status"] == "pending" and job["kind"] == "bill" and job["station"] == "receipt"
    pending = client.get("/api/print/jobs", params={"status": "pending"}, headers=api.headers()).json()["jobs"]
    assert [j["id"] for j in pending] == [job["id"]]
    # the main POS fetches the job, prints it, then acknowledges
    full = client.get(f"/api/print/jobs/{job['id']}", headers=api.headers()).json()
    assert "CUSTOMER BILL" in full["payload_text"]
    r = client.post(f"/api/print/jobs/{job['id']}", json={"status": "printed"}, headers=api.headers())
    assert r.status_code == 200 and r.json()["status"] == "printed" and r.json()["printed_at"]
    assert client.get("/api/print/jobs", params={"status": "pending"}, headers=api.headers()).json()["jobs"] == []
    # failed jobs record the error
    r = client.post(f"/api/print/jobs/{job['id']}", json={"status": "failed", "error": "paper out"}, headers=api.headers())
    assert r.json()["status"] == "failed" and r.json()["error"] == "paper out"
    assert client.post(f"/api/print/jobs/{job['id']}", json={"status": "weird"}, headers=api.headers()).status_code == 422
    assert client.get("/api/print/jobs/9999", headers=api.headers()).status_code == 404
    # print-job APIs need the main POS device or a manager, not a random tablet
    pending2 = client.post("/api/devices/pairing-code", json={}, headers=api.headers(ADMIN_PIN)).json()
    tab = client.post("/api/devices/pair", json={"code": pending2["pairing_code"]}).json()["device_token"]
    assert client.get("/api/print/jobs", headers={"X-Device-Token": tab}).status_code == 403
    # a tablet staff session cannot ack either (only main POS device + manager/admin)
    r = client.get("/api/print/jobs", headers={"X-Device-Token": tab, "X-Staff-Token": api.staff_token(CASHIER_PIN)})
    assert r.status_code == 403


class FakePrinter:
    """Minimal TCP listener that behaves like a port-9100 thermal printer."""

    def __init__(self):
        self.received = b""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        self.sock.settimeout(0.3)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    self.received += chunk

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass


def test_network_printer_receives_escpos_automatically(client, api):
    printer = FakePrinter()
    try:
        admin = api.headers(ADMIN_PIN)
        cur = client.get("/api/admin/settings", headers=admin).json()
        printers = {k: dict(v) for k, v in cur["printers"].items()}
        printers["receipt"].update({"mode": "network", "host": "127.0.0.1", "port": printer.port})
        r = client.put("/api/admin/settings", json={"printers": printers}, headers=admin)
        assert r.status_code == 200, r.text
        order = api.open_order("T3")
        api.add(order["id"], "Ensaymada", 1)
        out = api.pay_and_close(order["id"])
        job = out["print_job"]
        assert job["status"] == "printed" and job["printed_at"]
        assert printer.received.startswith(b"\x1b@") and b"OFFICIAL RECEIPT" in printer.received and b"\x1d\x56" in printer.received
        # nothing pending for the browser now
        assert client.get("/api/print/jobs", params={"status": "pending"}, headers=admin).json()["jobs"] == []
    finally:
        printer.close()


def test_unreachable_network_printer_marks_job_failed(client, api):
    # reserve a free port then close it so the connection is refused quickly
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    dead_port = s.getsockname()[1]
    s.close()
    admin = api.headers(ADMIN_PIN)
    cur = client.get("/api/admin/settings", headers=admin).json()
    printers = {k: dict(v) for k, v in cur["printers"].items()}
    printers["bar"].update({"mode": "network", "host": "127.0.0.1", "port": dead_port})
    assert client.put("/api/admin/settings", json={"printers": printers}, headers=admin).status_code == 200
    order = api.open_order("T3")
    api.add(order["id"], "Ensaymada", 1)
    fired = api.fire(order["id"])
    assert fired["tickets"][0]["print_status"] == "failed"
    assert "error" in fired["tickets"][0]["print_error"].lower() or fired["tickets"][0]["print_error"]
    jobs = client.get("/api/print/jobs", headers=admin).json()["jobs"]
    failed = next(j for j in jobs if j["kind"] == "ticket")
    assert failed["status"] == "failed" and failed["error"]
    # the ticket itself was still created and appears on the KDS
    assert len(api.state()["tickets"]) == 1


def test_printer_settings_validation_and_test_print(client, api):
    admin = api.headers(ADMIN_PIN)
    cur = client.get("/api/admin/settings", headers=admin).json()
    printers = {k: dict(v) for k, v in cur["printers"].items()}
    # network mode without a host is rejected
    bad = {**printers, "bar": {**printers["bar"], "mode": "network", "host": ""}}
    r = client.put("/api/admin/settings", json={"printers": bad}, headers=admin)
    assert r.status_code == 422
    bad = {**printers, "receipt": {**printers["receipt"], "width": 999}}
    assert client.put("/api/admin/settings", json={"printers": bad}, headers=admin).status_code == 422
    bad = {**printers, "receipt": {**printers["receipt"], "mode": "carrier-pigeon"}}
    assert client.put("/api/admin/settings", json={"printers": bad}, headers=admin).status_code == 422
    # test print in browser mode creates a pending job for that station
    r = client.post("/api/print/test", json={"station": "bar"}, headers=admin)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["kind"] == "ticket" and job["station"] == "bar" and "BAR TICKET PRINTER TEST" in job["payload_text"]
    assert job["status"] == "pending"
    assert client.post("/api/print/test", json={"station": "nope"}, headers=admin).status_code == 422
    # a cashier on a paired tablet (not the main POS) cannot print test pages
    tp = client.post("/api/devices/pairing-code", json={}, headers=admin).json()
    tab_token = client.post("/api/devices/pair", json={"code": tp["pairing_code"]}).json()["device_token"]
    r = client.post("/api/print/test", json={"station": "bar"}, headers={"X-Device-Token": tab_token, "X-Staff-Token": api.staff_token(CASHIER_PIN)})
    assert r.status_code == 403


def test_ticket_width_follows_printer_config(client, api):
    admin = api.headers(ADMIN_PIN)
    cur = client.get("/api/admin/settings", headers=admin).json()
    printers = {k: dict(v) for k, v in cur["printers"].items()}
    printers["kitchen"].update({"mode": "browser", "width": 32})
    assert client.put("/api/admin/settings", json={"printers": printers}, headers=admin).status_code == 200
    order = api.open_order("T3")
    sandwich = api.product("Club Sandwich")
    client.post(f"/api/orders/{order['id']}/items", json={"items": [{"product_id": sandwich["id"], "qty": 1}]}, headers=api.headers(CASHIER_PIN))
    fired = api.fire(order["id"])
    kitchen = next(t for t in fired["tickets"] if t["station"] == "kitchen")
    assert all(len(line) <= 32 for line in kitchen["text"].splitlines())
    # receipt width change shows up in the next receipt
    printers["receipt"].update({"mode": "browser", "width": 32})
    client.put("/api/admin/settings", json={"printers": printers}, headers=admin)
    out = api.pay_and_close(order["id"])
    assert all(len(line) <= 32 for line in out["receipt_text"].splitlines())
