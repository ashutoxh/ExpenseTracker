from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.backups import create_sqlite_backup, list_backups
from app.db.connection import open_connection
from app.domain.projection import compute_month_projection
from app.domain.radar import RadarCharge, detect_recurring_charges
from app.main import create_app
from app.schemas.models import SplitItemIn
from app.services.imports import commit_statement_import, preview_statement_import
from app.services.transactions import export_lines_csv, list_transaction_lines, replace_splits
from tests.conftest import assert_temp_data_dir

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_projection_7day_blend_and_crossing_date() -> None:
    # Day 3 of Oct (31 days): 3/7 * current_daily($100/d) + 4/7 * trailing($35/d)
    proj = compute_month_projection(
        month="2026-10",
        as_of_date=date(2026, 10, 3),
        spent_so_far_cents=230000,  # $2,000 rent + $300 variable
        income_so_far_cents=500000,
        variable_spent_so_far_cents=30000,  # $100/day
        unpaid_template_due_cents=50000,  # $500 bills due
        trailing_3mo_daily_variable_cents=3500.0,  # $35/day
        spending_goal_cents=350000,
        savings_target_cents=150000,
    )
    # Blended daily = (3/7)*10000 + (4/7)*3500 = 4285.7 + 2000 = 6286 cents/day
    assert 6280 <= proj.blended_daily_variable_cents <= 6290
    assert proj.projected_spending_cents > 350000
    assert proj.projected_spending_status == "bad"
    assert proj.projected_crossing_date is not None
    assert proj.projected_crossing_date.startswith("2026-10-")


def test_recurring_charge_radar_detects_cadences_hikes_and_missed() -> None:
    charges = [
        # Monthly Netflix with price hike on 3rd charge
        RadarCharge(10, "Netflix", 5, "2026-07-15", -1599),
        RadarCharge(10, "Netflix", 5, "2026-08-15", -1599),
        RadarCharge(10, "Netflix", 5, "2026-09-15", -1899),
        # Yearly domain renewal (2x qualifies)
        RadarCharge(11, "Namecheap", 5, "2025-10-01", -1299),
        RadarCharge(11, "Namecheap", 5, "2026-10-01", -1299),
    ]
    res = detect_recurring_charges(
        charges,
        as_of_date=date(2026, 10, 28),
        existing_template_merchant_ids=set(),
        dismissed=set(),
    )
    by_m = {r.merchant_name: r for r in res}
    assert "Netflix" in by_m
    assert by_m["Netflix"].cadence == "monthly"
    assert by_m["Netflix"].price_increase is True
    assert by_m["Netflix"].missed_charge is True  # Oct 15 + 7d grace < Oct 28
    assert "Namecheap" in by_m
    assert by_m["Namecheap"].cadence == "yearly"


def test_localhost_security_blocks_bad_host_and_origin_and_no_cors() -> None:
    app = create_app()
    # Bad Host header (DNS rebinding) -> 403
    with TestClient(app, base_url="http://evil.example.com:8775") as bad_host_client:
        r = bad_host_client.get("/api/health")
        assert r.status_code == 403
        assert "access-control-allow-origin" not in {k.lower() for k in r.headers}

    # Missing or foreign Origin on POST/PATCH/DELETE -> 403
    with TestClient(app, base_url="http://127.0.0.1:8775") as no_origin_client:
        r_get = no_origin_client.get("/api/health")
        assert r_get.status_code == 200
        r_post = no_origin_client.post("/api/sections", json={"name": "Blocked"})
        assert r_post.status_code == 403

        r_bad_origin = no_origin_client.post(
            "/api/sections",
            json={"name": "Blocked"},
            headers={"Origin": "http://evil.example.com"},
        )
        assert r_bad_origin.status_code == 403


def test_tiered_backup_retention_and_csv_export_with_splits(client: TestClient) -> None:
    # Create 25 pre-import backups -> retains last 20; 35 daily -> retains 30; 15 monthly -> retains 12
    base = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(25):
        create_sqlite_backup("pre_import", label=f"b{i:02d}", now=base + timedelta(minutes=i))
    for i in range(35):
        create_sqlite_backup("daily", now=base + timedelta(days=i))
    for i in range(15):
        yr = 2025 + (i // 12)
        mo = (i % 12) + 1
        create_sqlite_backup("monthly", now=datetime(yr, mo, 1, tzinfo=UTC))

    all_b = list_backups()
    assert sum(1 for b in all_b if b["bucket"] == "pre_import") == 20
    assert sum(1 for b in all_b if b["bucket"] == "daily") == 30
    assert sum(1 for b in all_b if b["bucket"] == "monthly") == 12

    # Export CSV lists split lines separately with section, group, tags, merchant
    conn = open_connection()
    try:
        prev = preview_statement_import(
            conn,
            raw_bytes=(FIXTURES / "csv" / "chase_amazon.csv").read_bytes(),
            file_name="chase_amazon.csv",
        )
        commit_statement_import(conn, preview_token=prev.preview_token)
        alaska = next(ln for ln in list_transaction_lines(conn, view_mode="lines") if "ALASKA" in ln.raw_description)
        gids = [int(r["id"]) for r in conn.execute("SELECT id FROM groups WHERE is_unsorted = 0 LIMIT 2").fetchall()]
        replace_splits(
            conn,
            txn_id=alaska.transaction_id,
            splits=[
                SplitItemIn(amount_cents=-3000, group_id=gids[0], note="Part A"),
                SplitItemIn(amount_cents=-1500, group_id=gids[1], note="Part B"),
            ],
        )
        lines = list_transaction_lines(conn, view_mode="lines")
        csv_text = export_lines_csv(lines)
        assert "Part A" in csv_text
        assert "Part B" in csv_text
        assert "yes" in csv_text
    finally:
        conn.close()

    # Check HTTP health works with client fixture
    assert client.get("/api/health").status_code == 200


def test_temp_data_dir_guard_rejects_missing_or_real_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FINANCE_DATA_DIR", raising=False)
    with pytest.raises(RuntimeError, match="FINANCE_DATA_DIR"):
        assert_temp_data_dir()

    monkeypatch.setenv("FINANCE_DATA_DIR", str(Path.home() / "Library" / "Application Support" / "FinanceDashboard"))
    with pytest.raises(RuntimeError, match="non-temp"):
        assert_temp_data_dir()
