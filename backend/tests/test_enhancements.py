from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.db.connection import MIGRATIONS_DIR, apply_migrations, open_connection, verify_db_integrity
from app.db.seed import ensure_baseline_seed
from app.schemas.models import (
    GroupCreate,
    ManualTransactionCreateIn,
    MarkTemplatePaidIn,
    MonthGoalIn,
    RecordPaybackIn,
    SectionCreate,
    TemplateItemCreateIn,
    TemplateItemUpdateIn,
    TransactionUpdateIn,
)
from app.services.analytics import get_dashboard_summary, get_entity_analytics
from app.services.imports import commit_statement_import, preview_statement_import, undo_import_batch
from app.services.template import (
    archive_group,
    archive_section,
    create_group,
    create_section,
    create_template_item,
    delete_template_item,
    get_template_checklist,
    list_ended_template_items,
    list_sections_with_groups,
    mark_template_item_paid,
    resume_template_item,
    update_template_item,
    upsert_month_goal,
)
from app.services.transactions import (
    create_manual_transaction,
    delete_manual_transaction,
    list_transaction_lines,
    record_lent_payback,
    update_transaction,
)

HEADERS = {"Origin": "http://127.0.0.1:8775"}


def test_migration_002_upgrades_001_database_cleanly(tmp_path: Path) -> None:
    db_file = tmp_path / "upgrade_test.db"
    conn = open_connection(db_file)
    try:
        sql_001 = (MIGRATIONS_DIR / "001_init.sql").read_text(encoding="utf-8")
        conn.executescript(sql_001)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES ('001_init', '2026-10-01T00:00:00+00:00')"
        )
        conn.commit()
        ensure_baseline_seed(conn)

        # Insert a v1 template item and manual transaction before migrating to 002
        gid = int(conn.execute("SELECT id FROM groups WHERE name = 'Rent'").fetchone()["id"])
        acct_id = int(conn.execute("SELECT id FROM accounts WHERE institution = 'chase_checking'").fetchone()["id"])
        conn.execute(
            """
            INSERT INTO template_items (name, group_id, expected_amount_cents, due_day, recurrence, is_active, created_at)
            VALUES ('Legacy Rent', ?, 180000, 1, 'monthly', 1, '2026-09-01T00:00:00+00:00')
            """,
            (gid,),
        )
        conn.execute(
            """
            INSERT INTO transactions (
                account_id, source, source_format, raw_txn_date, raw_post_date, raw_description, raw_amount_cents,
                txn_date, post_date, effective_month, amount_cents, kind, group_id,
                is_split, split_version, needs_review, manual_group_lock, manual_kind_lock,
                resolution_status, note, created_at, updated_at
            )
            VALUES (?, 'manual', 'manual', '2026-09-01', '2026-09-01', 'Legacy Rent', -180000,
                    '2026-09-01', '2026-09-01', '2026-09', -180000, 'expense', ?,
                    0, 0, 0, 1, 1, 'active', 'Old note', '2026-09-01T00:00:00+00:00', '2026-09-01T00:00:00+00:00')
            """,
            (acct_id, gid),
        )
        conn.commit()

        applied = apply_migrations(conn)
        assert "002_enhancements" in applied
        ensure_baseline_seed(conn)
        verify_db_integrity(conn)

        manual_acct = conn.execute("SELECT * FROM accounts WHERE institution = 'manual'").fetchone()
        assert manual_acct is not None
        lines = list_transaction_lines(conn, view_mode="lines", month="2026-09")
        assert len(lines) == 1
        assert lines[0].note == "Old note"
    finally:
        conn.close()


