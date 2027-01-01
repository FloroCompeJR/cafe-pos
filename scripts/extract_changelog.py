#!/usr/bin/env python3
"""Print the changelog section for a version (used by the release workflow).

    python scripts/extract_changelog.py --version 1.1.0 --out release_notes.txt
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "docs" / "CHANGELOG.md"


def extract(version: str) -> str:
    text = CHANGELOG.read_text(encoding="utf-8")
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if not m:
        return f"CafePOS {version}\n"
    body = m.group(1).strip()
    return f"CafePOS {version}\n\n{body}\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    notes = extract(args.version)
    if args.out:
        Path(args.out).write_text(notes, encoding="utf-8")
        print(f"Wrote {args.out} ({len(notes)} chars)")
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
