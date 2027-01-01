#!/usr/bin/env python3
"""Reset a staff PIN (or list staff) when everyone is locked out.

Stop the CafePOS server first, then run from the project folder:

    python scripts/reset_pin.py --list
    python scripts/reset_pin.py --staff Admin --pin 1234
    python scripts/reset_pin.py --data-dir "C:\\Users\\me\\AppData\\Local\\CafePOS" --staff Manager --pin 2468
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.config import RuntimeConfig  # noqa: E402
from server.security import hash_pin, is_valid_pin  # noqa: E402
from server.util import now_str  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="CafePOS staff PIN recovery tool")
    parser.add_argument("--data-dir", default=None, help="folder containing cafepos.db (default: standard data folder)")
    parser.add_argument("--db", default=None, help="direct path to cafepos.db (overrides --data-dir)")
    parser.add_argument("--list", action="store_true", help="list staff and exit")
    parser.add_argument("--staff", help="staff name (case-insensitive) to update")
    parser.add_argument("--pin", help="new 4-6 digit PIN")
    parser.add_argument("--activate", action="store_true", help="also re-activate the staff member")
    args = parser.parse_args()

    db_path = Path(args.db) if args.db else (Path(args.data_dir).expanduser() / "cafepos.db" if args.data_dir else RuntimeConfig().db_path.expanduser())
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return 1
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        if args.list or not args.staff:
            rows = conn.execute("SELECT id, name, role, is_active FROM staff ORDER BY id").fetchall()
            print(f"Database: {db_path}\n")
            print(f"{'ID':>3}  {'Name':<20} {'Role':<10} Active")
            for r in rows:
                print(f"{r['id']:>3}  {r['name']:<20} {r['role']:<10} {'yes' if r['is_active'] else 'no'}")
            if not args.staff:
                print("\nUse: python scripts/reset_pin.py --staff <name> --pin <4-6 digits>")
            return 0
        if not args.pin or not is_valid_pin(args.pin):
            print("PIN must be 4 to 6 digits.")
            return 1
        # Refuse a PIN that belongs to someone else (PINs must stay unique for login)
        target = conn.execute("SELECT * FROM staff WHERE lower(name)=lower(?)", (args.staff.strip(),)).fetchone()
        if not target:
            print(f"No staff named '{args.staff}'. Use --list to see names.")
            return 1
        # hash_pin uses a random salt, so compare by verifying with the security helper
        from server.security import verify_pin
        for row in conn.execute("SELECT id, name, pin_hash FROM staff WHERE is_active=1 AND id<>?", (target["id"],)).fetchall():
            if verify_pin(args.pin, row["pin_hash"]):
                print(f"That PIN is already used by {row['name']}. Choose a different PIN.")
                return 1
        conn.execute(
            "UPDATE staff SET pin_hash=?, updated_at=?" + (", is_active=1" if args.activate else "") + " WHERE id=?",
            (hash_pin(args.pin), now_str(), target["id"]),
        )
        # force re-login everywhere for that staff member
        conn.execute("DELETE FROM staff_sessions WHERE staff_id=?", (target["id"],))
        conn.commit()
        print(f"PIN updated for {target['name']} ({target['role']}).")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
