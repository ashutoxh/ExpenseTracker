from __future__ import annotations

import csv
import io
from datetime import datetime

from app.domain.money import parse_money_to_cents
from app.parsers.types import ParsedRow, ParseError, ParseResult, SkippedZeroRow

CHASE_CARD_HEADERS = [
    "Transaction Date",
    "Post Date",
    "Description",
    "Category",
    "Type",
    "Amount",
    "Memo",
]

CHASE_CHECKING_HEADERS = [
    "Details",
    "Posting Date",
    "Description",
    "Amount",
    "Type",
    "Balance",
    "Check or Slip #",
]


def _parse_us_date(raw: str) -> str:
    cleaned = raw.strip()
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {raw!r}")


def parse_chase_card_csv(content: str, *, file_name: str) -> ParseResult:
    """Parse Chase Credit Card CSV using exact header signature validation."""
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff")))
    try:
        header = next(reader)
    except StopIteration:
        return ParseResult(
            file_name=file_name,
            institution="chase_card",
            file_format="csv",
            errors=[ParseError(file_name=file_name, row_number=1, reason="CSV file is empty")],
        )

    normalized_header = [h.strip() for h in header]
    if normalized_header != CHASE_CARD_HEADERS:
        return ParseResult(
            file_name=file_name,
            institution="chase_card",
            file_format="csv",
            errors=[
                ParseError(
                    file_name=file_name,
                    row_number=1,
                    reason=(
                        f"Unexpected Chase Card CSV headers: got {normalized_header!r}, expected {CHASE_CARD_HEADERS!r}"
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
        if len(raw_row) != len(CHASE_CARD_HEADERS):
            errors.append(
                ParseError(
                    file_name=file_name,
                    row_number=row_num,
                    reason=f"Expected {len(CHASE_CARD_HEADERS)} columns, got {len(raw_row)}",
                )
            )
            continue

        txn_date_s, post_date_s, desc, cat, txn_type, amt_s, memo = (c.strip() for c in raw_row)
        try:
            post_date = _parse_us_date(post_date_s)
            txn_date = _parse_us_date(txn_date_s) if txn_date_s else post_date
            amount_cents = parse_money_to_cents(amt_s)
        except ValueError as exc:
            errors.append(ParseError(file_name=file_name, row_number=row_num, reason=str(exc)))
            continue

        full_desc = f"{desc} {memo}".strip() if memo else desc
        if not full_desc:
            errors.append(ParseError(file_name=file_name, row_number=row_num, reason="Missing description"))
            continue

        if amount_cents == 0:
            skipped_zero.append(SkippedZeroRow(row_number=row_num, post_date=post_date, description=full_desc))
            continue

        rows.append(
            ParsedRow(
                row_number=row_num,
                txn_date=txn_date,
                post_date=post_date,
                description=full_desc,
                amount_cents=amount_cents,
                raw_category=cat or None,
                raw_type=txn_type or None,
            )
        )

    return ParseResult(
        file_name=file_name,
        institution="chase_card",
        file_format="csv",
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
    )


def parse_chase_checking_csv(content: str, *, file_name: str) -> ParseResult:
    """Parse Chase Checking CSV using exact header signature validation."""
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff")))
    try:
        header = next(reader)
    except StopIteration:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="csv",
            errors=[ParseError(file_name=file_name, row_number=1, reason="CSV file is empty")],
        )

    normalized_header = [h.strip() for h in header]
    # Chase Checking exports occasionally include a trailing empty header cell
    has_trailing_empty = (
        len(normalized_header) == len(CHASE_CHECKING_HEADERS) + 1
        and normalized_header[-1] == ""
        and normalized_header[:-1] == CHASE_CHECKING_HEADERS
    )
    if normalized_header != CHASE_CHECKING_HEADERS and not has_trailing_empty:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="csv",
            errors=[
                ParseError(
                    file_name=file_name,
                    row_number=1,
                    reason=(
                        f"Unexpected Chase Checking CSV headers: got {normalized_header!r}, "
                        f"expected {CHASE_CHECKING_HEADERS!r}"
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
        cells = [c.strip() for c in raw_row[: len(CHASE_CHECKING_HEADERS)]]
        if len(cells) < len(CHASE_CHECKING_HEADERS):
            errors.append(
                ParseError(
                    file_name=file_name,
                    row_number=row_num,
                    reason=f"Expected {len(CHASE_CHECKING_HEADERS)} columns, got {len(raw_row)}",
                )
            )
            continue

        details, post_date_s, desc, amt_s, txn_type, _balance, check_num = cells
        try:
            post_date = _parse_us_date(post_date_s)
            amount_cents = parse_money_to_cents(amt_s)
        except ValueError as exc:
            errors.append(ParseError(file_name=file_name, row_number=row_num, reason=str(exc)))
            continue

        if not desc:
            errors.append(ParseError(file_name=file_name, row_number=row_num, reason="Missing description"))
            continue

        if amount_cents == 0:
            skipped_zero.append(SkippedZeroRow(row_number=row_num, post_date=post_date, description=desc))
            continue

        raw_type_val = f"{details}:{txn_type}".strip(":") if (details or txn_type) else None
        full_desc = f"{desc} Check #{check_num}" if check_num else desc
        rows.append(
            ParsedRow(
                row_number=row_num,
                txn_date=post_date,
                post_date=post_date,
                description=full_desc,
                amount_cents=amount_cents,
                raw_category=None,
                raw_type=raw_type_val,
            )
        )

    return ParseResult(
        file_name=file_name,
        institution="chase_checking",
        file_format="csv",
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
    )
