from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_MONEY_RE = re.compile(r"^\s*([+-]?)\s*\(?\$?\s*([+-]?[0-9,]+(?:\.[0-9]{1,2})?)\)?\s*$")


def parse_money_to_cents(raw: str) -> int:
    """Parse dollar string (e.g. '-$344.48', '+$1,234.56', '($10.00)') into signed integer cents."""
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Empty money string")

    is_paren_negative = cleaned.startswith("(") and cleaned.endswith(")")
    # Handle both -$344.48 and $-344.48
    normalized = cleaned.replace("$", "").replace(",", "").strip()
    if normalized.startswith("(") and normalized.endswith(")"):
        normalized = normalized[1:-1].strip()
        is_paren_negative = True

    try:
        dec = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid money amount: {raw!r}") from exc

    if is_paren_negative and dec > 0:
        dec = -dec

    cents = int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return cents


def format_cents(cents: int) -> str:
    """Format signed integer cents into standard USD string (negative = '-$12.34')."""
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    dollars, rem = divmod(abs_cents, 100)
    return f"{sign}${dollars:,}.{rem:02d}"
