from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.domain.rules import RuleActions, RuleConditions
from app.parsers.types import (
    FileFormatType,
    InstitutionType,
    ParseError,
    ReconciliationFieldDiff,
    SkippedZeroRow,
    StatementSummary,
)

TxnKind = Literal["expense", "income", "transfer", "refund", "reimbursement", "unclassified"]
StatusLevel = Literal["good", "warn", "bad", "none"]
AccountInstitutionType = Literal["chase_card", "chase_checking", "discover", "manual"]


class AccountOut(BaseModel):
    id: int
    name: str
    institution: AccountInstitutionType
    account_type: Literal["credit_card", "checking", "cash", "savings"]
    last_four: str | None
    is_active: bool


class TagOut(BaseModel):
    id: int
    name: str


class GroupOut(BaseModel):
    id: int
    section_id: int
    section_name: str
    name: str
    sort_order: int
    is_unsorted: bool
    monthly_cap_cents: int | None
    archived_at: str | None = None


class SectionOut(BaseModel):
    id: int
    name: str
    sort_order: int
    is_system: bool
    monthly_cap_cents: int | None
    archived_at: str | None = None
    groups: list[GroupOut]


class SectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    monthly_cap_cents: int | None = Field(default=None, gt=0)


class SectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    monthly_cap_cents: int | None = None
    clear_cap: bool = False


