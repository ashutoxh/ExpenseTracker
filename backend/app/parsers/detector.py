from __future__ import annotations

import csv
import io

from app.parsers.chase_csv import (
    CHASE_CARD_HEADERS,
    CHASE_CHECKING_HEADERS,
    parse_chase_card_csv,
    parse_chase_checking_csv,
)
from app.parsers.chase_qfx import parse_chase_qfx
from app.parsers.discover_csv import DISCOVER_CSV_HEADERS, parse_discover_csv
from app.parsers.pdf_layout import PdfDocumentLayout, extract_pdf_layout
from app.parsers.pdf_statements import (
    parse_chase_amazon_pdf_layout,
    parse_chase_checking_pdf_layout,
    parse_discover_pdf_layout,
)
from app.parsers.types import ParseError, ParseResult


def parse_pdf_from_layout(layout: PdfDocumentLayout, *, file_name: str) -> ParseResult:
    """Detect statement institution from extracted PDF layout and dispatch to its parser."""
    full_text = "\n".join(pg.text for pg in layout.pages)
    upper = full_text.upper()

    if "CHECKING SUMMARY" in upper and "JPMORGAN CHASE" in upper:
        return parse_chase_checking_pdf_layout(layout, file_name=file_name)
    if "AMAZON VISA" in upper or "WWW.CHASE.COM/AMAZON" in upper:
        return parse_chase_amazon_pdf_layout(layout, file_name=file_name)
    if "DISCOVER" in upper and "ACCOUNT SUMMARY" in upper and "TRANSACTIONS" in upper:
        return parse_discover_pdf_layout(layout, file_name=file_name)

    return ParseResult(
        file_name=file_name,
        institution="chase_checking",
        file_format="pdf",
        errors=[
            ParseError(
                file_name=file_name,
                page_number=1,
                reason="Unrecognized PDF statement layout (expected Chase Checking, Chase Amazon Visa, or Discover It)",
            )
        ],
    )


def parse_statement_bytes(raw_bytes: bytes, *, file_name: str) -> ParseResult:
    """Detect bank, account, and file format from content and parse strictly."""
    if not raw_bytes:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="csv",
            errors=[ParseError(file_name=file_name, row_number=1, reason="Uploaded file is empty")],
        )

    # PDF magic bytes
    if raw_bytes.lstrip().startswith(b"%PDF"):
        try:
            layout = extract_pdf_layout(raw_bytes)
        except Exception as exc:
            return ParseResult(
                file_name=file_name,
                institution="chase_checking",
                file_format="pdf",
                errors=[
                    ParseError(
                        file_name=file_name,
                        page_number=1,
                        reason=f"Failed to read PDF layout: {exc}",
                    )
                ],
            )
        return parse_pdf_from_layout(layout, file_name=file_name)

    # Text-based formats (QFX/OFX or CSV)
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text = raw_bytes.decode("cp1252", errors="replace")

    head_upper = text[:500].upper()
    if "<OFX>" in head_upper or "OFXHEADER:" in head_upper:
        return parse_chase_qfx(raw_bytes, file_name=file_name)

    # CSV exact header detection
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration:
        return ParseResult(
            file_name=file_name,
            institution="chase_checking",
            file_format="csv",
            errors=[ParseError(file_name=file_name, row_number=1, reason="Empty file")],
        )

    if header == CHASE_CARD_HEADERS:
        return parse_chase_card_csv(text, file_name=file_name)
    if header == CHASE_CHECKING_HEADERS or (
        len(header) == len(CHASE_CHECKING_HEADERS) + 1 and header[-1] == "" and header[:-1] == CHASE_CHECKING_HEADERS
    ):
        return parse_chase_checking_csv(text, file_name=file_name)
    if header == DISCOVER_CSV_HEADERS:
        return parse_discover_csv(text, file_name=file_name)

    return ParseResult(
        file_name=file_name,
        institution="chase_checking",
        file_format="csv",
        errors=[
            ParseError(
                file_name=file_name,
                row_number=1,
                reason=(
                    f"Unsupported file format or unknown CSV header signature: {header!r}. "
                    f"Expected Chase Card CSV, Chase Checking CSV, Discover CSV, QFX, or statement PDF."
                ),
            )
        ],
    )
