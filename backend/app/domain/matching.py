from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

# Strict card-side payment evidence (explicitly excludes AUTOMATIC STATEMENT CREDIT / cashback)
_CARD_PAYMENT_RE = re.compile(
    r"(?:PAYMENT\s+THANK\s+YOU|INTERNET\s+PAYMENT\s*-\s*THANK\s+YOU|"
    r"AUTOMATIC\s+PAYMENT|DIRECTPAY\s+PAYMENT|CARD\s+AUTOPAY)",
    re.IGNORECASE,
)

# Strict checking-side card-payment evidence (never matches Venmo/Zelle/payroll)
_CHECKING_CARD_PAYMENT_RE = re.compile(
    r"(?:PAYMENT\s+TO\s+CHASE\s+CARD|CHASE\s+CREDIT\s+CRD|DISCOVER\s+E-?PAYMENT|"
    r"CARDMEMBER\s+SERV|AUTOPAY\s+DISCOVER|ONLINE\s+PAYMENT\s+TO\s+CREDIT\s+CARD)",
    re.IGNORECASE,
)

_CARD_REWARD_CREDIT_RE = re.compile(
    r"(?:AUTOMATIC\s+STATEMENT\s+CREDIT|CASHBACK\s+BONUS|REWARD\s+CREDIT)",
    re.IGNORECASE,
)

_LAST_FOUR_RE = re.compile(r"\b(\d{4})\b")


def is_card_payment_evidence(raw_description: str, raw_type: str | None) -> bool:
    """Return True iff a credit card inflow carries explicit payment evidence."""
    if _CARD_REWARD_CREDIT_RE.search(raw_description):
        return False
    if raw_type and raw_type.strip().lower() == "payment":
        return True
    return bool(_CARD_PAYMENT_RE.search(raw_description))


def is_checking_card_payment_evidence(raw_description: str) -> bool:
    """Return True iff a checking outflow carries explicit credit card payment evidence."""
    return bool(_CHECKING_CARD_PAYMENT_RE.search(raw_description))


def is_reward_statement_credit(raw_description: str, raw_category: str | None) -> bool:
    if _CARD_REWARD_CREDIT_RE.search(raw_description):
        return True
    return bool(raw_category and "AWARDS AND REBATE" in raw_category.upper())


def extract_mentioned_last_four(raw_description: str) -> set[str]:
    return set(_LAST_FOUR_RE.findall(raw_description))


@dataclass(frozen=True)
class TransferSide:
    txn_id: int
    account_id: int
    account_type: str  # 'checking' | 'credit_card'
    account_last_four: str | None
    institution: str
    post_date: str
    amount_cents: int
    raw_description: str
    raw_type: str | None


def pair_card_payments(
    checking_outflows: list[TransferSide],
    card_inflows: list[TransferSide],
    *,
    max_days: int = 7,
) -> list[tuple[int, int]]:
    """Pair checking card-payment outflows with credit-card payment inflows.

    Requires BOTH:
    - checking-side card-payment description evidence (never Venmo/Zelle)
    - card-side payment evidence (never merchant refund or reward credit)
    Matches equal opposite amounts within ±max_days, 1-to-1 closest date (preferring matching last-4).
    Returns list of (checking_txn_id, card_txn_id).
    """
    valid_checking = [
        c for c in checking_outflows if c.amount_cents < 0 and is_checking_card_payment_evidence(c.raw_description)
    ]
    valid_cards = [
        k for k in card_inflows if k.amount_cents > 0 and is_card_payment_evidence(k.raw_description, k.raw_type)
    ]

    candidates: list[tuple[int, int, int, int]] = []
    for chk in valid_checking:
        chk_date = date.fromisoformat(chk.post_date)
        chk_fours = extract_mentioned_last_four(chk.raw_description)
        chk_upper = chk.raw_description.upper()
        for crd in valid_cards:
            if chk.amount_cents + crd.amount_cents != 0:
                continue
            # Institution consistency if checking description explicitly names Discover or Chase
            if "DISCOVER" in chk_upper and crd.institution != "discover":
                continue
            if "CHASE" in chk_upper and crd.institution != "chase_card":
                continue
            crd_date = date.fromisoformat(crd.post_date)
            diff_days = abs((chk_date - crd_date).days)
            if diff_days > max_days:
                continue
            last_four_penalty = 0 if (crd.account_last_four and crd.account_last_four in chk_fours) else 1
            candidates.append((diff_days, last_four_penalty, chk.txn_id, crd.txn_id))

    candidates.sort()
    pairs: list[tuple[int, int]] = []
    used_chk: set[int] = set()
    used_crd: set[int] = set()
    for _, _, chk_id, crd_id in candidates:
        if chk_id in used_chk or crd_id in used_crd:
            continue
        pairs.append((chk_id, crd_id))
        used_chk.add(chk_id)
        used_crd.add(crd_id)
    return pairs


@dataclass(frozen=True)
class PurchaseCandidate:
    txn_id: int
    account_id: int
    merchant_id: int | None
    post_date: str
    amount_cents: int  # negative
    group_id: int
    is_split: bool
    always_review: bool


@dataclass(frozen=True)
class RefundMatchDecision:
    matched_purchase_id: int | None
    inherited_group_id: int | None
    auto_link: bool
    suggested_purchase_ids: list[int]