class GroupCreate(BaseModel):
    section_id: int | None = None
    new_section_name: str | None = Field(default=None, min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    monthly_cap_cents: int | None = Field(default=None, gt=0)


class GroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    section_id: int | None = None
    monthly_cap_cents: int | None = None
    clear_cap: bool = False


class MerchantOut(BaseModel):
    id: int
    canonical_name: str
    default_group_id: int | None
    default_group_name: str | None
    always_review: bool
    aliases: list[str]
    all_time_spent_cents: int
    txn_count: int


class MerchantUpdate(BaseModel):
    canonical_name: str | None = Field(default=None, min_length=1, max_length=120)
    default_group_id: int | None = None
    clear_default_group: bool = False
    always_review: bool | None = None


class MerchantMergeRequest(BaseModel):
    source_merchant_id: int
    target_merchant_id: int


class PreviewRowOut(BaseModel):
    row_number: int
    txn_date: str
    post_date: str
    description: str
    clean_merchant: str
    amount_cents: int
    raw_category: str | None
    raw_type: str | None
    fitid: str | None
    fingerprint: str
    dedup_status: Literal["new", "exact_duplicate", "possible_duplicate"]
    possible_duplicate_of_txn_id: int | None = None
    possible_duplicate_reason: str | None = None
    predicted_kind: TxnKind
    predicted_group_id: int
    predicted_group_name: str
    suggested_group_id: int | None = None
    suggested_group_name: str | None = None
    needs_review: bool
    review_reason: str | None = None


class ImportPreviewResponse(BaseModel):
    preview_token: str
    file_name: str
    file_sha256: str
    already_imported_batch_id: int | None = None
    institution: InstitutionType
    file_format: FileFormatType
    account_id: int
    account_name: str
    fitids_valid: bool
    can_commit: bool
    block_reason: str | None = None
    statement_summary: StatementSummary | None = None
    reconciliation_diffs: list[ReconciliationFieldDiff] = Field(default_factory=list)
    unparsed_lines: list[str] = Field(default_factory=list)
    errors: list[ParseError] = Field(default_factory=list)
    skipped_zero_rows: list[SkippedZeroRow] = Field(default_factory=list)
    rows: list[PreviewRowOut] = Field(default_factory=list)
    counts: dict[str, int]


class ImportCommitRequest(BaseModel):
    preview_token: str


class ImportBatchOut(BaseModel):
    id: int
    account_id: int
    account_name: str
    file_name: str
    file_format: FileFormatType
    row_count: int
    imported_count: int
    duplicate_count: int
    skipped_zero_count: int
    status: Literal["active", "undone"]
    statement_reconciled_status: str | None = None
    created_at: str


class ImportCommitResponse(BaseModel):
    batch: ImportBatchOut
    new_inbox_count: int
    matched_transfers_count: int
    matched_refunds_count: int
    matched_templates_count: int


class SplitItemIn(BaseModel):
    id: int | None = None
    amount_cents: int
    group_id: int
    kind: TxnKind = "expense"
    effective_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    note: str = ""
    tags: list[str] | None = None


class SplitOut(BaseModel):
    id: int
    amount_cents: int
    group_id: int
    group_name: str
    section_id: int
    section_name: str
    kind: TxnKind
    effective_month: str
    note: str
    tags: list[TagOut]


class LineLinkSummary(BaseModel):
    link_id: int
    link_type: str
    target_txn_id: int | None
    template_item_id: int | None
    status: str
    label: str
    target_date: str | None = None
    target_description: str | None = None
    target_amount_cents: int | None = None
    target_account: str | None = None
    target_format: str | None = None


class TransactionLineOut(BaseModel):
    line_id: str
    transaction_id: int
    split_id: int | None
    account_id: int
    account_name: str
    import_batch_id: int | None
    source: Literal["import", "manual"]
    source_format: str
    raw_description: str
    txn_date: str
    post_date: str
    effective_month: str
    amount_cents: int
    parent_amount_cents: int
    kind: TxnKind
    group_id: int
    group_name: str
    section_id: int
    section_name: str
    merchant_id: int | None
    merchant_name: str | None
    is_split: bool
    needs_review: bool
    review_reason: str | None
    suggested_group_id: int | None
    suggested_group_name: str | None
    resolution_status: Literal["active", "pending_duplicate", "superseded"]
    note: str
    lent_to: str | None = None
    lent_amount_cents: int | None = None
    lent_settled_cents: int = 0
    lent_remaining_cents: int = 0
    tags: list[TagOut]
    splits: list[SplitOut]
    links: list[LineLinkSummary]


class TransactionUpdateIn(BaseModel):
    group_id: int | None = None
    kind: TxnKind | None = None
    effective_month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    note: str | None = None
    tags: list[str] | None = None
    needs_review: bool | None = None
    apply_to_similar: bool = False
    lent_to: str | None = Field(default=None, max_length=120)
    lent_amount_cents: int | None = Field(default=None, gt=0)
    clear_lent: bool = False


class ManualTransactionCreateIn(BaseModel):
    account_id: int | None = None
    txn_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    description: str = Field(min_length=1, max_length=200)
    amount_cents: int = Field(gt=0)
    kind: Literal["expense", "income", "refund", "reimbursement"] = "expense"
    group_id: int | None = None
    merchant_name: str | None = Field(default=None, max_length=120)
    note: str = ""
    tags: list[str] = Field(default_factory=list)
    lent_to: str | None = Field(default=None, max_length=120)
    lent_amount_cents: int | None = Field(default=None, gt=0)


class RecordPaybackIn(BaseModel):
    amount_cents: int | None = Field(default=None, gt=0)
    paid_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    account_id: int | None = None
    existing_txn_id: int | None = None
    note: str = ""


class PaybackResultOut(BaseModel):
    lent_transaction: TransactionLineOut
    payback_transaction: TransactionLineOut


class SimilarPreviewOut(BaseModel):
    matching_count: int
    merchant_id: int | None
    merchant_name: str | None
    description_pattern: str


class BulkUpdateIn(BaseModel):
    transaction_ids: list[int] = Field(min_length=1)
    group_id: int | None = None
    kind: TxnKind | None = None
    add_tags: list[str] = Field(default_factory=list)
    mark_reviewed: bool = False


class ResolveDuplicateIn(BaseModel):
    action: Literal["keep_both", "discard_incoming"]


class ResolveTemplateMergeIn(BaseModel):
    action: Literal["merge_into_import", "keep_separate"]
    link_id: int


class SplitReplaceIn(BaseModel):
    splits: list[SplitItemIn] = Field(min_length=2)
    mark_reviewed: bool = True


class RuleOut(BaseModel):
    id: int
    name: str
    priority: int
    is_enabled: bool
    conditions: RuleConditions
    actions: RuleActions
    hit_count: int


class RuleCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    priority: int = 100
    is_enabled: bool = True
    conditions: RuleConditions
    actions: RuleActions
    apply_now: bool = False


class RuleUpdateIn(BaseModel):
    name: str | None = None
    priority: int | None = None
    is_enabled: bool | None = None
    conditions: RuleConditions | None = None
    actions: RuleActions | None = None


class RuleDryRunIn(RuleConditions):
    actions: RuleActions | None = None


class DryRunMatchOut(BaseModel):
    transaction_id: int
    txn_date: str
    raw_description: str
    amount_cents: int
    current_group_name: str
    manual_locked: bool
    would_update: bool


class RuleDryRunOut(BaseModel):
    total_matches: int
    would_update_count: int
    matches: list[DryRunMatchOut]


BillRecurrence = Literal["monthly", "weekly", "yearly", "one_time"]


class TemplateItemCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    group_id: int
    expected_amount_cents: int = Field(gt=0)
    due_day: int = Field(ge=1, le=31)
    recurrence: BillRecurrence = "monthly"
    anchor_date: str | None = None
    target_month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    effective_from_month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    match_merchant_id: int | None = None
    match_description_contains: str | None = None
    amount_tolerance_cents: int = Field(default=500, ge=0)
    date_window_days: int = Field(default=5, ge=0)


class TemplateItemUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    group_id: int | None = None
    expected_amount_cents: int | None = Field(default=None, gt=0)
    due_day: int | None = Field(default=None, ge=1, le=31)
    recurrence: BillRecurrence | None = None
    anchor_date: str | None = None
    target_month: str | None = None
    match_merchant_id: int | None = None
    match_description_contains: str | None = None
    clear_match_merchant: bool = False
    clear_match_description: bool = False
    amount_tolerance_cents: int | None = Field(default=None, ge=0)
    date_window_days: int | None = Field(default=None, ge=0)
    is_active: bool | None = None
    effective_month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    edit_scope: Literal["from_month", "all"] = "all"


class TemplateChecklistRowOut(BaseModel):
    id: int
    name: str
    group_id: int
    group_name: str
    section_id: int
    section_name: str
    expected_amount_cents: int
    actual_amount_cents: int | None
    due_day: int
    due_date: str
    recurrence: BillRecurrence
    anchor_date: str | None = None
    target_month: str | None
    effective_from_month: str = "0000-00"
    effective_to_month: str | None = None
    status: Literal["paid", "due", "overdue", "skipped"]
    matched_txn_id: int | None
    matched_txn_source: str | None
    matched_txn_date: str | None = None
    match_merchant_id: int | None
    match_description_contains: str | None
    amount_tolerance_cents: int
    date_window_days: int


class EndedTemplateItemOut(BaseModel):
    id: int
    name: str
    group_id: int
    group_name: str
    section_name: str
    expected_amount_cents: int
    due_day: int
    recurrence: BillRecurrence
    effective_from_month: str
    effective_to_month: str | None


class MarkTemplatePaidIn(BaseModel):
    occurrence_date: str | None = None
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    actual_amount_cents: int | None = Field(default=None, gt=0)
    paid_date: str | None = None
    account_id: int | None = None
    note: str = ""


class MonthGoalIn(BaseModel):
    month: str = Field(pattern=r"^(default|\d{4}-(0[1-9]|1[0-2]))$")
    spending_goal_cents: int | None = Field(default=None, gt=0)
    savings_target_cents: int | None = Field(default=None, ge=0)


class BudgetCapIn(BaseModel):
    cap_cents: int | None = Field(gt=0)


class MonthGoalOut(BaseModel):
    is_overridden: bool
    month: str
    spending_goal_cents: int | None
    savings_target_cents: int | None


class GroupSummaryRowOut(BaseModel):
    is_overridden: bool
    group_id: int
    group_name: str
    section_id: int
    section_name: str
    is_unsorted: bool
    cap_cents: int | None
    spent_cents: int
    left_cents: int | None
    last_month_spent_cents: int
    mom_delta_cents: int
    status: StatusLevel


class SectionSummaryRowOut(BaseModel):
    is_overridden: bool
    section_id: int
    section_name: str
    cap_cents: int | None
    spent_cents: int
    left_cents: int | None
    last_month_spent_cents: int
    mom_delta_cents: int
    status: StatusLevel
    groups: list[GroupSummaryRowOut]


class DailyPacePoint(BaseModel):
    day: int
    date: str
    cumulative_spent_cents: int
    goal_pace_cents: int | None
    projected_spent_cents: int | None = None


class DashboardSummaryOut(BaseModel):
    month: str
    income_cents: int
    spending_cents: int
    net_savings_cents: int
    unsorted_cents: int
    unsorted_pct: float
    unsorted_warning: bool
    inbox_count: int
    spending_goal_cents: int | None
    savings_target_cents: int | None
    projected_spending_cents: int
    projected_net_savings_cents: int
    spending_status: StatusLevel
    projected_spending_status: StatusLevel
    savings_status: StatusLevel
    projected_crossing_date: str | None
    unpaid_template_due_cents: int
    days_in_month: int
    elapsed_days: int
    days_left: int
    pace_today_cents: int | None = None
    pace_delta_cents: int | None = None
    owed_to_you_cents: int = 0
    open_lent_count: int = 0
    inbox_breakdown: dict[str, int] = Field(default_factory=dict)
    sections: list[SectionSummaryRowOut]
    daily_pace: list[DailyPacePoint]
    template_checklist: list[TemplateChecklistRowOut]


class YearlyMonthRowOut(BaseModel):
    month: str
    income_cents: int
    spending_cents: int
    net_savings_cents: int
    spending_goal_cents: int | None
    savings_target_cents: int | None
    goal_delta_cents: int | None
    spending_status: StatusLevel
    savings_status: StatusLevel
    mom_spending_delta_cents: int | None
    txn_count: int


class YearlyGroupRowOut(BaseModel):
    group_id: int
    group_name: str
    section_id: int
    section_name: str
    is_archived: bool
    total_spent_cents: int
    monthly_avg_cents: int
    share_pct: float
    monthly_cents: list[int]


class YearlySectionRowOut(BaseModel):
    section_id: int
    section_name: str
    is_archived: bool
    total_spent_cents: int
    monthly_avg_cents: int
    share_pct: float
    monthly_cents: list[int]
    groups: list[YearlyGroupRowOut]


class YearlyAnalyticsOut(BaseModel):
    year: int
    available_years: list[int]
    total_income_cents: int
    total_spending_cents: int
    total_net_savings_cents: int
    active_months_count: int
    avg_monthly_spending_cents: int
    avg_monthly_income_cents: int
    savings_rate_pct: float | None
    months_under_goal: int
    months_with_goal: int
    highest_spend_month: str | None
    lowest_spend_month: str | None
    months: list[YearlyMonthRowOut]
    sections: list[YearlySectionRowOut]


class EntityMonthlyBar(BaseModel):
    month: str
    amount_cents: int
    count: int


class EntityAnalyticsOut(BaseModel):
    entity_type: Literal["merchant", "group", "tag"]
    id: int
    name: str
    all_time_cents: int
    total_count: int
    average_cents: int
    monthly_cap_cents: int | None = None
    monthly_bars: list[EntityMonthlyBar]
    lines: list[TransactionLineOut]


class RadarCandidateOut(BaseModel):
    merchant_id: int
    merchant_name: str
    group_id: int
    group_name: str
    cadence: Literal["weekly", "monthly", "yearly"]
    occurrence_count: int
    last_date: str
    next_expected_date: str
    last_amount_cents: int
    typical_amount_cents: int
    monthly_cost_cents: int
    yearly_cost_cents: int
    price_increase: bool
    previous_amount_cents: int | None
    missed_charge: bool


class BackupOut(BaseModel):
    id: str
    bucket: str
    file_name: str
    size_bytes: int
    created_at: str
