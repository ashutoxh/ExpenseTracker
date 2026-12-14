from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field


class RuleConditions(BaseModel):
    merchant_id: int | None = None
    description_contains: str | None = None
    amount_min_cents: int | None = None  # Compared against abs(amount_cents)
    amount_max_cents: int | None = None  # Compared against abs(amount_cents)
    account_id: int | None = None
    direction: Literal["outflow", "inflow"] | None = None


class RuleActions(BaseModel):
    group_id: int | None = None
    tag_ids: list[int] = Field(default_factory=list)
    kind: Literal["expense", "income", "transfer", "refund", "reimbursement", "unclassified"] | None = None
    merchant_id: int | None = None


@dataclass(frozen=True)
class RuleInput:
    id: int
    name: str
    priority: int
    is_enabled: bool
    conditions: RuleConditions
    actions: RuleActions


@dataclass(frozen=True)
class ClassifiableLine:
    account_id: int
    amount_cents: int
    raw_description: str
    merchant_id: int | None
    kind: str
    group_id: int
    manual_group_lock: bool = False
    manual_kind_lock: bool = False


def rule_matches(cond: RuleConditions, line: ClassifiableLine) -> bool:
    if cond.account_id is not None and line.account_id != cond.account_id:
        return False
    if cond.merchant_id is not None and line.merchant_id != cond.merchant_id:
        return False
    if cond.description_contains:
        needle = cond.description_contains.strip().upper()
        if needle and needle not in line.raw_description.upper():
            return False
    abs_amt = abs(line.amount_cents)
    if cond.amount_min_cents is not None and abs_amt < cond.amount_min_cents:
        return False
    if cond.amount_max_cents is not None and abs_amt > cond.amount_max_cents:
        return False
    if cond.direction == "outflow" and line.amount_cents >= 0:
        return False
    return not (cond.direction == "inflow" and line.amount_cents <= 0)


@dataclass
class RuleEvalResult:
    group_id: int
    kind: str
    merchant_id: int | None
    tag_ids: list[int]
    matched_rule_ids: list[int]


def evaluate_rules(
    rules: list[RuleInput],
    line: ClassifiableLine,
) -> RuleEvalResult:
    """Evaluate enabled rules in ascending priority order without overriding manual locks."""
    ordered = sorted((r for r in rules if r.is_enabled), key=lambda r: (r.priority, r.id))
    group_id = line.group_id
    kind = line.kind
    merchant_id = line.merchant_id
    tag_ids: list[int] = []
    matched_rule_ids: list[int] = []

    group_set_by_rule = False
    kind_set_by_rule = False
    merchant_set_by_rule = False

    for rule in ordered:
        current_view = ClassifiableLine(
            account_id=line.account_id,
            amount_cents=line.amount_cents,
            raw_description=line.raw_description,
            merchant_id=merchant_id,
            kind=kind,
            group_id=group_id,
            manual_group_lock=line.manual_group_lock,
            manual_kind_lock=line.manual_kind_lock,
        )
        if not rule_matches(rule.conditions, current_view):
            continue
        matched_rule_ids.append(rule.id)

        if rule.actions.merchant_id is not None and not merchant_set_by_rule:
            merchant_id = rule.actions.merchant_id
            merchant_set_by_rule = True

        if rule.actions.group_id is not None and not line.manual_group_lock and not group_set_by_rule:
            group_id = rule.actions.group_id
            group_set_by_rule = True

        if rule.actions.kind is not None and not line.manual_kind_lock and not kind_set_by_rule:
            kind = rule.actions.kind
            kind_set_by_rule = True

        for tid in rule.actions.tag_ids:
            if tid not in tag_ids:
                tag_ids.append(tid)

    return RuleEvalResult(
        group_id=group_id,
        kind=kind,
        merchant_id=merchant_id,
        tag_ids=tag_ids,
        matched_rule_ids=matched_rule_ids,
    )
