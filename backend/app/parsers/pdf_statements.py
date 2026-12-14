from __future__ import annotations

import re
from datetime import date, datetime

from app.domain.money import parse_money_to_cents
from app.parsers.pdf_layout import PdfDocumentLayout, PdfLine, group_words_by_x_crop
from app.parsers.types import (
    ParsedRow,
    ParseError,
    ParseResult,
    ReconciliationFieldDiff,
    SkippedZeroRow,
    StatementSummary,
)

_MMDD_START_RE = re.compile(r"^(\d{2}/\d{2})\b")
_EMBEDDED_MMDD_RE = re.compile(r"(?:^|\bCard\s+Purchase\s+)(\d{2}/\d{2})\b", re.IGNORECASE)
_DISCOVER_OPEN_CLOSE_RE = re.compile(
    r"OPEN\s*TO\s*CLOSE\s*DATE\s*:?\s*(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})",
    re.IGNORECASE,
)
_CHASE_CARD_PERIOD_RE = re.compile(
    r"Opening/Closing\s*Date\s*(\d{2}/\d{2}/\d{2,4})\s*-\s*(\d{2}/\d{2}/\d{2,4})",
    re.IGNORECASE,
)
_CHASE_CHECKING_PERIOD_RE = re.compile(
    r"([A-Za-z]+\s+\d{1,2},\s+\d{4})\s+through\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})",
    re.IGNORECASE,
)
_MONEY_TOKEN_RE = re.compile(r"[+-]?\(?\$?[0-9,]+\.[0-9]{2}\)?")


def _collapse_doubled_letters(text: str) -> str:
    """Fix Chase PDF double-struck headings like AACCCCOOUUNNTT -> ACCOUNT."""
    clean = text.replace("`", "")
    # Collapse pairs of identical characters when most characters in a word are doubled
    words_out: list[str] = []
    for word in clean.split():
        if len(word) >= 6 and len(word) % 2 == 0:
            pairs = [word[i] == word[i + 1] for i in range(0, len(word), 2)]
            if all(pairs):
                words_out.append("".join(word[i] for i in range(0, len(word), 2)))
                continue
        words_out.append(word)
    return " ".join(words_out)


def _resolve_mmdd_in_period(mmdd: str, period_start: date, period_end: date) -> str:
    """Resolve MM/DD into YYYY-MM-DD inside [period_start - 15d, period_end + 5d]."""
    month, day = (int(p) for p in mmdd.split("/"))
    candidates: list[date] = []
    for yr in sorted({period_start.year - 1, period_start.year, period_end.year, period_end.year + 1}):
        try:
            candidates.append(date(yr, month, day))
        except ValueError:
            continue
    if not candidates:
        raise ValueError(f"Invalid MM/DD date {mmdd!r}")

    # Pick candidate inside or closest to [period_start, period_end]
    def _dist(d: date) -> tuple[int, int]:
        if period_start <= d <= period_end:
            return (0, 0)
        if d < period_start:
            return (1, (period_start - d).days)
        return (1, (d - period_end).days)

    best = min(candidates, key=_dist)
    return best.isoformat()


def _parse_chase_short_date(raw: str) -> date:
    cleaned = raw.strip()
    for fmt in ("%m/%d/%y", "%m/%d/%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Invalid Chase date: {raw!r}")


# ==============================================================================
# 1. CHASE TOTAL CHECKING PDF
# ==============================================================================


