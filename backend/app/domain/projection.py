from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

StatusLevel = Literal["good", "warn", "bad", "none"]


def compute_cap_status(actual_cents: int, cap_cents: int | None) -> tuple[StatusLevel, float | None, int | None]:
    """Return (status, pct_used, over_cents).

    < 80% -> good, 80..100% -> warn, > 100% -> bad.
    """
    if cap_cents is None or cap_cents <= 0:
        return ("none", None, None)
    pct = (actual_cents / cap_cents) * 100.0
    over = actual_cents - cap_cents
    if over > 0:
        return ("bad", round(pct, 1), over)
    if pct >= 80.0:
        return ("warn", round(pct, 1), over)
    return ("good", round(pct, 1), over)


@dataclass(frozen=True)
class MonthProjectionResult:
    month: str
    days_in_month: int
    elapsed_days: int
    days_left: int
    spent_so_far_cents: int
    income_so_far_cents: int
    net_savings_so_far_cents: int
    variable_spent_so_far_cents: int
    unpaid_template_due_cents: int
    blended_daily_variable_cents: int
    projected_spending_cents: int
    projected_net_savings_cents: int
    spending_goal_cents: int | None
    savings_target_cents: int | None
    spending_status: StatusLevel
    projected_spending_status: StatusLevel
    savings_status: StatusLevel
    projected_crossing_date: str | None


def compute_month_projection(
    *,
    month: str,
    as_of_date: date,
    spent_so_far_cents: int,
    income_so_far_cents: int,
    variable_spent_so_far_cents: int,
    unpaid_template_due_cents: int,
    trailing_3mo_daily_variable_cents: float,
    spending_goal_cents: int | None,
    savings_target_cents: int | None,
) -> MonthProjectionResult:
    """Compute monthly spending & savings projection.

    Formula:
      projected_spending = spent_so_far + unpaid_template_bills_due + round(blended_daily_variable * days_left)
    During days 1..7 of an active month, daily variable average blends
    (day/7) * current_month_daily_variable + (1 - day/7) * trailing_3mo_daily_variable.
    For completed past months (days_left == 0), projected_spending == spent_so_far.
    """
    year_str, month_str = month.split("-")
    year, mon = int(year_str), int(month_str)
    days_in_month = calendar.monthrange(year, mon)[1]
    month_start = date(year, mon, 1)
    month_end = date(year, mon, days_in_month)

    if as_of_date < month_start:
        elapsed_days = 0
        days_left = days_in_month
    elif as_of_date >= month_end:
        elapsed_days = days_in_month
        days_left = 0
    else:
        elapsed_days = as_of_date.day
        days_left = days_in_month - elapsed_days

    if days_left == 0:
        blended_daily = 0.0
        projected_spending = spent_so_far_cents
    else:
        current_daily = variable_spent_so_far_cents / elapsed_days if elapsed_days > 0 else 0.0
        if elapsed_days == 0:
            blended_daily = max(0.0, trailing_3mo_daily_variable_cents)
        elif elapsed_days <= 7 and trailing_3mo_daily_variable_cents > 0:
            weight = elapsed_days / 7.0
            blended_daily = max(0.0, (weight * current_daily) + ((1.0 - weight) * trailing_3mo_daily_variable_cents))
        else:
            blended_daily = max(0.0, current_daily)

        projected_spending = spent_so_far_cents + unpaid_template_due_cents + round(blended_daily * days_left)

    net_savings_so_far = income_so_far_cents - spent_so_far_cents
    projected_net_savings = income_so_far_cents - projected_spending

    spending_status, _, _ = compute_cap_status(spent_so_far_cents, spending_goal_cents)
    projected_status, _, _ = compute_cap_status(projected_spending, spending_goal_cents)

    if savings_target_cents is None:
        savings_status: StatusLevel = "none"
    elif projected_net_savings >= savings_target_cents:
        savings_status = "good"
    elif projected_net_savings >= round(savings_target_cents * 0.8):
        savings_status = "warn"
    else:
        savings_status = "bad"

    # Compute projected crossing date (first future day cumulative pace exceeds spending_goal_cents)
    crossing_date: str | None = None
    if spending_goal_cents is not None and spending_goal_cents > 0:
        if spent_so_far_cents > spending_goal_cents:
            crossing_date = min(as_of_date, month_end).isoformat()
        elif days_left > 0 and projected_spending > spending_goal_cents:
            running = float(spent_so_far_cents)
            step_base = max(as_of_date, month_start - timedelta(days=1))
            # Distribute unpaid template due evenly or at next step + daily variable
            daily_plus_bills = blended_daily + (unpaid_template_due_cents / days_left)
            for offset in range(1, days_left + 1):
                running += daily_plus_bills
                if round(running) > spending_goal_cents:
                    crossing_date = (step_base + timedelta(days=offset)).isoformat()
                    break

    return MonthProjectionResult(
        month=month,
        days_in_month=days_in_month,
        elapsed_days=elapsed_days,
        days_left=days_left,
        spent_so_far_cents=spent_so_far_cents,
        income_so_far_cents=income_so_far_cents,
        net_savings_so_far_cents=net_savings_so_far,
        variable_spent_so_far_cents=variable_spent_so_far_cents,
        unpaid_template_due_cents=unpaid_template_due_cents,
        blended_daily_variable_cents=round(blended_daily),
        projected_spending_cents=projected_spending,
        projected_net_savings_cents=projected_net_savings,
        spending_goal_cents=spending_goal_cents,
        savings_target_cents=savings_target_cents,
        spending_status=spending_status,
        projected_spending_status=projected_status,
        savings_status=savings_status,
        projected_crossing_date=crossing_date,
    )
