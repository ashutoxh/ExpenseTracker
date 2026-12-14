from __future__ import annotations

from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db.connection import open_connection
from app.schemas.models import (
    MarkTemplatePaidIn,
    MonthGoalIn,
    ResolveTemplateMergeIn,
    TemplateItemCreateIn,
    TemplateItemUpdateIn,
)
from app.services.analytics import get_dashboard_summary, get_yearly_analytics
from app.services.imports import commit_statement_import, preview_statement_import, undo_import_batch
from app.services.template import (
    create_template_item,
    delete_template_item,
    get_template_checklist,
    mark_template_item_paid,
    resume_template_item,
    set_template_month_skip,
    update_template_item,
    upsert_month_goal,
)
from app.services.transactions import resolve_manual_template_merge


def test_monthly_caps_goals_copy_and_reset(client: TestClient) -> None:
    sections = client.get("/api/sections").json()
    food = next(s for s in sections if s["name"] == "Food")
    sid = food["id"]
    gid = food["groups"][0]["id"]
    assert client.patch(f"/api/groups/{gid}", json={"monthly_cap_cents": 25000}).is_success
    assert client.put("/api/goals", json={"month": "default", "spending_goal_cents": 50000}).is_success
    assert client.put(
        "/api/goals", json={"month": "2025-12", "spending_goal_cents": 40000, "savings_target_cents": 12000}
    ).is_success
    assert client.get("/api/goals?month=2026-01").json()["is_overridden"] is False
    assert client.put(f"/api/budgets/2025-12/group/{gid}", json={"cap_cents": None}).is_success
    assert client.put(f"/api/budgets/2025-12/section/{sid}", json={"cap_cents": 35000}).is_success
    assert client.put(f"/api/budgets/2026-13/group/{gid}", json={"cap_cents": 25000}).status_code == 422
    assert client.put(f"/api/budgets/2026-01/group/{gid}", json={"cap_cents": -1}).status_code == 422
    assert client.post("/api/budgets/2026-01/copy-previous").is_success
    with closing(open_connection()) as conn:
        january = get_dashboard_summary(conn, month="2026-01")
        current = next(s for s in january.sections if s.section_id == sid)
        assert current.cap_cents == 35000 and current.is_overridden
        assert current.groups[0].cap_cents is None and current.groups[0].is_overridden
        assert january.spending_goal_cents == 40000 and january.savings_target_cents == 12000
        assert january.spending_cents == 0
        assert client.delete(f"/api/budgets/2026-01/group/{gid}").is_success
        updated = next(s for s in get_dashboard_summary(conn, month="2026-01").sections if s.section_id == sid)
        assert updated.groups[0].cap_cents == 25000 and updated.cap_cents == 35000
        assert client.post("/api/budgets/2026-01/reset").is_success
        reset = get_dashboard_summary(conn, month="2026-01")
        assert reset.spending_goal_cents == 50000 and reset.savings_target_cents is None
        assert next(s for s in reset.sections if s.section_id == sid).cap_cents is None
        assert get_dashboard_summary(conn, month="2025-12").spending_goal_cents == 40000
        assert get_yearly_analytics(conn, year=2026).months[0].spending_goal_cents == 50000


def test_weekly_independent_pay_skip_history_and_resume() -> None:
    with closing(open_connection()) as conn:
        item = create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Baskets",
                group_id=2,
                expected_amount_cents=3500,
                due_day=1,
                recurrence="weekly",
                anchor_date="2026-12-01",
            ),
        )
        assert not get_template_checklist(conn, month="2026-11")
        assert [b.due_date for b in get_template_checklist(conn, month="2026-12")] == [
            f"2026-12-{day:02d}" for day in (1, 8, 15, 22, 29)
        ]
        set_template_month_skip(conn, item_id=item, month="2026-12", skip=True, occurrence_date="2026-12-08")
        with pytest.raises(ValueError):
            mark_template_item_paid(conn, item_id=item, payload=MarkTemplatePaidIn(month="2026-12"))
        payment = MarkTemplatePaidIn(
            month="2026-12",
            occurrence_date="2026-12-01",
            actual_amount_cents=3540,
            paid_date="2026-12-02",
            account_id=2,
        )
        txn = mark_template_item_paid(conn, item_id=item, payload=payment)
        assert txn == mark_template_item_paid(conn, item_id=item, payload=payment)
        upsert_month_goal(conn, MonthGoalIn(month="2026-12", spending_goal_cents=3540))
        d = get_dashboard_summary(conn, month="2026-12", as_of_date=date(2026, 12, 2))
        assert d.spending_cents == 3540 and d.unpaid_template_due_cents == 10500
        assert d.spending_status != "bad"
        assert [b.status for b in d.template_checklist] == ["paid", "skipped", "due", "due", "due"]
        assert d.template_checklist[0].matched_txn_date == "2026-12-02"
        annual = get_yearly_analytics(conn, year=2026)
        assert annual.months_under_goal == 1 and annual.months[11].goal_delta_cents == 0
        new = update_template_item(
            conn,
            item,
            TemplateItemUpdateIn(effective_month="2027-01", edit_scope="from_month", expected_amount_cents=4300),
        )
        assert get_template_checklist(conn, month="2026-12")[0].expected_amount_cents == 3500
        assert get_template_checklist(conn, month="2027-01")[0].expected_amount_cents == 4300
        delete_template_item(conn, new, from_month="2027-02")
        assert not get_template_checklist(conn, month="2027-02")
        resume_template_item(conn, new, from_month="2027-03")
        assert get_template_checklist(conn, month="2027-03")[0].due_date == "2027-03-02"