def test_history_safe_template_edit_delete_and_readd() -> None:
    conn = open_connection()
    try:
        rent_gid = int(conn.execute("SELECT id FROM groups WHERE name = 'Rent'").fetchone()["id"])
        item_id = create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Gym",
                group_id=rent_gid,
                expected_amount_cents=4000,
                due_day=5,
                recurrence="monthly",
                effective_from_month="2026-08",
            ),
        )
        mark_template_item_paid(
            conn,
            item_id=item_id,
            payload=MarkTemplatePaidIn(month="2026-08", actual_amount_cents=4000, paid_date="2026-08-05"),
        )
        mark_template_item_paid(
            conn,
            item_id=item_id,
            payload=MarkTemplatePaidIn(month="2026-09", actual_amount_cents=4000, paid_date="2026-09-05"),
        )

        # Edit/rename from 2026-10 onward -> Aug & Sep MUST still show "Gym" at $40.00!
        new_id = update_template_item(
            conn,
            item_id,
            TemplateItemUpdateIn(
                name="Athletic Club",
                expected_amount_cents=5500,
                effective_month="2026-10",
                edit_scope="from_month",
            ),
        )
        assert new_id != item_id

        aug = get_template_checklist(conn, month="2026-08")
        sep = get_template_checklist(conn, month="2026-09")
        oct_c = get_template_checklist(conn, month="2026-10")
        assert aug[0].name == "Gym" and aug[0].expected_amount_cents == 4000 and aug[0].status == "paid"
        assert sep[0].name == "Gym" and sep[0].expected_amount_cents == 4000 and sep[0].status == "paid"
        assert oct_c[0].name == "Athletic Club" and oct_c[0].expected_amount_cents == 5500

        # Delete from 2026-11 onward -> Aug/Sep/Oct untouched; Nov has nothing
        delete_template_item(conn, new_id, from_month="2026-11")
        assert len(get_template_checklist(conn, month="2026-10")) == 1
        assert len(get_template_checklist(conn, month="2026-11")) == 0
        assert len(get_template_checklist(conn, month="2026-08")) == 1

        ended = list_ended_template_items(conn, month="2026-11")
        assert any(e.name == "Athletic Club" and e.effective_to_month == "2026-10" for e in ended)

        # Re-add / resume with the same name starting 2026-12 -> Nov stays empty, Dec shows it cleanly
        resumed_id = resume_template_item(conn, new_id, from_month="2026-12")
        assert len(get_template_checklist(conn, month="2026-11")) == 0
        dec = get_template_checklist(conn, month="2026-12")
        assert len(dec) == 1
        assert dec[0].id == resumed_id
        assert dec[0].name == "Athletic Club"
    finally:
        conn.close()


def test_history_safe_section_group_archive_and_same_name_reactivation() -> None:
    conn = open_connection()
    try:
        sub_sec = int(conn.execute("SELECT id FROM sections WHERE name = 'Subscriptions'").fetchone()["id"])
        stream_gid = int(conn.execute("SELECT id FROM groups WHERE name = 'Streaming & Cloud'").fetchone()["id"])

        create_manual_transaction(
            conn,
            ManualTransactionCreateIn(
                txn_date="2026-09-12",
                description="Music Stream",
                amount_cents=1500,
                kind="expense",
                group_id=stream_gid,
            ),
        )

        # Archive group -> Sep dashboard STILL shows $15.00 in Streaming & Cloud; Nov hides it
        archive_group(conn, stream_gid, from_month="2026-11")
        dash_sep = get_dashboard_summary(conn, month="2026-09")
        sep_groups = {g.group_id: g for s in dash_sep.sections for g in s.groups}
        assert stream_gid in sep_groups
        assert sep_groups[stream_gid].spent_cents == 1500

        dash_nov = get_dashboard_summary(conn, month="2026-11")
        nov_groups = {g.group_id: g for s in dash_nov.sections for g in s.groups}
        assert stream_gid not in nov_groups

        # Re-add with exact same name -> reactivates SAME group_id without IntegrityError!
        reactivated = create_group(
            conn,
            GroupCreate(section_id=sub_sec, name="Streaming & Cloud", monthly_cap_cents=3000),
        )
        assert reactivated.id == stream_gid
        assert reactivated.monthly_cap_cents == 3000

        ent = get_entity_analytics(conn, entity_type="group", entity_id=stream_gid)
        assert ent.all_time_cents == 1500

        # Archive & re-create custom section with same name
        hobbies = create_section(conn, SectionCreate(name="Hobbies", monthly_cap_cents=20000))
        archive_section(conn, hobbies.id, from_month="2026-11")
        assert all(s.id != hobbies.id for s in list_sections_with_groups(conn))
        hobbies_re = create_section(conn, SectionCreate(name="Hobbies", monthly_cap_cents=25000))
        assert hobbies_re.id == hobbies.id
    finally:
        conn.close()


