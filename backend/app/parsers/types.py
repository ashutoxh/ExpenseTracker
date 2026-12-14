from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

InstitutionType = Literal["chase_card", "chase_checking", "discover"]
FileFormatType = Literal["qfx", "csv", "pdf"]


class ParseError(BaseModel):
    file_name: str
    row_number: int | None = None
    page_number: int | None = None
    reason: str


class SkippedZeroRow(BaseModel):
    row_number: int
    post_date: str
    description: str


class ReconciliationFieldDiff(BaseModel):
    field: str
    statement_cents: int
    parsed_cents: int
    diff_cents: int


class StatementSummary(BaseModel):
    period_start: str
    period_end: str
    statement_month: str  # YYYY-MM from period_end
    beginning_balance_cents: int | None = None
    ending_balance_cents: int | None = None
    payments_cents: int | None = None
    purchases_cents: int | None = None
    fees_cents: int | None = None
    interest_cents: int | None = None
    deposits_cents: int | None = None
    withdrawals_cents: int | None = None


class ParsedRow(BaseModel):
    row_number: int
    txn_date: str  # YYYY-MM-DD
    post_date: str  # YYYY-MM-DD
    description: str
    amount_cents: int  # Negative = money out, Positive = money in
    raw_category: str | None = None
    raw_type: str | None = None
    fitid: str | None = None


class ParseResult(BaseModel):
    file_name: str
    institution: InstitutionType
    file_format: FileFormatType
    account_last_four: str | None = None
    rows: list[ParsedRow] = Field(default_factory=list)
    skipped_zero_rows: list[SkippedZeroRow] = Field(default_factory=list)
    errors: list[ParseError] = Field(default_factory=list)
    statement_summary: StatementSummary | None = None
    reconciliation_diffs: list[ReconciliationFieldDiff] = Field(default_factory=list)
    unparsed_lines: list[str] = Field(default_factory=list)
    fitids_valid: bool = True
