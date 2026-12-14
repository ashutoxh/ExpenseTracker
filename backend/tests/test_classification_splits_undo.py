from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.connection import open_connection, verify_db_integrity
from app.domain.matching import PurchaseCandidate, TransferSide, match_refund_to_purchase, pair_card_payments
from app.schemas.models import (
    MarkTemplatePaidIn,
    ResolveDuplicateIn,
    ResolveTemplateMergeIn,
    SplitItemIn,
    TemplateItemCreateIn,
    TransactionUpdateIn,
)
from app.services.analytics import get_dashboard_summary
from app.services.imports import commit_statement_import, preview_statement_import, undo_import_batch
from app.services.template import create_template_item, mark_template_item_paid
from app.services.transactions import (
    list_transaction_lines,
    preview_similar_for_transaction,
    replace_splits,
    resolve_manual_template_merge,
    resolve_possible_duplicate,
    update_transaction,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_strict_transfer_pairing_excludes_venmo_and_sums_to_zero() -> None:
    # Venmo $100 outflow + $100 card refund MUST NOT pair!
    venmo = TransferSide(
        1, 2, "checking", "6789", "chase_checking", "2026-10-05", -10000, "VENMO PAYMENT 1234", "ACH_DEBIT"
    )
    refund = TransferSide(2, 1, "credit_card", "4242", "chase_card", "2026-10-06", 10000, "TARGET RETURN", "Return")
    assert pair_card_payments([venmo], [refund]) == []

    # Real checking card payment + card payment MUST pair
    chk_pay = TransferSide(
        3,
        2,
        "checking",
        "6789",
        "chase_checking",
        "2026-10-05",
        -40000,
        "10/04 Payment To Chase Card Ending IN 4242",
        "ACH_DEBIT",
    )
    crd_pay = TransferSide(
        4, 1, "credit_card", "4242", "chase_card", "2026-10-04", 40000, "Payment Thank You-Mobile", "Payment"
    )
    assert pair_card_payments([chk_pay], [crd_pay]) == [(3, 4)]


def test_end_to_end_transfers_refunds_splits_rules_template_and_undo() -> None:
    conn = open_connection()
    try:
        # 1. Import Chase Amazon CSV + Chase Checking CSV -> $400 payment pairs as transfer!
        p_card = preview_statement_import(
            conn,
            raw_bytes=(FIXTURES / "csv" / "chase_amazon.csv").read_bytes(),
            file_name="chase_amazon.csv",
        )
        c_card = commit_statement_import(conn, preview_token=p_card.preview_token)
        assert c_card.batch.imported_count == 14

        p_chk = preview_statement_import(
            conn,
            raw_bytes=(FIXTURES / "csv" / "chase_checking.csv").read_bytes(),
            file_name="chase_checking.csv",
        )
        c_chk = commit_statement_import(conn, preview_token=p_chk.preview_token)
        assert c_chk.matched_transfers_count >= 1

        # Verify paired transfers sum to zero and are excluded from spending & income
        transfers = list_transaction_lines(conn, view_mode="lines", kind="transfer")
        paired_400 = [t for t in transfers if abs(t.amount_cents) == 40000]
        assert len(paired_400) == 2
        assert sum(t.amount_cents for t in paired_400) == 0

        # 2. Refund matching: exact match on non-Amazon auto-links, Amazon goes to inbox
        decision_exact = match_refund_to_purchase(
            account_id=1,
            merchant_id=10,
            refund_post_date="2026-10-15",
            refund_amount_cents=1804,
            purchases=[
                PurchaseCandidate(101, 1, 10, "2026-10-01", -1804, 5, False, False),
                PurchaseCandidate(102, 1, 10, "2026-10-05", -9999, 6, False, False),
            ],
        )
        assert decision_exact.auto_link is True
        assert decision_exact.inherited_group_id == 5

        decision_amzn = match_refund_to_purchase(
            account_id=1,
            merchant_id=1,
            refund_post_date="2026-10-15",
            refund_amount_cents=1804,
            purchases=[PurchaseCandidate(103, 1, 1, "2026-10-01", -1804, 5, False, True)],
        )
        assert decision_amzn.auto_link is False
        assert decision_amzn.suggested_purchase_ids == [103]

        # 3. 3-way split on ALASKA AIR (-4500 cents) -> verify SQLite trigger, v_lines & startup audit
        alaska = next(
            ln for ln in list_transaction_lines(conn, view_mode="lines") if "ALASKA AIR" in ln.raw_description
        )
        groups = conn.execute("SELECT id, name FROM groups").fetchall()
        gid_by_name = {str(g["name"]): int(g["id"]) for g in groups}

        # Bad split sum must raise ValueError before/at DB trigger
        with pytest.raises(ValueError):
            replace_splits(
                conn,
                txn_id=alaska.transaction_id,
                splits=[
                    SplitItemIn(amount_cents=-2000, group_id=gid_by_name["Travel"]),
                    SplitItemIn(amount_cents=-2000, group_id=gid_by_name["Shopping"]),
                ],
            )

        split_lines = replace_splits(
            conn,
            txn_id=alaska.transaction_id,
            splits=[
                SplitItemIn(amount_cents=-2000, group_id=gid_by_name["Travel"], note="Flight"),
                SplitItemIn(amount_cents=-1500, group_id=gid_by_name["Shopping"], note="Snack"),
                SplitItemIn(amount_cents=-1000, group_id=gid_by_name["Transit"], note="Bag"),
            ],
        )
        assert len(split_lines) == 3
        assert sum(s.amount_cents for s in split_lines) == -4500
        verify_db_integrity(conn)

        # 4. Dashboard invariant: section total == sum of its groups
        dash = get_dashboard_summary(conn, month="2026-10")
        for sec in dash.sections:
            assert sec.spent_cents == sum(g.spent_cents for g in sec.groups)

        # 5. Apply-to-similar rule: categorize one SQ *KHAU GALLI -> preview, create rule, catch next import!
        khau = next(ln for ln in list_transaction_lines(conn, view_mode="lines") if "KHAU GALLI" in ln.raw_description)
        sim_prev = preview_similar_for_transaction(conn, khau.transaction_id)
        assert sim_prev.matching_count == 0  # Only 1 Khau Galli so far
        update_transaction(
            conn,
            txn_id=khau.transaction_id,
            payload=TransactionUpdateIn(
                group_id=gid_by_name["Restaurants"],
                tags=["boston"],
                apply_to_similar=True,
            ),
        )
        next_csv = (
            b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
            b"10/29/2026,10/29/2026,SQ *KHAU GALLI Anytown ST,Food & Drink,Sale,-12.00,\n"
        )
        prev_next = preview_statement_import(conn, raw_bytes=next_csv, file_name="next_khau.csv")
        assert prev_next.rows[0].predicted_group_id == gid_by_name["Restaurants"]
        assert prev_next.rows[0].needs_review is False

        # 6. Hand-paid Rent + imported Rent counts strictly once after merge
        rent_item_id = create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Apartment Rent",
                group_id=gid_by_name["Rent"],
                expected_amount_cents=200000,
                due_day=1,
                recurrence="monthly",
                match_description_contains="RENT APARTMENT",
                amount_tolerance_cents=500,
                date_window_days=5,
            ),
        )
        mark_template_item_paid(
            conn,
            item_id=rent_item_id,
            payload=MarkTemplatePaidIn(month="2026-10", actual_amount_cents=200000, paid_date="2026-10-01"),
        )
        rent_csv = (
            b"Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\n"
            b'DEBIT,10/02/2026,"RENT APARTMENT LLC",-2000.00,ACH_DEBIT,470.58,,\n'
        )
        p_rent = preview_statement_import(conn, raw_bytes=rent_csv, file_name="rent.csv")
        c_rent = commit_statement_import(conn, preview_token=p_rent.preview_token)
        inbox = list_transaction_lines(conn, view_mode="inbox", import_batch_id=c_rent.batch.id)
        merge_links = [
            lk for ln in inbox for lk in ln.links if lk.link_type == "manual_template_merge" and lk.status == "pending"
        ]
        assert len(merge_links) == 1
        resolve_manual_template_merge(
            conn,
            payload=ResolveTemplateMergeIn(action="merge_into_import", link_id=merge_links[0].link_id),
        )
        rent_lines = list_transaction_lines(conn, view_mode="lines", month="2026-10", group_id=gid_by_name["Rent"])
        assert len(rent_lines) == 1
        assert rent_lines[0].amount_cents == -200000

        # 7. Undo rent batch restores manual rent line cleanly & allows re-import of rent.csv!
        undo_import_batch(conn, c_rent.batch.id)
        rent_lines_after_undo = list_transaction_lines(
            conn, view_mode="lines", month="2026-10", group_id=gid_by_name["Rent"]
        )
        assert len(rent_lines_after_undo) == 1
        assert rent_lines_after_undo[0].source == "manual"

        # 8. Undo checking batch leaves card $400 payment back in Inbox as unmatched transfer!
        undo_import_batch(conn, c_chk.batch.id)
        inbox_card = list_transaction_lines(conn, view_mode="inbox")
        assert any(ln.kind == "transfer" and ln.amount_cents == 40000 for ln in inbox_card)

        # Re-importing chase_checking.csv works cleanly after undo
        p_chk2 = preview_statement_import(
            conn,
            raw_bytes=(FIXTURES / "csv" / "chase_checking.csv").read_bytes(),
            file_name="chase_checking.csv",
        )
        assert p_chk2.can_commit is True
        assert p_chk2.counts["new"] == 14
    finally:
        conn.close()