def parse_chase_checking_pdf_layout(layout: PdfDocumentLayout, *, file_name: str) -> ParseResult:
    full_text = "\n".join(pg.text for pg in layout.pages)
    last_four_match = re.search(r"Account\s*Number:\s*0*(\d+)", full_text, re.IGNORECASE)
    last_four = last_four_match.group(1)[-4:] if last_four_match else None

    period_match = _CHASE_CHECKING_PERIOD_RE.search(full_text)
    if not period_match:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="pdf",
            account_last_four=last_four,
            errors=[
                ParseError(
                    file_name=file_name,
                    page_number=1,
                    reason="Could not locate Chase Checking statement period",
                )
            ],
        )

    period_start = datetime.strptime(period_match.group(1), "%B %d, %Y").date()
    period_end = datetime.strptime(period_match.group(2), "%B %d, %Y").date()

    # Parse CHECKING SUMMARY on page 1
    summary_vals: dict[str, int] = {}
    in_summary = False
    for line in layout.pages[0].lines:
        txt = line.text.strip()
        if "CHECKING SUMMARY" in txt.upper():
            in_summary = True
            continue
        if "*END*SUMMARY" in txt.upper() or "TRANSACTION DETAIL" in txt.upper():
            in_summary = False
            continue
        if not in_summary:
            continue
        m_money = _MONEY_TOKEN_RE.findall(txt)
        if not m_money:
            continue
        val = parse_money_to_cents(m_money[-1])
        upper = txt.upper()
        if upper.startswith("BEGINNING BALANCE"):
            summary_vals["beginning_balance"] = val
        elif upper.startswith("DEPOSITS AND ADDITIONS"):
            summary_vals["deposits"] = val
        elif "ATM" in upper and "WITHDRAWALS" in upper:
            summary_vals["atm_debit"] = val
        elif upper.startswith("ELECTRONIC WITHDRAWALS"):
            summary_vals["electronic"] = val
        elif upper.startswith("CHECKS PAID"):
            summary_vals["checks_paid"] = val
        elif upper.startswith("FEES"):
            summary_vals["fees"] = val
        elif upper.startswith("ENDING BALANCE"):
            summary_vals["ending_balance"] = val

    if "beginning_balance" not in summary_vals or "ending_balance" not in summary_vals:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="pdf",
            account_last_four=last_four,
            errors=[
                ParseError(
                    file_name=file_name,
                    page_number=1,
                    reason="Could not extract Chase Checking Beginning/Ending Balance summary",
                )
            ],
        )

    rows: list[ParsedRow] = []
    skipped_zero: list[SkippedZeroRow] = []
    errors: list[ParseError] = []
    unparsed_lines: list[str] = []

    running_balance = summary_vals["beginning_balance"]
    in_detail = False
    desc_x0 = 75.0
    amount_x0 = 400.0
    balance_x0 = 485.0
    pending_row: dict[str, str | int] | None = None
    row_seq = 0

    def _flush_pending() -> None:
        nonlocal pending_row, running_balance, row_seq
        if pending_row is None:
            return
        row_seq += 1
        post_date = str(pending_row["post_date"])
        desc = " ".join(str(pending_row["desc"]).split())
        amt_cents = int(pending_row["amount_cents"])
        bal_cents = int(pending_row["balance_cents"])

        if running_balance + amt_cents != bal_cents:
            errors.append(
                ParseError(
                    file_name=file_name,
                    row_number=row_seq,
                    page_number=int(pending_row["page"]),
                    reason=(
                        f"Running balance mismatch on {post_date} ({desc}): "
                        f"expected {running_balance + amt_cents}, found {bal_cents}"
                    ),
                )
            )
        running_balance = bal_cents

        # Check embedded txn MM/DD (e.g. "09/12 Payment To Chase..." or "Card Purchase 10/01...")
        emb_match = _EMBEDDED_MMDD_RE.search(desc)
        txn_date = post_date
        if emb_match:
            try:
                txn_date = _resolve_mmdd_in_period(emb_match.group(1), period_start, period_end)
            except ValueError:
                txn_date = post_date

        if amt_cents == 0:
            skipped_zero.append(SkippedZeroRow(row_number=row_seq, post_date=post_date, description=desc))
        else:
            rows.append(
                ParsedRow(
                    row_number=row_seq,
                    txn_date=txn_date,
                    post_date=post_date,
                    description=desc,
                    amount_cents=amt_cents,
                    raw_type="DEBIT" if amt_cents < 0 else "CREDIT",
                )
            )
        pending_row = None

    for pg in layout.pages:
        for line in pg.lines:
            txt = line.text.strip()
            upper = txt.upper()
            if "TRANSACTION DETAIL" in upper and "*END*" not in upper:
                in_detail = True
                continue
            if "*END*TRANSACTION" in upper or "*START*POST" in upper:
                _flush_pending()
                in_detail = False
                continue
            if not in_detail:
                continue

            if upper.startswith("DATE DESCRIPTION") or ("AMOUNT" in upper and "BALANCE" in upper and "DATE" in upper):
                for w in line.words:
                    wu = w.text.upper()
                    if wu == "DESCRIPTION":
                        desc_x0 = w.x0 - 4.0
                    elif wu == "AMOUNT":
                        amount_x0 = w.x0 - 25.0
                    elif wu == "BALANCE":
                        balance_x0 = w.x0 - 20.0
                continue

            if upper.startswith("BEGINNING BALANCE") or upper.startswith("ENDING BALANCE"):
                _flush_pending()
                continue

            # Check if line starts with MM/DD in the DATE column
            first_word = line.words[0] if line.words else None
            if first_word and first_word.x0 < desc_x0 and _MMDD_START_RE.match(first_word.text):
                _flush_pending()
                post_date = _resolve_mmdd_in_period(first_word.text, period_start, period_end)
                desc_words = [w.text for w in line.words[1:] if w.x0 < amount_x0]
                amt_words = [w.text for w in line.words if amount_x0 <= w.x0 < balance_x0]
                bal_words = [w.text for w in line.words if w.x0 >= balance_x0]
                if not amt_words or not bal_words:
                    unparsed_lines.append(f"p{pg.page_number}: {txt}")
                    continue
                try:
                    amt_cents = parse_money_to_cents(amt_words[-1])
                    bal_cents = parse_money_to_cents(bal_words[-1])
                except ValueError:
                    unparsed_lines.append(f"p{pg.page_number}: {txt}")
                    continue
                pending_row = {
                    "page": pg.page_number,
                    "post_date": post_date,
                    "desc": " ".join(desc_words),
                    "amount_cents": amt_cents,
                    "balance_cents": bal_cents,
                }
            elif pending_row is not None and line.words and line.words[0].x0 >= desc_x0 - 5:
                # Continuation description line (e.g. "Card 8801")
                pending_row["desc"] = f"{pending_row['desc']} {txt}".strip()
            else:
                unparsed_lines.append(f"p{pg.page_number}: {txt}")

    _flush_pending()

    # Summary reconciliation checks
    diffs: list[ReconciliationFieldDiff] = []
    parsed_deposits = sum(r.amount_cents for r in rows if r.amount_cents > 0)
    parsed_withdrawals = sum(r.amount_cents for r in rows if r.amount_cents < 0)
    expected_deposits = summary_vals.get("deposits", 0)
    expected_withdrawals = (
        summary_vals.get("atm_debit", 0)
        + summary_vals.get("electronic", 0)
        + summary_vals.get("checks_paid", 0)
        + summary_vals.get("fees", 0)
    )
    if parsed_deposits != expected_deposits:
        diffs.append(
            ReconciliationFieldDiff(
                field="Deposits and Additions",
                statement_cents=expected_deposits,
                parsed_cents=parsed_deposits,
                diff_cents=parsed_deposits - expected_deposits,
            )
        )
    if parsed_withdrawals != expected_withdrawals:
        diffs.append(
            ReconciliationFieldDiff(
                field="Total Withdrawals",
                statement_cents=expected_withdrawals,
                parsed_cents=parsed_withdrawals,
                diff_cents=parsed_withdrawals - expected_withdrawals,
            )
        )
    if running_balance != summary_vals["ending_balance"]:
        diffs.append(
            ReconciliationFieldDiff(
                field="Ending Balance",
                statement_cents=summary_vals["ending_balance"],
                parsed_cents=running_balance,
                diff_cents=running_balance - summary_vals["ending_balance"],
            )
        )

    stmt = StatementSummary(
        period_start=period_start.isoformat(),
        period_end=period_end.isoformat(),
        statement_month=period_end.strftime("%Y-%m"),
        beginning_balance_cents=summary_vals["beginning_balance"],
        ending_balance_cents=summary_vals["ending_balance"],
        deposits_cents=expected_deposits,
        withdrawals_cents=expected_withdrawals,
    )

    return ParseResult(
        file_name=file_name,
        institution="chase_checking",
        file_format="pdf",
        account_last_four=last_four,
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
        statement_summary=stmt,
        reconciliation_diffs=diffs,
        unparsed_lines=unparsed_lines,
    )


