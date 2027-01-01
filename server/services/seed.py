"""First-run seed: coffee shop menu, modifiers, floor plan and staff PINs."""
from __future__ import annotations

import json

from ..db import Database
from ..security import hash_pin
from ..util import now_str


def is_empty(db: Database) -> bool:
    with db.read() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM staff").fetchone()
    return row["n"] == 0


def seed_demo(db: Database) -> None:
    """Populate the demo coffee shop (idempotent: only runs when staff is empty)."""
    if not is_empty(db):
        return
    stamp = now_str()
    with db.tx() as conn:
        # ---- staff ---------------------------------------------------------
        for name, role, pin in (
            ("Admin", "admin", "1234"),
            ("Manager", "manager", "2468"),
            ("Cashier", "cashier", "1111"),
            ("Barista", "barista", "2222"),
            ("Server", "server", "3333"),
        ):
            conn.execute(
                "INSERT INTO staff(name, role, pin_hash, is_active, created_at, updated_at) VALUES (?,?,?,1,?,?)",
                (name, role, hash_pin(pin), stamp, stamp),
            )

        # ---- modifier groups ----------------------------------------------
        groups: dict[str, int] = {}

        def group(key: str, name: str, selection_type: str, required: bool, mods: list[tuple[str, int]], max_select: int = 1, min_select: int = 0, sort: int = 0):
            conn.execute(
                "INSERT INTO modifier_groups(name, selection_type, is_required, min_select, max_select, sort_order, is_active) "
                "VALUES (?,?,?,?,?,?,1)",
                (name, selection_type, 1 if required else 0, min_select, max_select, sort),
            )
            gid = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            for idx, (mname, delta) in enumerate(mods):
                conn.execute(
                    "INSERT INTO modifiers(group_id, name, price_delta_centavos, sort_order, is_active) VALUES (?,?,?,?,1)",
                    (gid, mname, delta, idx),
                )
            groups[key] = gid

        group("size", "Size", "single", True, [("Small (12oz)", 0), ("Medium (16oz)", 3000), ("Large (20oz)", 5000)], sort=1)
        group("temp", "Temperature", "single", True, [("Hot", 0), ("Iced", 0)], sort=2)
        group("milk", "Milk", "single", False, [("Full Cream", 0), ("Oat Milk", 4000), ("Almond Milk", 4000), ("Soy Milk", 3000), ("Skim Milk", 0)], sort=3)
        group("shots", "Extra Shots", "multi", False, [("Extra Espresso Shot", 4000), ("Decaf Shot", 3000)], max_select=3, sort=4)
        group("sweet", "Sweetness", "single", True, [("Regular (100%)", 0), ("Less Sweet (50%)", 0), ("Light (25%)", 0), ("No Sugar (0%)", 0)], sort=5)
        group("ice", "Ice Level", "single", False, [("Regular Ice", 0), ("Less Ice", 0), ("No Ice", 0)], sort=6)
        group("syrups", "Syrups", "multi", False, [("Vanilla", 2500), ("Caramel", 2500), ("Hazelnut", 2500), ("Brown Sugar", 2500), ("Honey", 2000)], max_select=3, sort=7)
        group("whip", "Whipped Cream", "multi", False, [("Whipped Cream", 2000)], max_select=1, sort=8)
        group("warmed", "Warmed?", "multi", False, [("Warmed", 0)], max_select=1, sort=9)
        group("sandwich", "Sandwich Add-ons", "multi", False, [("Add Fries", 6000), ("Extra Cheese", 2000), ("Add Egg", 2000)], max_select=2, sort=10)
        group("pasta", "Pasta Add-ons", "multi", False, [("Extra Parmesan", 2000), ("Chili Flakes", 0), ("Garlic Bread", 3500)], max_select=3, sort=11)

        # ---- categories ----------------------------------------------------
        cats: dict[str, int] = {}
        for idx, (name, station) in enumerate((
            ("Espresso", "bar"), ("Pour-Over", "bar"), ("Cold Brew", "bar"),
            ("Non-Coffee", "bar"), ("Pastries", "bar"), ("Kitchen", "kitchen"),
        )):
            conn.execute(
                "INSERT INTO categories(name, station, sort_order, is_active) VALUES (?,?,?,1)", (name, station, idx)
            )
            cats[name] = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]

        # ---- products ------------------------------------------------------
        coffee_groups = ["size", "temp", "milk", "shots", "sweet", "syrups"]

        def product(cat: str, name: str, price: int, group_keys: list[str], station: str | None = None, desc: str = ""):
            station = station or ("kitchen" if cat == "Kitchen" else "bar")
            conn.execute(
                "INSERT INTO products(category_id, name, description, price_centavos, station, sort_order, is_active, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,1,?,?)",
                (cats[cat], name, desc, price, station, 0, stamp, stamp),
            )
            pid = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            for gidx, key in enumerate(group_keys):
                conn.execute(
                    "INSERT INTO product_modifier_groups(product_id, group_id, sort_order) VALUES (?,?,?)",
                    (pid, groups[key], gidx),
                )

        # Espresso
        product("Espresso", "Espresso", 11000, ["temp", "shots"], desc="Double shot, rich crema")
        product("Espresso", "Americano", 13000, coffee_groups, desc="Espresso + hot or iced water")
        product("Espresso", "Latte", 16000, coffee_groups, desc="Silky espresso with steamed milk")
        product("Espresso", "Cappuccino", 16000, coffee_groups, desc="Equal parts espresso, milk, foam")
        product("Espresso", "Flat White", 16500, coffee_groups, desc="Double ristretto, velvety microfoam")
        product("Espresso", "Mocha", 17500, coffee_groups, desc="Espresso, chocolate, steamed milk")
        product("Espresso", "Caramel Macchiato", 18000, coffee_groups, desc="Vanilla milk, espresso, caramel drizzle")
        product("Espresso", "Spanish Latte", 17500, coffee_groups, desc="Condensed milk latte")
        # Pour-Over
        pour_groups = ["size", "temp", "sweet", "syrups"]
        product("Pour-Over", "Barako Pour-Over", 15000, pour_groups, desc="Bold local liberica, hand poured")
        product("Pour-Over", "Benguet Single Origin", 18000, pour_groups, desc="Floral highland arabica")
        product("Pour-Over", "Ethiopia Yirgacheffe", 22000, pour_groups, desc="Citrus and jasmine notes")
        product("Pour-Over", "Decaf Pour-Over", 16000, pour_groups, desc="Swiss-water decaf")
        # Cold Brew
        cold_groups = ["size", "milk", "sweet", "ice", "syrups", "shots"]
        product("Cold Brew", "Classic Cold Brew", 15000, cold_groups, desc="Steeped 18 hours, smooth and bold")
        product("Cold Brew", "Vanilla Cold Brew", 17000, cold_groups, desc="Cold brew with vanilla cream")
        product("Cold Brew", "Nitro Cold Brew", 18000, cold_groups, desc="Nitrogen-infused, cascading and creamy")
        product("Cold Brew", "Cold Brew Tonic", 17500, cold_groups, desc="Cold brew, tonic water, citrus")
        # Non-Coffee
        noncoffee_groups = ["size", "temp", "milk", "sweet", "syrups", "whip"]
        product("Non-Coffee", "Matcha Latte", 18000, noncoffee_groups, desc="Ceremonial-grade matcha")
        product("Non-Coffee", "Hojicha Latte", 17000, noncoffee_groups, desc="Roasted green tea latte")
        product("Non-Coffee", "Hot Chocolate", 15000, noncoffee_groups, desc="Belgian dark chocolate")
        product("Non-Coffee", "Chai Latte", 16500, noncoffee_groups, desc="Spiced black tea with milk")
        product("Non-Coffee", "Strawberry Lemonade", 14000, ["size", "sweet", "ice"], desc="Fresh strawberry and lemon")
        # Pastries
        for name, price, desc in (
            ("Butter Croissant", 12000, "Flaky French butter croissant"),
            ("Chocolate Croissant", 13500, "Croissant with dark chocolate batons"),
            ("Ensaymada", 9500, "Soft brioche with buttercream and cheese"),
            ("Banana Bread", 11000, "Moist house-made banana loaf"),
            ("Blueberry Muffin", 10500, "Loaded with blueberries"),
            ("Cheese Roll", 9000, "Sweet-salty ensaymada-style cheese roll"),
        ):
            product("Pastries", name, price, ["warmed"], desc=desc)
        # Kitchen
        product("Kitchen", "Club Sandwich", 22000, ["sandwich"], desc="Triple-decker with fries")
        product("Kitchen", "Chicken Pesto Panini", 21000, ["sandwich"], desc="Grilled pesto chicken panini")
        product("Kitchen", "Pesto Pasta", 24000, ["pasta"], desc="Basil pesto, pine nuts, parmesan")
        product("Kitchen", "Carbonara", 23000, ["pasta"], desc="Creamy bacon carbonara")
        product("Kitchen", "All-Day Breakfast", 26000, [], desc="Longganisa, egg, garlic rice")

        # ---- tables --------------------------------------------------------
        tables = [
            ("T1", "Indoor", 2), ("T2", "Indoor", 2), ("T3", "Indoor", 4), ("T4", "Indoor", 4),
            ("T5", "Indoor", 4), ("T6", "Indoor", 6),
            ("W1", "Window", 2), ("W2", "Window", 2), ("W3", "Window", 4),
            ("P1", "Patio", 4), ("P2", "Patio", 4), ("P3", "Patio", 6),
        ]
        for idx, (name, zone, seats) in enumerate(tables):
            conn.execute(
                "INSERT INTO tables(name, zone, seats, sort_order, is_active) VALUES (?,?,?,?,1)",
                (name, zone, seats, idx),
            )

        # ---- printers ------------------------------------------------------
        for station, width in (("receipt", 42), ("bar", 42), ("kitchen", 42)):
            Database.set_setting(conn, f"printer_{station}", json.dumps(
                {"mode": "browser", "width": width, "host": "", "port": 9100, "printer_name": ""}
            ))
        Database.set_setting(conn, "seeded_at", stamp)
