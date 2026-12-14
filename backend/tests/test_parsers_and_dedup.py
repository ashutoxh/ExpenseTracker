from __future__ import annotations

from pathlib import Path

from app.db.connection import open_connection
from app.domain.dedup import (
    FINGERPRINT_VERSION,
    Layer3Candidate,
    assign_file_fingerprints,
    match_cross_format_possible_duplicates,
    normalize_raw_description_v1,
    validate_qfx_fitids,
)
from app.domain.merchant import clean_merchant_name
from app.parsers.detector import parse_pdf_from_layout, parse_statement_bytes
from app.parsers.pdf_layout import PdfDocumentLayout
from app.services.imports import commit_statement_import, preview_statement_import

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_pdf_layout_fixtures_reconcile_exactly() -> None:
    expected = {
        "chase_checking.layout.json": ("chase_checking", "6789", 14),
        "chase_amazon.layout.json": ("chase_card", "4242", 14),
        "discover_it.layout.json": ("discover", "9012", 9),
    }
    for fname, (inst, last4, row_cnt) in expected.items():
        layout = PdfDocumentLayout.model_validate_json((FIXTURES / "pdf" / fname).read_text())
        res = parse_pdf_from_layout(layout, file_name=fname)
        assert res.institution == inst
        assert res.account_last_four == last4
        assert len(res.rows) == row_cnt
        assert res.errors == []
        assert res.reconciliation_diffs == []
        assert res.unparsed_lines == []


def test_csv_and_qfx_parsers_and_zero_dollar_skip() -> None:
    chase_card_csv = (FIXTURES / "csv" / "chase_amazon.csv").read_bytes()
    res_card = parse_statement_bytes(chase_card_csv, file_name="chase_amazon.csv")
    assert res_card.institution == "chase_card"
    assert len(res_card.rows) == 14
    assert res_card.errors == []

    # Same-day identical MBTA $2.40 charges both preserved with distinct Layer-2 fingerprints
    fps = assign_file_fingerprints(
        [(r.post_date, r.amount_cents, r.description) for r in res_card.rows],
        account_id=1,
    )
    assert len(set(fps)) == len(res_card.rows)

    # $0.00 row skipped and recorded cleanly
    csv_with_zero = chase_card_csv.decode("utf-8") + "10/25/2026,10/25/2026,ZERO AUTH,Shopping,Sale,0.00,\n"
    res_zero = parse_statement_bytes(csv_with_zero.encode("utf-8"), file_name="zero.csv")
    assert len(res_zero.rows) == 14
    assert len(res_zero.skipped_zero_rows) == 1
    assert res_zero.skipped_zero_rows[0].description == "ZERO AUTH"

    # Unknown CSV headers strictly rejected with file/row/reason
    bad_csv = b"Date,Vendor,Total\n2026-10-01,Test,10.00\n"
    res_bad = parse_statement_bytes(bad_csv, file_name="unknown.csv")
    assert res_bad.errors
    assert res_bad.errors[0].file_name == "unknown.csv"
    assert res_bad.errors[0].row_number == 1

    # QFX valid FITIDs vs invalid FITID=0 fallback
    qfx_bytes = (FIXTURES / "qfx" / "chase_amazon.qfx").read_bytes()
    res_qfx = parse_statement_bytes(qfx_bytes, file_name="chase_amazon.qfx")
    assert res_qfx.fitids_valid is True
    assert len(res_qfx.rows) == 5
    assert all(r.fitid is not None for r in res_qfx.rows)

    bad_qfx = qfx_bytes.replace(b"202610044242001", b"0").replace(b"202610134242002", b"0")
    res_qfx_zero = parse_statement_bytes(bad_qfx, file_name="zero_fitid.qfx")
    assert res_qfx_zero.fitids_valid is False
    assert all(r.fitid is None for r in res_qfx_zero.rows)
    assert validate_qfx_fitids(["a", "b"]) is True
    assert validate_qfx_fitids(["a", "a"]) is False
    assert validate_qfx_fitids(["0"]) is False


def test_merchant_cleanup_and_fingerprint_freeze() -> None:
    assert FINGERPRINT_VERSION == 1
    assert normalize_raw_description_v1("  Uber   *Eats  ") == "UBER *EATS"
    assert clean_merchant_name("UBER   *EATS HELP.UBER.COM CA") == "Uber Eats"
    assert clean_merchant_name("UBER   *TRIP HELP.UBER.COM CA") == "Uber"
    assert clean_merchant_name("DD *DOORDASH CHIPOTLE 855-973-1040 CA") == "DoorDash"
    assert clean_merchant_name("AMAZON PRIME*SYNTH0001 Amzn.com/bill WA Order Number D01-123") == "Amazon"