def test_pending_duplicate_excluded_from_totals_until_resolved(client: TestClient) -> None:
    conn = open_connection()
    try:
        # Import Chase Amazon CSV first (source_format='csv')
        p_csv = preview_statement_import(
            conn,
            raw_bytes=(FIXTURES / "csv" / "chase_amazon.csv").read_bytes(),
            file_name="chase_amazon.csv",
        )
        commit_statement_import(conn, preview_token=p_csv.preview_token)
        dash_before = get_dashboard_summary(conn, month="2026-10")

        # Now import a QFX file (source_format='qfx') on the same account with a $45.00 charge
        # within 3 days of ALASKA AIR (-45.00 on 2026-10-03) -> triggers Layer 3 cross-format possible_duplicate!
        qfx_bytes = (
            b"OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\n"
            b"CHARSET:1252\nCOMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n"
            b"<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS>"
            b"<DTSERVER>20261029120000<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1>"
            b"<CREDITCARDMSGSRSV1><CCSTMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>"
            b"<CCSTMTRS><CURDEF>USD<CCACCTFROM><ACCTID>4242</CCACCTFROM><BANKTRANLIST>"
            b"<DTSTART>20261001000000<DTEND>20261028000000"
            b"<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261004000000<TRNAMT>-45.00"
            b"<FITID>202610044242999<NAME>ALASKA AIRLINES SEATTLE</STMTTRN>"
            b"</BANKTRANLIST><LEDGERBAL><BALAMT>-45.00<DTASOF>20261028000000</LEDGERBAL>"
            b"</CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>\n"
        )
        p_shift = preview_statement_import(conn, raw_bytes=qfx_bytes, file_name="cross_format.qfx")
        assert p_shift.counts["possible_duplicate"] == 1
        commit_statement_import(conn, preview_token=p_shift.preview_token)

        # Spending MUST NOT include pending_duplicate row!
        dash_pending = get_dashboard_summary(conn, month="2026-10")
        assert dash_pending.spending_cents == dash_before.spending_cents

        # Confirm keep_both -> now included in spending
        pending_row = next(
            ln for ln in list_transaction_lines(conn, view_mode="inbox") if ln.resolution_status == "pending_duplicate"
        )
        resolve_possible_duplicate(
            conn,
            txn_id=pending_row.transaction_id,
            payload=ResolveDuplicateIn(action="keep_both"),
        )
        dash_after = get_dashboard_summary(conn, month="2026-10")
        assert dash_after.spending_cents == dash_before.spending_cents + 4500
    finally:
        conn.close()
