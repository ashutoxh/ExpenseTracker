from __future__ import annotations

import io
from decimal import ROUND_HALF_UP, Decimal

from ofxtools.Parser import OFXTree

from app.domain.dedup import validate_qfx_fitids
from app.parsers.types import InstitutionType, ParsedRow, ParseError, ParseResult, SkippedZeroRow


def _decimal_to_cents(val: Decimal) -> int:
    return int((val * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_chase_qfx(raw_bytes: bytes, *, file_name: str) -> ParseResult:
    """Parse Chase QFX/OFX (checking or credit card) using ofxtools.

    Validates FITIDs per file: if ANY FITID is missing, '0', or duplicated within the file,
    FITIDs are ignored for the entire file (fitids_valid=False) and Layer-2 fingerprints handle dedup.
    """
    parser = OFXTree()
    try:
        parser.parse(io.BytesIO(raw_bytes))
        ofx = parser.convert()
    except Exception as exc:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="qfx",
            errors=[
                ParseError(
                    file_name=file_name,
                    row_number=1,
                    reason=f"Invalid QFX/OFX file: {exc}",
                )
            ],
        )

    statements = getattr(ofx, "statements", None) or []
    if len(statements) != 1:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="qfx",
            errors=[
                ParseError(
                    file_name=file_name,
                    row_number=1,
                    reason="QFX file contains no statement blocks"
                    if not statements
                    else "This file includes multiple statements. Export and import one account at a time.",
                )
            ],
        )

    stmt = statements[0]
    # ofxtools leaf nodes can be falsey even when they contain an account ID.
    card = getattr(stmt, "ccacctfrom", None)
    is_credit_card = card is not None
    acct_from = card if is_credit_card else getattr(stmt, "bankacctfrom", None)
    institution: InstitutionType = "chase_card" if is_credit_card else "chase_checking"
    acct_id_raw = str(getattr(acct_from, "acctid", "") or "").strip()
    last_four = acct_id_raw[-4:] if len(acct_id_raw) >= 4 else (acct_id_raw or None)

    transactions = list(getattr(stmt, "transactions", None) or [])
    raw_fitids: list[str | None] = [str(getattr(tx, "fitid", "") or "").strip() or None for tx in transactions]
    fitids_valid = validate_qfx_fitids(raw_fitids)

    rows: list[ParsedRow] = []
    skipped_zero: list[SkippedZeroRow] = []
    errors: list[ParseError] = []

    for idx, tx in enumerate(transactions, start=1):
        dtposted = getattr(tx, "dtposted", None)
        trnamt = getattr(tx, "trnamt", None)
        name = str(getattr(tx, "name", "") or "").strip()
        memo = str(getattr(tx, "memo", "") or "").strip()
        trntype = str(getattr(tx, "trntype", "") or "").strip()

        if dtposted is None or trnamt is None:
            errors.append(
                ParseError(
                    file_name=file_name,
                    row_number=idx,
                    reason="QFX transaction missing DTPOSTED or TRNAMT",
                )
            )
            continue

        post_date = dtposted.date().isoformat()
        amount_cents = _decimal_to_cents(Decimal(trnamt))

        if memo and name and memo.upper() not in name.upper():
            # Keep full info when Chase puts truncated name in NAME and remainder in MEMO
            description = memo if memo.upper().startswith(name[:12].upper()) else f"{name} {memo}"
        else:
            description = name or memo

        if not description:
            errors.append(
                ParseError(
                    file_name=file_name,
                    row_number=idx,
                    reason="QFX transaction missing NAME and MEMO",
                )
            )
            continue

        if amount_cents == 0:
            skipped_zero.append(SkippedZeroRow(row_number=idx, post_date=post_date, description=description))
            continue

        fitid_val = raw_fitids[idx - 1] if fitids_valid else None
        rows.append(
            ParsedRow(
                row_number=idx,
                txn_date=post_date,
                post_date=post_date,
                description=description,
                amount_cents=amount_cents,
                raw_type=trntype or None,
                fitid=fitid_val,
            )
        )

    return ParseResult(
        file_name=file_name,
        institution=institution,
        file_format="qfx",
        account_last_four=last_four,
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
        fitids_valid=fitids_valid,
    )