def test_annual_leap_day_one_time_and_archived_account() -> None:
    with closing(open_connection()) as conn:
        item = create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Annual",
                group_id=2,
                expected_amount_cents=1500,
                due_day=29,
                recurrence="yearly",
                anchor_date="2024-02-29",
            ),
        )
        create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Once",
                group_id=2,
                expected_amount_cents=3000,
                due_day=5,
                recurrence="one_time",
                target_month="2024-03",
            ),
        )
        assert get_template_checklist(conn, month="2024-02")[0].due_date == "2024-02-29"
        assert get_template_checklist(conn, month="2025-02")[0].due_date == "2025-02-28"
        assert get_template_checklist(conn, month="2028-02")[0].due_date == "2028-02-29"
        assert len(get_template_checklist(conn, month="2024-03")) == 1
        assert not get_template_checklist(conn, month="2025-03")
        with conn:
            conn.execute("UPDATE accounts SET is_active=0 WHERE id=2")
        with pytest.raises(ValueError, match="active account"):
            mark_template_item_paid(conn, item_id=item, payload=MarkTemplatePaidIn(month="2025-02", account_id=2))
        assert not conn.execute("SELECT 1 FROM transactions").fetchone()


def test_weekly_import_merge_undo_and_keep_separate() -> None:
    with closing(open_connection()) as conn:
        item = create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Box",
                group_id=2,
                expected_amount_cents=2300,
                due_day=1,
                recurrence="weekly",
                anchor_date="2026-12-01",
                match_description_contains="WEEKLY BOX",
            ),
        )
        mark_template_item_paid(
            conn, item_id=item, payload=MarkTemplatePaidIn(month="2026-12", occurrence_date="2026-12-08")
        )
        data = (
            b"Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\n"
            b'DEBIT,12/02/2026,"WEEKLY BOX",-23.00,ACH_DEBIT,477.00,,\n'
            b'DEBIT,12/09/2026,"WEEKLY BOX",-23.00,ACH_DEBIT,454.00,,\n'
        )
        for action in ("merge_into_import", "keep_separate"):
            preview = preview_statement_import(conn, raw_bytes=data, file_name="box.csv")
            result = commit_statement_import(conn, preview_token=preview.preview_token)
            pending = conn.execute(
                "SELECT id,occurrence_date FROM links WHERE link_type='manual_template_merge' AND status='pending'"
            ).fetchone()
            assert pending and pending["occurrence_date"] == "2026-12-08"
            dashboard = get_dashboard_summary(conn, month="2026-12", as_of_date=date(2026, 12, 10))
            assert dashboard.spending_cents == 4600 and dashboard.projected_spending_cents == 11500
            resolve_manual_template_merge(conn, payload=ResolveTemplateMergeIn(action=action, link_id=pending["id"]))  # type: ignore[arg-type]
            resolved = get_dashboard_summary(conn, month="2026-12")
            assert resolved.spending_cents == (4600 if action == "merge_into_import" else 6900)
            undo_import_batch(conn, result.batch.id)
            restored = get_dashboard_summary(conn, month="2026-12", as_of_date=date(2026, 12, 10))
            assert restored.template_checklist[1].status == "paid"
            assert restored.spending_cents == 2300 and restored.projected_spending_cents == 11500