def match_refund_to_purchase(
    *,
    account_id: int,
    merchant_id: int | None,
    refund_post_date: str,
    refund_amount_cents: int,  # positive
    purchases: list[PurchaseCandidate],
    max_days: int = 120,
) -> RefundMatchDecision:
    """Match a card refund to an earlier purchase at the same account & merchant within 120 days.

    Policy:
    - Exact amount match first.
    - If single exact match exists on an unsplit purchase and merchant is NOT always_review (e.g. Amazon),
      auto-link and inherit group.
    - Otherwise (Amazon, split purchase, ambiguous exact ties, or non-exact amount),
      do not auto-link — send to Inbox with suggested candidates.
    """
    if merchant_id is None or refund_amount_cents <= 0:
        return RefundMatchDecision(None, None, False, [])

    ref_date = date.fromisoformat(refund_post_date)
    eligible: list[tuple[int, PurchaseCandidate]] = []
    for p in purchases:
        if p.account_id != account_id or p.merchant_id != merchant_id or p.amount_cents >= 0:
            continue
        p_date = date.fromisoformat(p.post_date)
        delta = (ref_date - p_date).days
        if 0 <= delta <= max_days:
            eligible.append((delta, p))

    if not eligible:
        return RefundMatchDecision(None, None, False, [])

    exact = [(delta, p) for delta, p in eligible if abs(p.amount_cents) == refund_amount_cents]
    exact.sort(key=lambda item: item[0])

    if len(exact) >= 1:
        _, best = exact[0]
        # Auto-link only when single unambiguous exact match on unsplit non-always_review merchant
        # (if multiple exact purchases exist, only auto-link if one is clearly closer or skip auto)
        can_auto = len(exact) == 1 and not best.is_split and not best.always_review
        if can_auto:
            return RefundMatchDecision(
                matched_purchase_id=best.txn_id,
                inherited_group_id=best.group_id,
                auto_link=True,
                suggested_purchase_ids=[best.txn_id],
            )
        return RefundMatchDecision(
            matched_purchase_id=None,
            inherited_group_id=None,
            auto_link=False,
            suggested_purchase_ids=[p.txn_id for _, p in exact[:3]],
        )

    # Non-exact amount: rank by closest amount >= refund, then closest date; always go to Inbox
    eligible.sort(
        key=lambda item: (
            0 if abs(item[1].amount_cents) >= refund_amount_cents else 1,
            abs(abs(item[1].amount_cents) - refund_amount_cents),
            item[0],
        )
    )
    return RefundMatchDecision(
        matched_purchase_id=None,
        inherited_group_id=None,
        auto_link=False,
        suggested_purchase_ids=[p.txn_id for _, p in eligible[:3]],
    )


@dataclass(frozen=True)
class TemplateMatcherItem:
    id: int
    name: str
    expected_amount_cents: int
    due_day: int
    recurrence: str
    target_month: str | None
    match_merchant_id: int | None
    match_description_contains: str | None
    amount_tolerance_cents: int
    date_window_days: int
    effective_from_month: str = "0000-00"
    effective_to_month: str | None = None
    anchor_date: str | None = None


@dataclass(frozen=True)
class TemplateTxnCandidate:
    txn_id: int
    effective_month: str
    txn_date: str
    amount_cents: int  # negative for bills
    merchant_id: int | None
    raw_description: str
    kind: str


def bill_dates(
    month: str,
    recurrence: str,
    due_day: int,
    *,
    target_month: str | None,
    anchor_date: str | None,
) -> list[date]:
    """Expand one calendar month. The caller checks the template's active range."""
    first = date.fromisoformat(f"{month}-01")
    last_day = calendar.monthrange(first.year, first.month)[1]
    if recurrence == "one_time" and target_month != month:
        return []
    if recurrence in ("weekly", "yearly"):
        if not anchor_date:
            raise ValueError("Specify the first due date for this bill")
        anchor = date.fromisoformat(anchor_date)
        if anchor > first.replace(day=last_day):
            return []
        if recurrence == "weekly":
            day = max(first, anchor)
            day += timedelta(days=(anchor.weekday() - day.weekday()) % 7)
            return [day.replace(day=n) for n in range(day.day, last_day + 1, 7)]
        if anchor.month != first.month:
            return []
    return [first.replace(day=min(due_day, last_day))]


def matching_bill_date(item: TemplateMatcherItem, txn: TemplateTxnCandidate) -> str | None:
    """Nearest scheduled occurrence within both tolerances and the effective month."""
    if txn.kind != "expense" or txn.amount_cents >= 0 or txn.effective_month < item.effective_from_month:
        return None
    if item.effective_to_month is not None and txn.effective_month > item.effective_to_month:
        return None
    needle = (item.match_description_contains or "").strip().upper()
    if item.match_merchant_id is None and not needle:
        return None
    if item.match_merchant_id is not None and txn.merchant_id != item.match_merchant_id:
        return None
    if needle and needle not in txn.raw_description.upper():
        return None
    if abs(abs(txn.amount_cents) - item.expected_amount_cents) > item.amount_tolerance_cents:
        return None
    dates = bill_dates(
        txn.effective_month,
        item.recurrence,
        item.due_day,
        target_month=item.target_month,
        anchor_date=item.anchor_date,
    )
    if not dates:
        return None
    txn_dt = date.fromisoformat(txn.txn_date)
    nearest = min(dates, key=lambda day: abs((txn_dt - day).days))
    return nearest.isoformat() if abs((txn_dt - nearest).days) <= item.date_window_days else None


def transaction_matches_template(item: TemplateMatcherItem, txn: TemplateTxnCandidate) -> bool:
    return matching_bill_date(item, txn) is not None
