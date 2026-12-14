from __future__ import annotations

import calendar
import sqlite3
from datetime import date

from app.domain.projection import compute_cap_status, compute_month_projection
from app.domain.radar import RadarCharge, detect_recurring_charges
from app.schemas.models import (
    DailyPacePoint,
    DashboardSummaryOut,
    EntityAnalyticsOut,
    EntityMonthlyBar,
    GroupSummaryRowOut,
    RadarCandidateOut,
    SectionSummaryRowOut,
    StatusLevel,
    YearlyAnalyticsOut,
    YearlyGroupRowOut,
    YearlyMonthRowOut,
    YearlySectionRowOut,
)
from app.services.template import get_month_goal, get_template_checklist
from app.services.transactions import list_transaction_lines


def _previous_month(month: str) -> str:
    yr, mo = (int(p) for p in month.split("-"))
    if mo == 1:
        return f"{yr - 1:04d}-12"
    return f"{yr:04d}-{mo - 1:02d}"


def _trailing_three_months(month: str) -> list[str]:
    m1 = _previous_month(month)
    m2 = _previous_month(m1)
    m3 = _previous_month(m2)
    return [m1, m2, m3]


def get_dashboard_summary(
    conn: sqlite3.Connection,
    *,
    month: str,
    as_of_date: date | None = None,
) -> DashboardSummaryOut:
    today = as_of_date or date.today()
    prev_month = _previous_month(month)
    goal = get_month_goal(conn, month)
    checklist = get_template_checklist(conn, month=month, as_of_date=today)

    # Aggregate income & spending from v_lines ONLY (spending = -amount_cents for expense/refund/reimbursement)
    totals_row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN kind = 'income' THEN amount_cents ELSE 0 END), 0) AS income_cents,
            COALESCE(SUM(CASE WHEN kind IN ('expense', 'refund', 'reimbursement') THEN -amount_cents ELSE 0 END), 0) AS spending_cents
        FROM v_lines
        WHERE effective_month = ?
        """,
        (month,),
    ).fetchone()
    income_cents = int(totals_row["income_cents"]) if totals_row else 0
    spending_cents = int(totals_row["spending_cents"]) if totals_row else 0

    # Variable spending in current month (lines NOT linked to template_match)
    var_row = conn.execute(
        """
        SELECT COALESCE(SUM(-v.amount_cents), 0) AS var_cents
        FROM v_lines v
        WHERE v.effective_month = ?
          AND v.kind IN ('expense', 'refund', 'reimbursement')
          AND NOT EXISTS (
              SELECT 1 FROM links l
              WHERE l.source_txn_id = v.transaction_id
                AND l.link_type = 'template_match'
                AND l.status = 'active'
          )
        """,
        (month,),
    ).fetchone()
    variable_spent_cents = int(var_row["var_cents"]) if var_row else 0

    # Trailing 3-month daily variable average
    prev_3 = _trailing_three_months(month)
    ph = ",".join("?" for _ in prev_3)
    trail_row = conn.execute(
        f"""
        SELECT COALESCE(SUM(-v.amount_cents), 0) AS var_cents,
               COUNT(DISTINCT v.effective_month) AS month_cnt
        FROM v_lines v
        WHERE v.effective_month IN ({ph})
          AND v.kind IN ('expense', 'refund', 'reimbursement')
          AND NOT EXISTS (
              SELECT 1 FROM links l
              WHERE l.source_txn_id = v.transaction_id
                AND l.link_type = 'template_match'
                AND l.status = 'active'
          )
        """,
        (*prev_3,),
    ).fetchone()
    trail_var = int(trail_row["var_cents"]) if trail_row else 0
    trail_months = int(trail_row["month_cnt"]) if trail_row else 0
    trailing_daily = (trail_var / (trail_months * 30.0)) if trail_months > 0 else 0.0

    unpaid_template_due_cents = sum(
        item.expected_amount_cents for item in checklist if item.status in ("due", "overdue")
    )

    proj = compute_month_projection(
        month=month,
        as_of_date=today,
        spent_so_far_cents=spending_cents,
        income_so_far_cents=income_cents,
        variable_spent_so_far_cents=variable_spent_cents,
        unpaid_template_due_cents=unpaid_template_due_cents,
        trailing_3mo_daily_variable_cents=trailing_daily,
        spending_goal_cents=goal.spending_goal_cents,
        savings_target_cents=goal.savings_target_cents,
    )

    # Inbox count & breakdown
    inbox_rows = conn.execute(
        """
        SELECT resolution_status, kind, review_reason
        FROM transactions
        WHERE (needs_review = 1 OR resolution_status = 'pending_duplicate')
          AND resolution_status != 'superseded'
        """
    ).fetchall()
    inbox_count = len(inbox_rows)
    inbox_breakdown = {
        "uncategorized": 0,
        "possible_duplicates": 0,
        "amazon_and_refunds": 0,
        "transfers_and_other": 0,
    }
    for ir in inbox_rows:
        res_st = str(ir["resolution_status"])
        kind_val = str(ir["kind"])
        reason_u = str(ir["review_reason"] or "").upper()
        if res_st == "pending_duplicate":
            inbox_breakdown["possible_duplicates"] += 1
        elif kind_val == "refund" or "AMAZON" in reason_u:
            inbox_breakdown["amazon_and_refunds"] += 1
        elif kind_val in ("transfer", "unclassified"):
            inbox_breakdown["transfers_and_other"] += 1
        else:
            inbox_breakdown["uncategorized"] += 1

    # Spend by group for current & previous month (preserve archived categories with historical spend)
    grp_spend_rows = conn.execute(
        """
        SELECT
            g.id AS group_id,
            g.name AS group_name,
            g.is_unsorted,
            CASE WHEN gc.month IS NULL THEN g.monthly_cap_cents ELSE gc.cap_cents END AS group_cap,
            gc.month IS NOT NULL AS group_override,
            g.archived_at AS group_archived,
            s.id AS section_id,
            s.name AS section_name,
            CASE WHEN sc.month IS NULL THEN s.monthly_cap_cents ELSE sc.cap_cents END AS section_cap,
            sc.month IS NOT NULL AS section_override,
            s.archived_at AS section_archived,
            s.sort_order AS sec_order,
            g.sort_order AS grp_order,
            COALESCE(SUM(CASE WHEN v.effective_month = ? AND v.kind IN ('expense', 'refund', 'reimbursement') THEN -v.amount_cents ELSE 0 END), 0) AS cur_spent,
            COALESCE(SUM(CASE WHEN v.effective_month = ? AND v.kind IN ('expense', 'refund', 'reimbursement') THEN -v.amount_cents ELSE 0 END), 0) AS prev_spent
        FROM groups g
        JOIN sections s ON s.id = g.section_id
        LEFT JOIN month_section_caps sc ON sc.section_id = s.id AND sc.month = ?
        LEFT JOIN month_group_caps gc ON gc.group_id = g.id AND gc.month = ?
        LEFT JOIN v_lines v ON v.group_id = g.id AND v.effective_month IN (?, ?)
        GROUP BY g.id
        ORDER BY (s.archived_at IS NOT NULL) ASC, s.sort_order ASC, s.id ASC,
                 (g.archived_at IS NOT NULL) ASC, g.sort_order ASC, g.id ASC
        """,
        (month, prev_month, month, month, month, prev_month),
    ).fetchall()

    unsorted_cents = 0
    sections_dict: dict[int, dict[str, object]] = {}
    for r in grp_spend_rows:
        sec_id = int(r["section_id"])
        sec_name = str(r["section_name"])
        grp_spent = int(r["cur_spent"])
        grp_prev = int(r["prev_spent"])
        is_archived = bool(r["group_archived"] or r["section_archived"])
        if is_archived and grp_spent == 0 and grp_prev == 0:
            continue
        grp_cap = int(r["group_cap"]) if r["group_cap"] is not None else None
        is_unsorted = bool(r["is_unsorted"])
        if is_unsorted:
            unsorted_cents = grp_spent

        # Exclude Income section from expense breakdown unless it has actual expenses
        if sec_name == "Income" and grp_spent == 0 and grp_prev == 0:
            continue

        g_status, _, _ = compute_cap_status(grp_spent, grp_cap)
        grp_out = GroupSummaryRowOut(
            group_id=int(r["group_id"]),
            is_overridden=bool(r["group_override"]),
            group_name=str(r["group_name"]),
            section_id=sec_id,
            section_name=sec_name,
            is_unsorted=is_unsorted,
            cap_cents=grp_cap,
            spent_cents=grp_spent,
            left_cents=(grp_cap - grp_spent) if grp_cap is not None else None,
            last_month_spent_cents=grp_prev,
            mom_delta_cents=grp_spent - grp_prev,
            status=g_status,
        )

        sec_entry = sections_dict.setdefault(
            sec_id,
            {
                "section_id": sec_id,
                "is_overridden": bool(r["section_override"]),
                "section_name": sec_name,
                "cap_cents": int(r["section_cap"]) if r["section_cap"] is not None else None,
                "groups": [],
            },
        )
        sec_groups: list[GroupSummaryRowOut] = sec_entry["groups"]  # type: ignore[assignment]
        sec_groups.append(grp_out)

    sections_out: list[SectionSummaryRowOut] = []
    for sec in sections_dict.values():
        sec_groups = sec["groups"]  # type: ignore[assignment]
        # Section total strictly equals the sum of its groups!
        sec_spent = sum(g.spent_cents for g in sec_groups)
        sec_prev = sum(g.last_month_spent_cents for g in sec_groups)
        sec_cap: int | None = sec["cap_cents"]  # type: ignore[assignment]
        s_status, _, _ = compute_cap_status(sec_spent, sec_cap)
        sections_out.append(
            SectionSummaryRowOut(
                is_overridden=bool(sec["is_overridden"]),
                section_id=int(sec["section_id"]),  # type: ignore[arg-type]
                section_name=str(sec["section_name"]),
                cap_cents=sec_cap,
                spent_cents=sec_spent,
                left_cents=(sec_cap - sec_spent) if sec_cap is not None else None,
                last_month_spent_cents=sec_prev,
                mom_delta_cents=sec_spent - sec_prev,
                status=s_status,
                groups=sec_groups,
            )
        )

    unsorted_pct = round((unsorted_cents / spending_cents) * 100.0, 1) if spending_cents > 0 else 0.0
    unsorted_warning = spending_cents > 0 and unsorted_pct > 10.0

    # Daily cumulative spending vs linear goal pace
    yr_s, mo_s = month.split("-")
    yr, mo = int(yr_s), int(mo_s)
    days_in_month = calendar.monthrange(yr, mo)[1]
    daily_rows = conn.execute(
        """
        SELECT txn_date, COALESCE(SUM(-amount_cents), 0) AS day_spent
        FROM v_lines
        WHERE effective_month = ?
          AND kind IN ('expense', 'refund', 'reimbursement')
        GROUP BY txn_date
        """,
        (month,),
    ).fetchall()
    day_spend_map: dict[int, int] = {}
    overflow_before = 0
    for dr in daily_rows:
        dt = date.fromisoformat(str(dr["txn_date"]))
        amt = int(dr["day_spent"])
        if dt.year == yr and dt.month == mo:
            day_spend_map[dt.day] = day_spend_map.get(dt.day, 0) + amt
        elif dt < date(yr, mo, 1):
            overflow_before += amt
        else:
            day_spend_map[days_in_month] = day_spend_map.get(days_in_month, 0) + amt

    daily_pace: list[DailyPacePoint] = []
    running_cum = overflow_before
    for day_num in range(1, days_in_month + 1):
        running_cum += day_spend_map.get(day_num, 0)
        pace_val = (
            round((goal.spending_goal_cents * day_num) / days_in_month)
            if goal.spending_goal_cents is not None
            else None
        )
        proj_val: int | None = None
        if proj.days_left > 0 and proj.elapsed_days > 0:
            if day_num == proj.elapsed_days:
                proj_val = running_cum
            elif day_num > proj.elapsed_days:
                frac = (day_num - proj.elapsed_days) / proj.days_left
                proj_val = round(spending_cents + (proj.projected_spending_cents - spending_cents) * frac)
        daily_pace.append(
            DailyPacePoint(
                day=day_num,
                date=date(yr, mo, day_num).isoformat(),
                cumulative_spent_cents=running_cum,
                goal_pace_cents=pace_val,
                projected_spent_cents=proj_val,
            )
        )

    pace_today_cents = (
        round((goal.spending_goal_cents * proj.elapsed_days) / days_in_month)
        if (goal.spending_goal_cents is not None and proj.elapsed_days > 0)
        else None
    )
    pace_delta_cents = (spending_cents - pace_today_cents) if pace_today_cents is not None else None

    lent_row = conn.execute(
        """
        SELECT
            COALESCE(SUM(lent_amount_cents - lent_settled_cents), 0) AS owed_cents,
            COUNT(*) AS open_cnt
        FROM transactions
        WHERE resolution_status = 'active'
          AND lent_amount_cents IS NOT NULL
          AND lent_settled_cents < lent_amount_cents
        """
    ).fetchone()
    owed_to_you_cents = int(lent_row["owed_cents"]) if lent_row else 0
    open_lent_count = int(lent_row["open_cnt"]) if lent_row else 0

    return DashboardSummaryOut(
        month=month,
        income_cents=income_cents,
        spending_cents=spending_cents,
        net_savings_cents=proj.net_savings_so_far_cents,
        unsorted_cents=unsorted_cents,
        unsorted_pct=unsorted_pct,
        unsorted_warning=unsorted_warning,
        inbox_count=inbox_count,
        spending_goal_cents=goal.spending_goal_cents,
        savings_target_cents=goal.savings_target_cents,
        projected_spending_cents=proj.projected_spending_cents,
        projected_net_savings_cents=proj.projected_net_savings_cents,
        spending_status=proj.spending_status,
        projected_spending_status=proj.projected_spending_status,
        savings_status=proj.savings_status,
        projected_crossing_date=proj.projected_crossing_date,
        unpaid_template_due_cents=unpaid_template_due_cents,
        days_in_month=proj.days_in_month,
        elapsed_days=proj.elapsed_days,
        days_left=proj.days_left,
        pace_today_cents=pace_today_cents,
        pace_delta_cents=pace_delta_cents,
        owed_to_you_cents=owed_to_you_cents,
        open_lent_count=open_lent_count,
        inbox_breakdown=inbox_breakdown,
        sections=sections_out,
        daily_pace=daily_pace,
        template_checklist=checklist,
    )


def get_entity_analytics(
    conn: sqlite3.Connection,
    *,
    entity_type: str,
    entity_id: int,
) -> EntityAnalyticsOut:
    monthly_cap: int | None = None
    if entity_type == "merchant":
        row = conn.execute("SELECT canonical_name FROM merchants WHERE id = ?", (entity_id,)).fetchone()
        if row is None:
            raise ValueError(f"Merchant #{entity_id} not found")
        name = str(row["canonical_name"])
        lines = list_transaction_lines(conn, view_mode="lines", merchant_id=entity_id)
    elif entity_type == "group":
        row = conn.execute("SELECT name, monthly_cap_cents FROM groups WHERE id = ?", (entity_id,)).fetchone()
        if row is None:
            raise ValueError(f"Group #{entity_id} not found")
        name = str(row["name"])
        monthly_cap = int(row["monthly_cap_cents"]) if row["monthly_cap_cents"] is not None else None
        lines = list_transaction_lines(conn, view_mode="lines", group_id=entity_id)
    elif entity_type == "tag":
        row = conn.execute("SELECT name FROM tags WHERE id = ?", (entity_id,)).fetchone()
        if row is None:
            raise ValueError(f"Tag #{entity_id} not found")
        name = str(row["name"])
        lines = list_transaction_lines(conn, view_mode="lines", tag_id=entity_id)
    else:
        raise ValueError(f"Unsupported entity_type: {entity_type}")

    # Aggregate net spending across lines (exclude transfers)
    by_month: dict[str, list[int]] = {}
    all_time = 0
    count = 0
    for ln in lines:
        if ln.kind in ("transfer", "unclassified"):
            continue
        amt = -ln.amount_cents if ln.kind in ("expense", "refund", "reimbursement") else ln.amount_cents
        all_time += amt
        count += 1
        by_month.setdefault(ln.effective_month, []).append(amt)

    monthly_bars = [
        EntityMonthlyBar(month=m, amount_cents=sum(vals), count=len(vals)) for m, vals in sorted(by_month.items())
    ]
    avg = round(all_time / count) if count > 0 else 0

    return EntityAnalyticsOut(
        entity_type=entity_type,  # type: ignore[arg-type]
        id=entity_id,
        name=name,
        all_time_cents=all_time,
        total_count=count,
        average_cents=avg,
        monthly_cap_cents=monthly_cap,
        monthly_bars=monthly_bars,
        lines=lines,
    )


def get_recurring_radar(
    conn: sqlite3.Connection,
    *,
    as_of_date: date | None = None,
) -> list[RadarCandidateOut]:
    today = as_of_date or date.today()
    rows = conn.execute(
        """
        SELECT v.merchant_id, m.canonical_name, MIN(v.group_id) AS group_id, v.txn_date, SUM(v.amount_cents) AS amount_cents
        FROM v_lines v
        JOIN merchants m ON m.id = v.merchant_id
        WHERE v.kind = 'expense'
          AND v.amount_cents < 0
          AND v.merchant_id IS NOT NULL
          AND v.txn_date <= ?
        GROUP BY v.transaction_id
        ORDER BY v.txn_date ASC
        """,
        (today.isoformat(),),
    ).fetchall()

    charges = [
        RadarCharge(
            merchant_id=int(r["merchant_id"]),
            merchant_name=str(r["canonical_name"]),
            group_id=int(r["group_id"]),
            txn_date=str(r["txn_date"]),
            amount_cents=int(r["amount_cents"]),
        )
        for r in rows
    ]

    tmpl_merchants = {
        int(r["match_merchant_id"])
        for r in conn.execute(
            """
            SELECT match_merchant_id
            FROM template_items
            WHERE is_active = 1 AND recurrence != 'one_time' AND effective_to_month IS NULL AND match_merchant_id IS NOT NULL
            """
        ).fetchall()
    }
    dismissed = {
        (int(r["merchant_id"]), str(r["cadence"]))
        for r in conn.execute("SELECT merchant_id, cadence FROM radar_dismissals").fetchall()
    }
    group_names = {int(r["id"]): str(r["name"]) for r in conn.execute("SELECT id, name FROM groups").fetchall()}

    candidates = detect_recurring_charges(
        charges,
        as_of_date=today,
        existing_template_merchant_ids=tmpl_merchants,
        dismissed=dismissed,
    )
    return [
        RadarCandidateOut(
            merchant_id=c.merchant_id,
            merchant_name=c.merchant_name,
            group_id=c.group_id,
            group_name=group_names.get(c.group_id, "Unsorted"),
            cadence=c.cadence,
            occurrence_count=c.occurrence_count,
            last_date=c.last_date,
            next_expected_date=c.next_expected_date,
            last_amount_cents=c.last_amount_cents,
            typical_amount_cents=c.typical_amount_cents,
            monthly_cost_cents=c.monthly_cost_cents,
            yearly_cost_cents=c.yearly_cost_cents,
            price_increase=c.price_increase,
            previous_amount_cents=c.previous_amount_cents,
            missed_charge=c.missed_charge,
        )
        for c in candidates
    ]


def get_yearly_analytics(
    conn: sqlite3.Connection,
    *,
    year: int,
) -> YearlyAnalyticsOut:
    year_prefix = f"{year:04d}-%"
    prev_dec = f"{year - 1:04d}-12"

    year_rows = conn.execute(
        "SELECT DISTINCT CAST(substr(effective_month, 1, 4) AS INTEGER) AS yr FROM v_lines"
    ).fetchall()
    years_set = {int(r["yr"]) for r in year_rows if r["yr"] is not None}
    years_set.add(year)
    years_set.add(date.today().year)
    available_years = sorted(years_set, reverse=True)

    month_agg_rows = conn.execute(
        """
        SELECT
            effective_month,
            COALESCE(SUM(CASE WHEN kind = 'income' THEN amount_cents ELSE 0 END), 0) AS income_cents,
            COALESCE(SUM(CASE WHEN kind IN ('expense', 'refund', 'reimbursement') THEN -amount_cents ELSE 0 END), 0) AS spending_cents,
            COUNT(DISTINCT CASE WHEN kind NOT IN ('transfer', 'unclassified') THEN transaction_id END) AS txn_count
        FROM v_lines
        WHERE effective_month LIKE ? OR effective_month = ?
        GROUP BY effective_month
        """,
        (year_prefix, prev_dec),
    ).fetchall()
    agg_by_month = {
        str(r["effective_month"]): (int(r["income_cents"]), int(r["spending_cents"]), int(r["txn_count"]))
        for r in month_agg_rows
    }

    goal_rows = conn.execute(
        "SELECT month, spending_goal_cents, savings_target_cents FROM month_goals WHERE month LIKE ? OR month = 'default'",
        (year_prefix,),
    ).fetchall()
    goals_by_month = {
        str(r["month"]): (
            int(r["spending_goal_cents"]) if r["spending_goal_cents"] is not None else None,
            int(r["savings_target_cents"]) if r["savings_target_cents"] is not None else None,
        )
        for r in goal_rows
    }
    default_goal = goals_by_month.get("default", (None, None))

    months_out: list[YearlyMonthRowOut] = []
    months_under_goal = 0
    months_with_goal = 0

    for m_idx in range(1, 13):
        ym = f"{year:04d}-{m_idx:02d}"
        inc, spend, cnt = agg_by_month.get(ym, (0, 0, 0))
        net = inc - spend
        spend_goal, save_target = goals_by_month.get(ym, default_goal)

        s_status, _, _ = compute_cap_status(spend, spend_goal)
        if save_target is None or save_target == 0:
            sav_status: StatusLevel = "none" if save_target is None else ("good" if net >= 0 else "bad")
        elif net >= save_target:
            sav_status = "good"
        elif net >= round(save_target * 0.8):
            sav_status = "warn"
        else:
            sav_status = "bad"

        prev_ym = prev_dec if m_idx == 1 else f"{year:04d}-{m_idx - 1:02d}"
        _, prev_spend, prev_cnt = agg_by_month.get(prev_ym, (0, 0, 0))
        mom_delta: int | None = (spend - prev_spend) if (cnt > 0 or prev_cnt > 0) else None
        goal_delta = (spend - spend_goal) if spend_goal is not None else None

        if spend_goal is not None and (cnt > 0 or spend > 0):
            months_with_goal += 1
            if spend <= spend_goal:
                months_under_goal += 1

        months_out.append(
            YearlyMonthRowOut(
                month=ym,
                income_cents=inc,
                spending_cents=spend,
                net_savings_cents=net,
                spending_goal_cents=spend_goal,
                savings_target_cents=save_target,
                goal_delta_cents=goal_delta,
                spending_status=s_status,
                savings_status=sav_status,
                mom_spending_delta_cents=mom_delta,
                txn_count=cnt,
            )
        )

    total_income = sum(r.income_cents for r in months_out)
    total_spending = sum(r.spending_cents for r in months_out)
    total_net = total_income - total_spending
    active_rows = [r for r in months_out if r.txn_count > 0 or r.spending_cents > 0 or r.income_cents > 0]
    active_months_count = len(active_rows)
    avg_spending = round(total_spending / active_months_count) if active_months_count > 0 else 0
    avg_income = round(total_income / active_months_count) if active_months_count > 0 else 0
    savings_rate_pct = round((total_net / total_income) * 100.0, 1) if total_income > 0 else None

    spend_active_rows = [r for r in months_out if r.txn_count > 0 or r.spending_cents > 0]
    highest_month = (
        max(spend_active_rows, key=lambda r: (r.spending_cents, r.month)).month if spend_active_rows else None
    )
    lowest_month = (
        min(spend_active_rows, key=lambda r: (r.spending_cents, r.month)).month if spend_active_rows else None
    )

    # Breakdown by Section > Group across all 12 months of the selected year
    grp_meta_rows = conn.execute(
        """
        SELECT
            g.id AS group_id,
            g.name AS group_name,
            g.archived_at AS group_archived,
            s.id AS section_id,
            s.name AS section_name,
            s.archived_at AS section_archived
        FROM groups g
        JOIN sections s ON s.id = g.section_id
        ORDER BY (s.archived_at IS NOT NULL) ASC, s.sort_order ASC, s.id ASC,
                 (g.archived_at IS NOT NULL) ASC, g.sort_order ASC, g.id ASC
        """
    ).fetchall()

    grp_month_rows = conn.execute(
        """
        SELECT
            group_id,
            effective_month,
            COALESCE(SUM(CASE WHEN kind IN ('expense', 'refund', 'reimbursement') THEN -amount_cents ELSE 0 END), 0) AS spent_cents
        FROM v_lines
        WHERE effective_month LIKE ?
        GROUP BY group_id, effective_month
        """,
        (year_prefix,),
    ).fetchall()

    spend_map: dict[int, list[int]] = {}
    for mr in grp_month_rows:
        gid = int(mr["group_id"])
        mo_num = int(str(mr["effective_month"]).split("-")[1])
        vec = spend_map.setdefault(gid, [0] * 12)
        vec[mo_num - 1] += int(mr["spent_cents"])

    sec_buckets: dict[int, dict[str, object]] = {}
    for gr in grp_meta_rows:
        gid = int(gr["group_id"])
        sid = int(gr["section_id"])
        sec_name = str(gr["section_name"])
        monthly_vec = spend_map.get(gid, [0] * 12)
        grp_total = sum(monthly_vec)
        is_grp_archived = bool(gr["group_archived"] or gr["section_archived"])

        if is_grp_archived and grp_total == 0:
            continue
        if sec_name == "Income" and grp_total == 0:
            continue

        grp_out = YearlyGroupRowOut(
            group_id=gid,
            group_name=str(gr["group_name"]),
            section_id=sid,
            section_name=sec_name,
            is_archived=is_grp_archived,
            total_spent_cents=grp_total,
            monthly_avg_cents=round(grp_total / active_months_count) if active_months_count > 0 else 0,
            share_pct=round((grp_total / total_spending) * 100.0, 1) if total_spending > 0 else 0.0,
            monthly_cents=monthly_vec,
        )
        bucket = sec_buckets.setdefault(
            sid,
            {
                "section_id": sid,
                "section_name": sec_name,
                "is_archived": bool(gr["section_archived"]),
                "groups": [],
            },
        )
        b_groups: list[YearlyGroupRowOut] = bucket["groups"]  # type: ignore[assignment]
        b_groups.append(grp_out)

    sections_out: list[YearlySectionRowOut] = []
    for bucket in sec_buckets.values():
        b_groups = bucket["groups"]  # type: ignore[assignment]
        sec_monthly = [sum(g.monthly_cents[i] for g in b_groups) for i in range(12)]
        sec_total = sum(sec_monthly)
        sections_out.append(
            YearlySectionRowOut(
                section_id=int(bucket["section_id"]),  # type: ignore[arg-type]
                section_name=str(bucket["section_name"]),
                is_archived=bool(bucket["is_archived"]),
                total_spent_cents=sec_total,
                monthly_avg_cents=round(sec_total / active_months_count) if active_months_count > 0 else 0,
                share_pct=round((sec_total / total_spending) * 100.0, 1) if total_spending > 0 else 0.0,
                monthly_cents=sec_monthly,
                groups=b_groups,
            )
        )

    return YearlyAnalyticsOut(
        year=year,
        available_years=available_years,
        total_income_cents=total_income,
        total_spending_cents=total_spending,
        total_net_savings_cents=total_net,
        active_months_count=active_months_count,
        avg_monthly_spending_cents=avg_spending,
        avg_monthly_income_cents=avg_income,
        savings_rate_pct=savings_rate_pct,
        months_under_goal=months_under_goal,
        months_with_goal=months_with_goal,
        highest_spend_month=highest_month,
        lowest_spend_month=lowest_month,
        months=months_out,
        sections=sections_out,
    )