# ==============================================================================
# 2. CHASE AMAZON VISA PDF
# ==============================================================================


def parse_chase_amazon_pdf_layout(layout: PdfDocumentLayout, *, file_name: str) -> ParseResult:
    full_text = "\n".join(_collapse_doubled_letters(pg.text) for pg in layout.pages)
    last_four_m = re.search(r"Account\s*Number:\s*XXXX\s+XXXX\s+XXXX\s+(\d{4})", full_text, re.IGNORECASE)
    last_four = last_four_m.group(1) if last_four_m else None

    period_m = _CHASE_CARD_PERIOD_RE.search(full_text)
    if not period_m:
        return ParseResult(
            file_name=file_name,
            institution="chase_card",
            file_format="pdf",
            account_last_four=last_four,
            errors=[
                ParseError(
                    file_name=file_name,
                    page_number=1,
                    reason="Could not locate Chase Card Opening/Closing Date",
                )
            ],
        )

    period_start = _parse_chase_short_date(period_m.group(1))
    period_end = _parse_chase_short_date(period_m.group(2))

    # Page 1 ACCOUNT SUMMARY sits in left column (x1 < 268)
    left_lines_p1 = group_words_by_x_crop(layout.pages[0].words, max_x1=268.0)
    summary_vals: dict[str, int] = {}
    in_summary = False
    for line in left_lines_p1:
        txt = _collapse_doubled_letters(line.text).strip()
        upper = txt.upper()
        if "ACCOUNT SUMMARY" in upper:
            in_summary = True
            continue
        if not in_summary:
            continue
        if upper.startswith("OPENING/CLOSING"):
            break
        m_money = _MONEY_TOKEN_RE.findall(txt)
        if not m_money:
            continue
        val = parse_money_to_cents(m_money[-1])
        if upper.startswith("PREVIOUS BALANCE"):
            summary_vals["previous_balance"] = val
        elif "PAYMENT" in upper and "CREDIT" in upper:
            summary_vals["payments_credits"] = val
        elif upper.startswith("PURCHASES"):
            summary_vals["purchases"] = val
        elif upper.startswith("CASH ADVANCES"):
            summary_vals["cash_advances"] = val
        elif upper.startswith("BALANCE TRANSFERS"):
            summary_vals["balance_transfers"] = val
        elif upper.startswith("FEES CHARGED"):
            summary_vals["fees"] = val
        elif upper.startswith("INTEREST CHARGED"):
            summary_vals["interest"] = val
        elif upper.startswith("NEW BALANCE"):
            summary_vals["new_balance"] = val

    if "purchases" not in summary_vals or "payments_credits" not in summary_vals:
        return ParseResult(
            file_name=file_name,
            institution="chase_card",
            file_format="pdf",
            account_last_four=last_four,
            errors=[
                ParseError(
                    file_name=file_name,
                    page_number=1,
                    reason="Could not extract Chase Card ACCOUNT SUMMARY totals",
                )
            ],
        )

    rows: list[ParsedRow] = []
    skipped_zero: list[SkippedZeroRow] = []
    errors: list[ParseError] = []
    unparsed_lines: list[str] = []

    in_activity = False
    section = ""
    amount_x0 = 445.0
    desc_x0 = 100.0
    row_seq = 0
    section_sums: dict[str, int] = {
        "payments_credits": 0,
        "purchases": 0,
        "fees": 0,
        "interest": 0,
        "cash_advances": 0,
        "balance_transfers": 0,
    }

    for pg in layout.pages:
        if not pg.lines:
            continue
        for line in pg.lines:
            raw_txt = line.text.strip()
            norm_txt = _collapse_doubled_letters(raw_txt)
            upper = norm_txt.upper()

            if "ACCOUNT ACTIVITY" in upper:
                in_activity = True
                continue
            if not in_activity:
                continue

            if "TOTALS YEAR-TO-DATE" in upper or upper.startswith("INTEREST CHARGES"):
                in_activity = False
                break
            if upper.startswith("DATE OF") or ("TRANSACTION" in upper and "MERCHANT NAME" in upper):
                for w in line.words:
                    if w.text.upper() == "AMOUNT":
                        amount_x0 = w.x0 - 20.0
                    elif w.text.upper() == "MERCHANT":
                        desc_x0 = w.x0 - 80.0
                continue
            if "PAGE " in upper and " OF " in upper:
                continue

            if upper in ("PAYMENTS AND OTHER CREDITS", "PAYMENTS AND CREDITS"):
                section = "payments_credits"
                continue
            if upper in ("PURCHASE", "PURCHASES"):
                section = "purchases"
                continue
            if upper in ("FEES CHARGED", "FEES"):
                section = "fees"
                continue
            if upper in ("INTEREST CHARGED",):
                section = "interest"
                continue
            if upper in ("CASH ADVANCES",):
                section = "cash_advances"
                continue
            if upper in ("BALANCE TRANSFERS",):
                section = "balance_transfers"
                continue

            first_word = line.words[0] if line.words else None
            if first_word and first_word.x0 < 70.0 and _MMDD_START_RE.match(first_word.text):
                row_seq += 1
                txn_date = _resolve_mmdd_in_period(first_word.text, period_start, period_end)
                desc_words = [w.text for w in line.words[1:] if w.x0 < amount_x0]
                amt_words = [w.text for w in line.words if w.x0 >= amount_x0]
                if not amt_words:
                    errors.append(
                        ParseError(
                            file_name=file_name,
                            row_number=row_seq,
                            page_number=pg.page_number,
                            reason=f"Missing amount on line: {raw_txt}",
                        )
                    )
                    continue
                try:
                    pdf_cents = parse_money_to_cents(amt_words[-1])
                except ValueError as exc:
                    errors.append(
                        ParseError(
                            file_name=file_name,
                            row_number=row_seq,
                            page_number=pg.page_number,
                            reason=str(exc),
                        )
                    )
                    continue

                sec_key = section or ("payments_credits" if pdf_cents < 0 else "purchases")
                section_sums[sec_key] = section_sums.get(sec_key, 0) + pdf_cents

                # Card PDF shows purchases positive, payments negative -> negate for app convention
                app_cents = -pdf_cents
                desc = " ".join(desc_words).strip()
                if app_cents == 0:
                    skipped_zero.append(SkippedZeroRow(row_number=row_seq, post_date=txn_date, description=desc))
                    continue

                raw_type = "Payment" if sec_key == "payments_credits" else "Sale"
                rows.append(
                    ParsedRow(
                        row_number=row_seq,
                        txn_date=txn_date,
                        post_date=txn_date,
                        description=desc,
                        amount_cents=app_cents,
                        raw_type=raw_type,
                    )
                )
            elif rows and first_word and first_word.x0 >= desc_x0 - 5 and "ORDER NUMBER" in upper:
                # Attach Amazon Order Number metadata cleanly to the preceding row
                rows[-1].description = f"{rows[-1].description} {raw_txt}".strip()
            elif (
                upper.startswith("YOUR AUTOPAY") or upper.startswith("PAYMENT.") or upper.startswith("PAYMENT FOR THAT")
            ):
                continue
            elif in_activity and section:
                # Check if indented continuation text
                if (
                    rows
                    and first_word
                    and desc_x0 - 5 <= first_word.x0 < amount_x0
                    and not _MONEY_TOKEN_RE.search(raw_txt)
                ):
                    rows[-1].description = f"{rows[-1].description} {raw_txt}".strip()
                else:
                    unparsed_lines.append(f"p{pg.page_number}: {raw_txt}")

    diffs: list[ReconciliationFieldDiff] = []
    checks = [
        ("Payment, Credits", summary_vals.get("payments_credits", 0), section_sums["payments_credits"]),
        ("Purchases", summary_vals.get("purchases", 0), section_sums["purchases"]),
        ("Fees Charged", summary_vals.get("fees", 0), section_sums["fees"]),
        ("Interest Charged", summary_vals.get("interest", 0), section_sums["interest"]),
        ("Cash Advances", summary_vals.get("cash_advances", 0), section_sums["cash_advances"]),
        ("Balance Transfers", summary_vals.get("balance_transfers", 0), section_sums["balance_transfers"]),
    ]
    for label, expected_pdf, parsed_pdf in checks:
        if expected_pdf != parsed_pdf:
            diffs.append(
                ReconciliationFieldDiff(
                    field=label,
                    statement_cents=expected_pdf,
                    parsed_cents=parsed_pdf,
                    diff_cents=parsed_pdf - expected_pdf,
                )
            )

    stmt = StatementSummary(
        period_start=period_start.isoformat(),
        period_end=period_end.isoformat(),
        statement_month=period_end.strftime("%Y-%m"),
        beginning_balance_cents=summary_vals.get("previous_balance"),
        ending_balance_cents=summary_vals.get("new_balance"),
        payments_cents=-summary_vals.get("payments_credits", 0),
        purchases_cents=-summary_vals.get("purchases", 0),
        fees_cents=-summary_vals.get("fees", 0),
        interest_cents=-summary_vals.get("interest", 0),
    )

    return ParseResult(
        file_name=file_name,
        institution="chase_card",
        file_format="pdf",
        account_last_four=last_four,
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
        statement_summary=stmt,
        reconciliation_diffs=diffs,
        unparsed_lines=unparsed_lines,
    )


