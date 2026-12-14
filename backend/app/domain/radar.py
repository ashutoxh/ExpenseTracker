from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from typing import Literal

Cadence = Literal["weekly", "monthly", "yearly"]


@dataclass(frozen=True)
class RadarCharge:
    merchant_id: int
    merchant_name: str
    group_id: int
    txn_date: str
    amount_cents: int  # negative


@dataclass(frozen=True)
class RadarCandidate:
    merchant_id: int
    merchant_name: str
    group_id: int
    cadence: Cadence
    occurrence_count: int
    last_date: str
    next_expected_date: str
    last_amount_cents: int  # positive magnitude
    typical_amount_cents: int  # positive magnitude
    monthly_cost_cents: int
    yearly_cost_cents: int
    price_increase: bool
    previous_amount_cents: int | None
    missed_charge: bool


def _classify_cadence(median_gap_days: float) -> Cadence | None:
    if 5.0 <= median_gap_days <= 9.0:
        return "weekly"
    if 26.0 <= median_gap_days <= 35.0:
        return "monthly"
    if 350.0 <= median_gap_days <= 380.0:
        return "yearly"
    return None


def _add_cadence(d: date, cadence: Cadence) -> date:
    if cadence == "weekly":
        return d + timedelta(days=7)
    if cadence == "monthly":
        # Approximate same day next month clamped
        import calendar

        next_month = d.month + 1
        year = d.year + (1 if next_month > 12 else 0)
        month = 1 if next_month > 12 else next_month
        last_day = calendar.monthrange(year, month)[1]
        return date(year, month, min(d.day, last_day))
    # yearly
    import calendar

    year = d.year + 1
    last_day = calendar.monthrange(year, d.month)[1]
    return date(year, d.month, min(d.day, last_day))


def detect_recurring_charges(
    charges: list[RadarCharge],
    *,
    as_of_date: date,
    existing_template_merchant_ids: set[int],
    dismissed: set[tuple[int, str]],
) -> list[RadarCandidate]:
    """Detect weekly/monthly (>=3x) and yearly (>=2x) recurring expenses."""
    by_merchant: dict[int, list[RadarCharge]] = {}
    for ch in charges:
        if ch.amount_cents >= 0:
            continue
        if ch.merchant_id in existing_template_merchant_ids:
            continue
        by_merchant.setdefault(ch.merchant_id, []).append(ch)

    results: list[RadarCandidate] = []
    for merchant_id, rows in by_merchant.items():
        rows_sorted = sorted(rows, key=lambda r: r.txn_date)
        if len(rows_sorted) < 2:
            continue

        dates = [date.fromisoformat(r.txn_date) for r in rows_sorted]
        gaps = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates)) if (dates[i] - dates[i - 1]).days > 0]
        if not gaps:
            continue

        med_gap = float(median(gaps))
        cadence = _classify_cadence(med_gap)
        if cadence is None:
            continue
        if cadence in ("weekly", "monthly") and len(rows_sorted) < 3:
            continue
        if (merchant_id, cadence) in dismissed:
            continue

        mags = [abs(r.amount_cents) for r in rows_sorted]
        med_amt = float(median(mags))
        if med_amt <= 0:
            continue
        # Ensure amounts cluster reasonably (within 25% of median)
        if any(abs(m - med_amt) / med_amt > 0.25 for m in mags):
            continue

        last_amt = mags[-1]
        prev_amt = mags[-2] if len(mags) >= 2 else None
        price_increase = prev_amt is not None and last_amt > round(prev_amt * 1.05)

        if cadence == "weekly":
            monthly_cost = round(last_amt * 52 / 12)
            yearly_cost = last_amt * 52
            grace_days = 4
        elif cadence == "monthly":
            monthly_cost = last_amt
            yearly_cost = last_amt * 12
            grace_days = 7
        else:
            monthly_cost = round(last_amt / 12)
            yearly_cost = last_amt
            grace_days = 14

        last_dt = dates[-1]
        next_dt = _add_cadence(last_dt, cadence)
        missed = (as_of_date - next_dt).days > grace_days

        results.append(
            RadarCandidate(
                merchant_id=merchant_id,
                merchant_name=rows_sorted[-1].merchant_name,
                group_id=rows_sorted[-1].group_id,
                cadence=cadence,
                occurrence_count=len(rows_sorted),
                last_date=last_dt.isoformat(),
                next_expected_date=next_dt.isoformat(),
                last_amount_cents=last_amt,
                typical_amount_cents=round(med_amt),
                monthly_cost_cents=monthly_cost,
                yearly_cost_cents=yearly_cost,
                price_increase=price_increase,
                previous_amount_cents=prev_amt,
                missed_charge=missed,
            )
        )

    results.sort(key=lambda r: (-int(r.missed_charge), -int(r.price_increase), -r.yearly_cost_cents))
    return results
