"""Small shared helpers: time, money, ids."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

TIME_FMT = "%Y-%m-%d %H:%M:%S"
DATE_FMT = "%Y-%m-%d"


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def now_str() -> str:
    return now().strftime(TIME_FMT)


def today_str() -> str:
    return now().strftime(DATE_FMT)


def parse_time(value: str) -> datetime:
    return datetime.strptime(value, TIME_FMT)


def future_str(hours: float = 0, minutes: float = 0) -> str:
    return (now() + timedelta(hours=hours, minutes=minutes)).strftime(TIME_FMT)


def round_half_up(value) -> int:
    """Round a number to the nearest integer, .5 always going up."""
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def money_text(centavos: int) -> str:
    """Plain-text money used on ESC/POS printers (ASCII-safe: PHP 1,250.00)."""
    sign = "-" if centavos < 0 else ""
    c = abs(int(centavos))
    return f"{sign}PHP {c // 100:,}.{c % 100:02d}"


def parse_money_to_centavos(text: str | int | float) -> int:
    """Parse a user entered amount ('125.50') into integer centavos."""
    if isinstance(text, int):
        return text
    cleaned = str(text).replace(",", "").replace("₱", "").strip()
    if not cleaned:
        raise ValueError("empty amount")
    return int((Decimal(cleaned) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_pct(value: float) -> str:
    return f"{value:g}%"