def test_yearly_analytics_and_goal_tracking(client: TestClient) -> None:
    conn = open_connection()
    try:
        groceries_gid = int(conn.execute("SELECT id FROM groups WHERE name = 'Groceries'").fetchone()["id"])
        payroll_gid = int(conn.execute("SELECT id FROM groups WHERE name = 'Payroll'").fetchone()["id"])
        upsert_month_goal(
            conn,
            MonthGoalIn(month="default", spending_goal_cents=100000, savings_target_cents=200000),
        )
        # Aug: $600 spend, $3000 income (under goal)
        create_manual_transaction(
            conn,
            ManualTransactionCreateIn(
                txn_date="2026-08-01",
                description="Paycheck Aug",
                amount_cents=300000,
                kind="income",
                group_id=payroll_gid,
            ),
        )
        create_manual_transaction(
            conn,
            ManualTransactionCreateIn(
                txn_date="2026-08-10",
                description="Grocery Aug",
                amount_cents=60000,
                kind="expense",
                group_id=groceries_gid,
            ),
        )
        # Sep: $1200 spend, $3000 income (over goal)
        create_manual_transaction(
            conn,
            ManualTransactionCreateIn(
                txn_date="2026-09-01",
                description="Paycheck Sep",
                amount_cents=300000,
                kind="income",
                group_id=payroll_gid,
            ),
        )
        create_manual_transaction(
            conn,
            ManualTransactionCreateIn(
                txn_date="2026-09-10",
                description="Grocery Sep",
                amount_cents=120000,
                kind="expense",
                group_id=groceries_gid,
            ),
        )
    finally:
        conn.close()

    resp = client.get("/api/analytics/yearly?year=2026")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["months"]) == 12
    assert data["total_income_cents"] == 600000
    assert data["total_spending_cents"] == 180000
    assert data["total_net_savings_cents"] == 420000
    assert data["active_months_count"] == 2
    assert data["avg_monthly_spending_cents"] == 90000
    assert data["months_with_goal"] == 2
    assert data["months_under_goal"] == 1
    assert data["highest_spend_month"] == "2026-09"
    assert sum(s["total_spent_cents"] for s in data["sections"]) == data["total_spending_cents"]
    for sec in data["sections"]:
        assert sec["total_spent_cents"] == sum(g["total_spent_cents"] for g in sec["groups"])


