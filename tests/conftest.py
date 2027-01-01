from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.config import RuntimeConfig  # noqa: E402
from server.main import create_app  # noqa: E402

ADMIN_PIN = "1234"
MANAGER_PIN = "2468"
CASHIER_PIN = "1111"
BARISTA_PIN = "2222"
SERVER_PIN = "3333"


@pytest.fixture()
def app(tmp_path):
    cfg = RuntimeConfig(data_dir=tmp_path / "data", testing=True, discovery_enabled=False, seed_demo=True)
    return create_app(cfg)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


class Api:
    """Tiny helper around the TestClient with auth headers and order shortcuts."""

    def __init__(self, client: TestClient):
        self.c = client
        self.device_token = client.post("/api/devices/local").json()["device_token"]
        self._staff_tokens: dict[str, str] = {}

    def headers(self, pin: str | None = CASHIER_PIN) -> dict:
        h = {"X-Device-Token": self.device_token}
        if pin:
            h["X-Staff-Token"] = self.staff_token(pin)
        return h

    def staff_token(self, pin: str) -> str:
        if pin not in self._staff_tokens:
            r = self.c.post("/api/auth/login", json={"pin": pin})
            assert r.status_code == 200, r.text
            self._staff_tokens[pin] = r.json()["staff_token"]
        return self._staff_tokens[pin]

    def state(self) -> dict:
        r = self.c.get("/api/state", headers=self.headers())
        assert r.status_code == 200, r.text
        return r.json()

    def product(self, name: str, state: dict | None = None) -> dict:
        state = state or self.state()
        return next(p for p in state["products"] if p["name"] == name)

    def table(self, name: str, state: dict | None = None) -> dict:
        state = state or self.state()
        return next(t for t in state["tables"] if t["name"] == name)

    def mod_ids(self, product: dict, **choices) -> list[int]:
        """choices: group name (lower, spaces->_ removed) -> modifier name substring or list."""
        state = self.state()
        groups = {g["id"]: g for g in state["modifier_groups"]}
        out: list[int] = []
        for gid in product["modifier_group_ids"]:
            g = groups[gid]
            key = g["name"].lower().replace(" ", "_").replace("-", "_").replace("?", "")
            if key in choices:
                wanted = choices[key]
                wanted = wanted if isinstance(wanted, (list, tuple)) else [wanted]
                for w in wanted:
                    out.append(next(m["id"] for m in g["modifiers"] if w.lower() in m["name"].lower()))
        return out

    def open_order(self, table_name: str = "T3", pin: str = CASHIER_PIN, guests: int = 2) -> dict:
        t = self.table(table_name)
        r = self.c.post("/api/orders", json={"table_id": t["id"], "guests": guests}, headers=self.headers(pin))
        assert r.status_code == 200, r.text
        return r.json()

    def add(self, order_id: int, product_name: str, qty: int = 1, pin: str = CASHIER_PIN, rev: int | None = None, **choices) -> dict:
        product = self.product(product_name)
        mods = self.mod_ids(product, **choices)
        if rev is None:
            rev = self.c.get(f"/api/orders/{order_id}", headers=self.headers(pin)).json()["rev"]
        r = self.c.post(
            f"/api/orders/{order_id}/items",
            json={"items": [{"product_id": product["id"], "qty": qty, "modifier_ids": mods}], "order_rev": rev},
            headers=self.headers(pin),
        )
        assert r.status_code == 200, r.text
        return r.json()

    def latte(self, order_id: int, qty: int = 1, pin: str = CASHIER_PIN) -> dict:
        """Add a Latte with all required choices (Medium / Iced / Regular sweetness)."""
        return self.add(order_id, "Latte", qty, pin, size="Medium", temperature="Iced", sweetness="Regular")

    def pay_and_close(self, order_id: int, pin: str = CASHIER_PIN, method: str = "cash", tendered: int | None = None) -> dict:
        order = self.c.get(f"/api/orders/{order_id}", headers=self.headers(pin)).json()
        remaining = order["balance_centavos"]
        payment = {"method": method, "amount_centavos": remaining, "reference": "REF-1" if method != "cash" else ""}
        if method == "cash":
            payment["tendered_centavos"] = tendered if tendered is not None else remaining
        r = self.c.post(
            f"/api/orders/{order_id}/checkout",
            json={"payments": [payment] if remaining > 0 else [], "order_rev": order["rev"]},
            headers=self.headers(pin),
        )
        assert r.status_code == 200, r.text
        return r.json()

    def fire(self, order_id: int, pin: str = CASHIER_PIN, **extra) -> dict:
        rev = self.c.get(f"/api/orders/{order_id}", headers=self.headers(pin)).json()["rev"]
        r = self.c.post(f"/api/orders/{order_id}/fire", json={"order_rev": rev, **extra}, headers=self.headers(pin))
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture()
def api(client: TestClient) -> Api:
    return Api(client)