# ==============================================================================
# 3. DISCOVER IT PDF
# ==============================================================================


def _find_discover_rewards_cutoff_x(lines: list[PdfLine]) -> float:
    for line in lines:
        for w in line.words:
            if w.text.upper().startswith("CASHBACK") and w.x0 > 350.0:
                return w.x0 - 6.0
    return 408.0


def parse_discover_pdf_layout(layout: PdfDocumentLayout, *, file_name: str) -> ParseResult:
    full_text = "\n".join(pg.text for pg in layout.pages)
    last_four_m = re.search(r"ENDING\s*IN\s*(\d{4})", full_text, re.IGNORECASE)
    last_four = last_four_m.group(1) if last_four_m else None

    period_m = _DISCOVER_OPEN_CLOSE_RE.search(full_text)
    if not period_m:
        return ParseResult(
            file_name=file_name,
            institution="discover",
            file_format="pdf",
            account_last_four=last_four,
            errors=[
                ParseError(
                    file_name=file_name,
                    page_number=1,
                    reason="Could not locate Discover OPEN TO CLOSE DATE",
                )
            ],
        )

    period_start = datetime.strptime(period_m.group(1), "%m/%d/%Y").date()
    period_end = datetime.strptime(period_m.group(2), "%m/%d/%Y").date()

    # Account Summary sits in left column of Page 1 (x1 < 290)
    left_lines_p1 = group_words_by_x_crop(layout.pages[0].words, max_x1=290.0)
    summary_vals: dict[str, int] = {}
    in_summary = False
    for line in left_lines_p1:
        txt = line.text.strip()
        upper = txt.upper()
        if "ACCOUNT SUMMARY" in upper:
            in_summary = True
            continue
        if not in_summary:
            continue
        if "CREDIT LINE" in upper:
            break
        m_money = _MONEY_TOKEN_RE.findall(txt)
        if not m_money:
            continue
        val = parse_money_to_cents(m_money[-1])
        if upper.startswith("PREVIOUS BALANCE"):
            summary_vals["previous_balance"] = val
        elif "PAYMENTS" in upper and "CREDITS" in upper:
            summary_vals["payments_credits"] = val
        elif upper.startswith("PURCHASES"):
            summary_vals["purchases"] = val
        elif upper.startswith("BALANCE TRANSFERS"):
            summary_vals["balance_transfers"] = val
        elif upper.startswith("CASH ADVANCES"):
            summary_vals["cash_advances"] = val
        elif upper.startswith("FEES CHARGED"):
            summary_vals["fees"] = val
        elif upper.startswith("INTEREST CHARGED"):
            summary_vals["interest"] = val
        elif upper.startswith("NEW BALANCE"):
            summary_vals["new_balance"] = val

    if "purchases" not in summary_vals or "payments_credits" not in summary_vals:
        return ParseResult(
            file_name=file_name,
            institution="discover",
            file_format="pdf",
            account_last_four=last_four,
            errors=[
                ParseError(
                    file_name=file_name,
                    page_number=1,
                    reason="Could not extract Discover Account Summary totals",
                )
            ],
        )

    rows: list[ParsedRow] = []
    skipped_zero: list[SkippedZeroRow] = []
    errors: list[ParseError] = []
    unparsed_lines: list[str] = []

    section_sums: dict[str, int] = {
        "payments_credits": 0,
        "purchases": 0,
        "fees": 0,
        "interest": 0,
    }
    in_transactions = False
    section = ""
    row_seq = 0
    cat_x0 = 250.0
    amt_x0 = 360.0

    for pg in layout.pages:
        rewards_cutoff = _find_discover_rewards_cutoff_x(pg.lines)
        left_lines = group_words_by_x_crop(pg.words, max_x1=rewards_cutoff)

        for line in left_lines:
            txt = line.text.strip()
            upper = txt.upper()

            # Skip page chrome / header rows
            if line.top < 80.0:
                continue
            if upper == "TRANSACTIONS":
                in_transactions = True
                continue
            if not in_transactions:
                continue
            if upper.startswith("FEES AND INTEREST CHARGED"):
                in_transactions = False
                break
            if upper.startswith("TRANS."):
                continue
            if upper.startswith("DATE"):
                if "PAYMENTSANDCREDITS" in upper or "PAYMENTS AND CREDITS" in upper:
                    section = "payments_credits"
                elif "PURCHASES" in upper:
                    section = "purchases"
                for w in line.words:
                    wu = w.text.upper()
                    if "CATEGORY" in wu:
                        cat_x0 = w.x0 - 5.0
                    elif wu == "AMOUNT":
                        amt_x0 = w.x0 - 20.0
                continue

            first_word = line.words[0] if line.words else None
            if first_word and first_word.x0 < 65.0 and _MMDD_START_RE.match(first_word.text):
                row_seq += 1
                txn_date = _resolve_mmdd_in_period(first_word.text, period_start, period_end)

                if section == "payments_credits":
                    desc_words = [w.text for w in line.words[1:] if w.x0 < amt_x0]
                    cat_val: str | None = "Payments and Credits"
                else:
                    desc_words = [w.text for w in line.words[1:] if w.x0 < cat_x0]
                    cat_words = [w.text for w in line.words if cat_x0 <= w.x0 < amt_x0]
                    cat_val = " ".join(cat_words).strip() or None

                amt_words = [w.text for w in line.words if w.x0 >= amt_x0]
                if not amt_words:
                    errors.append(
                        ParseError(
                            file_name=file_name,
                            row_number=row_seq,
                            page_number=pg.page_number,
                            reason=f"Missing amount on Discover line: {txt}",
                        )
                    )
                    continue
                try:
                    pdf_cents = parse_money_to_cents(amt_words[-1])
                except ValueError as exc:
                    errors.append(
                        ParseError(
                            file_name=file_name,
                            row_number=row_seq,
                            page_number=pg.page_number,
                            reason=str(exc),
                        )
                    )
                    continue

                sec_key = section or ("payments_credits" if pdf_cents < 0 else "purchases")
                section_sums[sec_key] = section_sums.get(sec_key, 0) + pdf_cents

                app_cents = -pdf_cents
                desc = " ".join(desc_words).strip()
                if app_cents == 0:
                    skipped_zero.append(SkippedZeroRow(row_number=row_seq, post_date=txn_date, description=desc))
                    continue

                is_credit_reward = "AUTOMATIC STATEMENT CREDIT" in desc.upper()
                raw_type = "Rewards" if is_credit_reward else ("Payment" if sec_key == "payments_credits" else "Sale")
                rows.append(
                    ParsedRow(
                        row_number=row_seq,
                        txn_date=txn_date,
                        post_date=txn_date,
                        description=desc,
                        amount_cents=app_cents,
                        raw_category="Awards and Rebate Credits" if is_credit_reward else cat_val,
                        raw_type=raw_type,
                    )
                )
            elif rows and first_word and 75.0 <= first_word.x0 < cat_x0:
                # Wrapped description continuation (e.g. "TX") or wallet line ("GOOGLE PAY ENDING IN 4411")
                if not re.match(r"^(?:GOOGLE|APPLE)\s+PAY\s+ENDING\s+IN\s+\d{4}$", upper):
                    rows[-1].description = f"{rows[-1].description} {txt}".strip()
            else:
                unparsed_lines.append(f"p{pg.page_number}: {txt}")

    diffs: list[ReconciliationFieldDiff] = []
    checks = [
        ("Payments and Credits", summary_vals.get("payments_credits", 0), section_sums["payments_credits"]),
        ("Purchases", summary_vals.get("purchases", 0), section_sums["purchases"]),
        ("Fees Charged", summary_vals.get("fees", 0), section_sums["fees"]),
        ("Interest Charged", summary_vals.get("interest", 0), section_sums["interest"]),
    ]
    for label, expected_pdf, parsed_pdf in checks:
        if expected_pdf != parsed_pdf:
            diffs.append(
                ReconciliationFieldDiff(
                    field=label,
                    statement_cents=expected_pdf,
                    parsed_cents=parsed_pdf,
                    diff_cents=parsed_pdf - expected_pdf,
                )
            )

    stmt = StatementSummary(
        period_start=period_start.isoformat(),
        period_end=period_end.isoformat(),
        statement_month=period_end.strftime("%Y-%m"),
        beginning_balance_cents=summary_vals.get("previous_balance"),
        ending_balance_cents=summary_vals.get("new_balance"),
        payments_cents=-summary_vals.get("payments_credits", 0),
        purchases_cents=-summary_vals.get("purchases", 0),
        fees_cents=-summary_vals.get("fees", 0),
        interest_cents=-summary_vals.get("interest", 0),
    )

    return ParseResult(
        file_name=file_name,
        institution="discover",
        file_format="pdf",
        account_last_four=last_four,
        rows=rows,
        skipped_zero_rows=skipped_zero,
        errors=errors,
        statement_summary=stmt,
        reconciliation_diffs=diffs,
        unparsed_lines=unparsed_lines,
    )