def test_manual_transactions_lent_paybacks_undo_and_note_box(client: TestClient) -> None:
    conn = open_connection()
    try:
        dining_gid = int(conn.execute("SELECT id FROM groups WHERE name = 'Restaurants'").fetchone()["id"])

        # 1. Manual lent expense: $120 dinner, Alex owes $60
        lent = create_manual_transaction(
            conn,
            ManualTransactionCreateIn(
                txn_date="2026-10-10",
                description="Sushi Dinner",
                amount_cents=12000,
                kind="expense",
                group_id=dining_gid,
                note="Split sushi with Alex",
                tags=["shared"],
                lent_to="Alex",
                lent_amount_cents=6000,
            ),
        )
        assert lent.lent_to == "Alex"
        assert lent.lent_remaining_cents == 6000
        assert lent.note == "Split sushi with Alex"

        dash = get_dashboard_summary(conn, month="2026-10")
        assert dash.owed_to_you_cents == 6000
        assert dash.open_lent_count == 1
        assert dash.spending_cents == 12000
        assert dash.income_cents == 0

        # 2. Record partial manual payback ($25) -> net spend $95, income still $0, remaining $35
        pb1 = record_lent_payback(
            conn,
            txn_id=lent.transaction_id,
            payload=RecordPaybackIn(amount_cents=2500, paid_date="2026-10-12", note="Venmo part 1"),
        )
        assert pb1.lent_transaction.lent_remaining_cents == 3500
        assert pb1.payback_transaction.kind == "reimbursement"

        dash2 = get_dashboard_summary(conn, month="2026-10")
        assert dash2.spending_cents == 9500
        assert dash2.income_cents == 0
        assert dash2.owed_to_you_cents == 3500

        # 3. Link an imported checking inflow (+$35.00 Zelle) -> settles remainder cleanly
        inflow_csv = (
            b"Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\n"
            b'CREDIT,10/14/2026,"ZELLE FROM ALEX",35.00,ACH_CREDIT,1000.00,,\n'
        )
        prev = preview_statement_import(conn, raw_bytes=inflow_csv, file_name="zelle.csv")
        commit_res = commit_statement_import(conn, preview_token=prev.preview_token)
        zelle_line = next(
            ln for ln in list_transaction_lines(conn, view_mode="inbox") if "ZELLE FROM ALEX" in ln.raw_description
        )

        # Save a note ONLY -> MUST keep item in Inbox (needs_review stays True)!
        noted = update_transaction(
            conn,
            txn_id=zelle_line.transaction_id,
            payload=TransactionUpdateIn(note="Checking Alex payback"),
        )
        assert noted.note == "Checking Alex payback"
        assert noted.needs_review is True

        pb2 = record_lent_payback(
            conn,
            txn_id=lent.transaction_id,
            payload=RecordPaybackIn(existing_txn_id=zelle_line.transaction_id),
        )
        assert pb2.lent_transaction.lent_remaining_cents == 0
        assert pb2.payback_transaction.kind == "reimbursement"
        assert pb2.payback_transaction.group_id == dining_gid

        dash3 = get_dashboard_summary(conn, month="2026-10")
        assert dash3.spending_cents == 6000
        assert dash3.income_cents == 0
        assert dash3.owed_to_you_cents == 0
        assert dash3.open_lent_count == 0

        # 4. Undo the Zelle import batch -> reverts lent_settled_cents back to $25 ($35 owed again)!
        undo_import_batch(conn, commit_res.batch.id)
        lent_after_undo = next(
            ln
            for ln in list_transaction_lines(conn, view_mode="lines", lent_status="any")
            if ln.transaction_id == lent.transaction_id
        )
        assert lent_after_undo.lent_settled_cents == 2500
        assert lent_after_undo.lent_remaining_cents == 3500

        # 5. Deleting manual payback decrements lent_settled_cents back to 0
        delete_manual_transaction(conn, pb1.payback_transaction.transaction_id)
        lent_after_del = next(
            ln
            for ln in list_transaction_lines(conn, view_mode="lines", lent_status="open")
            if ln.transaction_id == lent.transaction_id
        )
        assert lent_after_del.lent_settled_cents == 0
        assert lent_after_del.lent_remaining_cents == 6000
    finally:
        conn.close()

    # Check FastAPI health & headers constraint via HTTP endpoint
    r = client.get("/api/transactions", params={"lent_status": "open"})
    assert r.status_code == 200
    assert len(r.json()) == 1
    r_post = client.post(
        "/api/transactions",
        json={
            "txn_date": "2026-10-15",
            "description": "Coffee HTTP",
            "amount_cents": 550,
            "kind": "expense",
            "note": "Via API",
        },
        headers=HEADERS,
    )
    assert r_post.status_code == 200
    assert r_post.json()["note"] == "Via API"