def test_reimport_overlapping_csv_and_layer3_cross_format() -> None:
    conn = open_connection()
    try:
        csv_bytes = (FIXTURES / "csv" / "chase_amazon.csv").read_bytes()
        prev1 = preview_statement_import(conn, raw_bytes=csv_bytes, file_name="oct.csv")
        assert prev1.can_commit is True
        assert prev1.counts["new"] == 14
        commit_statement_import(conn, preview_token=prev1.preview_token)

        # Re-importing exact same file is blocked by SHA-256 with 0 rows added
        prev_same = preview_statement_import(conn, raw_bytes=csv_bytes, file_name="oct_copy.csv")
        assert prev_same.can_commit is False
        assert prev_same.already_imported_batch_id is not None

        # Overlapping CSV with 14 old + 1 new row adds ONLY the 1 new row (2 identical MBTA lines stay deduped!)
        overlap_csv = (
            csv_bytes.decode("utf-8") + "10/27/2026,10/27/2026,SQ *NEW CAFE Anytown ST,Food & Drink,Sale,-6.50,\n"
        )
        prev_ov = preview_statement_import(conn, raw_bytes=overlap_csv.encode("utf-8"), file_name="overlap.csv")
        assert prev_ov.can_commit is True
        assert prev_ov.counts["exact_duplicate"] == 14
        assert prev_ov.counts["new"] == 1

        # Layer-3 pure 1-to-1 cross-format matcher (never compares counters)
        l3_matches = match_cross_format_possible_duplicates(
            [
                Layer3Candidate(0, 1, "2026-10-03", -240, "MBTA BOSTON", "pdf"),
                Layer3Candidate(1, 1, "2026-10-03", -240, "MBTA BOSTON", "pdf"),
            ],
            [
                Layer3Candidate(10, 1, "2026-10-02", -240, "MBTA-55000001 BOSTON", "csv"),
            ],
        )
        assert l3_matches == {0: 10}
    finally:
        conn.close()


def test_statement_reconciliation_blocks_mismatched_csv() -> None:
    conn = open_connection()
    try:
        # Insert a synthetic reconciled PDF statement summary for Discover (9012 -> account 3)
        layout = PdfDocumentLayout.model_validate_json((FIXTURES / "pdf" / "discover_it.layout.json").read_text())
        parsed_pdf = parse_pdf_from_layout(layout, file_name="discover.pdf")
        assert parsed_pdf.statement_summary is not None

        # Store statement row in DB via direct batch + statement insert
        from app.db.connection import db_transaction, utc_now_iso

        now = utc_now_iso()
        with db_transaction(conn):
            cur = conn.execute(
                """
                INSERT INTO import_batches (account_id, file_name, file_format, file_sha256, stored_file_path, row_count, imported_count, status, created_at)
                VALUES (3, 'discover.pdf', 'pdf', 'fakehashpdf', '/tmp/x', 9, 9, 'active', ?)
                """,
                (now,),
            )
            bid = int(cur.lastrowid or 0)
            st = parsed_pdf.statement_summary
            conn.execute(
                """
                INSERT INTO statements (account_id, import_batch_id, period_start, period_end, statement_month, payments_cents, purchases_cents, fees_cents, interest_cents, reconciled_status, created_at)
                VALUES (3, ?, ?, ?, ?, ?, ?, ?, ?, 'reconciled', ?)
                """,
                (
                    bid,
                    st.period_start,
                    st.period_end,
                    st.statement_month,
                    st.payments_cents,
                    st.purchases_cents,
                    st.fees_cents,
                    st.interest_cents,
                    now,
                ),
            )

        # Now try importing a Discover CSV covering 09/27..10/26 with a missing row -> MUST be blocked with diff!
        bad_disc_csv = (
            b"Trans. Date,Post Date,Description,Amount,Category\n"
            b"09/27/2026,09/27/2026,START,1.00,Merchandise\n"
            b"10/26/2026,10/26/2026,END,2.00,Merchandise\n"
        )
        prev = preview_statement_import(conn, raw_bytes=bad_disc_csv, file_name="bad_disc.csv")
        assert prev.can_commit is False
        assert prev.reconciliation_diffs
    finally:
        conn.close()
