from __future__ import annotations

import csv
import io
from datetime import datetime

from app.domain.money import parse_money_to_cents
from app.parsers.types import ParsedRow, ParseError, ParseResult, SkippedZeroRow

DISCOVER_CSV_HEADERS = [
    "Trans. Date",
    "Post Date",
    "Description",
    "Amount",
    "Category",
]


def _parse_us_date(raw: str) -> str:
    cleaned = raw.strip()
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


def parse_discover_csv(content: str, *, file_name: str) -> ParseResult:
    """Parse Discover Credit Card CSV (negating Discover's positive-purchase convention)."""
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff")))
    try:
        header = next(reader)
    except StopIteration:
        return ParseResult(
            file_name=file_name,
            institution="discover",
            file_format="csv",
            errors=[ParseError(file_name=file_name, row_number=1, reason="CSV file is empty")],
        )

    normalized_header = [h.strip() for h in header]
    if normalized_header != DISCOVER_CSV_HEADERS:
        return ParseResult(
            file_name=file_name,
            institution="discover",
            file_format="csv",
            errors=[
                ParseError(
                    file_name=file_name,
                    row_number=1,
                    reason=(
                        f"Unexpected Discover CSV headers: got {normalized_header!r}, expected {DISCOVER_CSV_HEADERS!r}"
                    ),
                )
            ],
        )

    rows: list[ParsedRow] = []
    skipped_zero: list[SkippedZeroRow] = []
    errors: list[ParseError] = []

    for row_num, raw_row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in raw_row):
            continue
        if len(raw_row) != len(DISCOVER_CSV_HEADERS):
            errors.append(
                ParseError(
                    file_name=file_name,
                    row_number=row_num,
                    reason=f"Expected {len(DISCOVER_CSV_HEADERS)} columns, got {len(raw_row)}",
                )
            )
            continue

        txn_date_s, post_date_s, desc, amt_s, cat = (c.strip() for c in raw_row)
        try:
            post_date = _parse_us_date(post_date_s)
            txn_date = _parse_us_date(txn_date_s) if txn_date_s else post_date
            raw_cents = parse_money_to_cents(amt_s)
        except ValueError as exc:
            errors.append(ParseError(file_name=file_name, row_number=row_num, reason=str(exc)))
            continue

        if not desc:
            errors.append(ParseError(file_name=file_name, row_number=row_num, reason="Missing description"))
            continue

        # Discover CSV encodes purchases as positive and payments/credits as negative.
        # App convention: negative = money out, positive = money in.
        app_cents = -raw_cents
        if app_cents == 0:
            skipped_zero.append(SkippedZeroRow(row_number=row_num, post_date=post_date, description=desc))
            continue

        rows.append(
            ParsedRow(
                row_number=row_num,
                txn_date=txn_date,
                post_date=post_date,
                description=desc,
                amount_cents=app_cents,
                raw_category=cat or None,
                raw_type="Payment" if cat.lower() == "payments and credits" else None,
            )
        )

    return ParseResult(
        file_name=file_name,
        institution="discover",
        file_format="csv",
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
    )
