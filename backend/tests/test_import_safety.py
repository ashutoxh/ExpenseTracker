from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.config import get_app_paths
from app.db import backups
from app.db.connection import MIGRATIONS_DIR, initialize_database, open_connection
from app.db.seed import ensure_baseline_seed
from app.schemas.models import MarkTemplatePaidIn, ResolveDuplicateIn, ResolveTemplateMergeIn, TemplateItemCreateIn
from app.services.imports import commit_statement_import, preview_statement_import, undo_import_batch
from app.services.template import create_template_item, get_template_checklist, mark_template_item_paid
from app.services.transactions import resolve_manual_template_merge, resolve_possible_duplicate

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CARD = (FIXTURES / "csv" / "chase_amazon.csv").read_bytes()


def _rename_food(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute("UPDATE sections SET name = 'Meals' WHERE name = 'Food'")
        conn.execute("UPDATE groups SET name = 'Markets' WHERE name = 'Groceries'")


def _food_name(conn: sqlite3.Connection) -> str:
    return str(conn.execute("SELECT name FROM sections WHERE name IN ('Food','Meals') ORDER BY id").fetchone()[0])


def test_migration_validates_recovery_and_preserves_customizations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FINANCE_DATA_DIR", str(tmp_path / "upgrade"))
    # A pre-existing version 002 database, with user edits and no startup backups.
    with closing(open_connection()) as old:
        for name in ("001_init", "002_enhancements"):
            old.executescript((MIGRATIONS_DIR / f"{name}.sql").read_text())
            old.execute("INSERT INTO schema_migrations VALUES (?, '2026-01-01')", (name,))
            old.commit()
        ensure_baseline_seed(old)
        _rename_food(old)
        with old:
            old.execute("DELETE FROM rules")
    initialize_database()
    initialize_database()
    files = list(get_app_paths().pre_import_backups_dir.glob("*-pre-migration.db"))
    assert len(files) == 1
    with closing(sqlite3.connect(files[0])) as recovery:
        assert recovery.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert recovery.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 2
        assert _food_name(recovery) == "Meals"
    for _ in range(2):
        with closing(open_connection()) as live:
            assert live.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(
                list(MIGRATIONS_DIR.glob("*.sql"))
            )
            assert not live.execute("SELECT 1 FROM sections WHERE name='Food'").fetchone()
            assert not live.execute("SELECT 1 FROM groups WHERE name='Groceries'").fetchone()
            assert not live.execute("SELECT 1 FROM rules").fetchone()
            assert _food_name(live) == "Meals"
        backups.restore_sqlite_backup(files[0])


def test_restore_oldest_backup_when_retention_full_and_invalidate_preview() -> None:
    oldest = backups.create_sqlite_backup("pre_import")
    assert oldest is not None
    with closing(open_connection()) as live:
        _rename_food(live)
        preview = preview_statement_import(live, raw_bytes=CARD, file_name="card.csv")
    for _ in range(backups.RETENTION_LIMITS["pre_import"] - 1):
        backups.create_sqlite_backup("pre_import")
    recovery = backups.restore_sqlite_backup(oldest)
    with closing(open_connection()) as live, closing(sqlite3.connect(recovery)) as original:
        assert _food_name(live) == "Food"
        assert _food_name(original) == "Meals"
        with pytest.raises(ValueError, match="expired"):
            commit_statement_import(live, preview_token=preview.preview_token)
    assert len(backups.list_backups()) == backups.RETENTION_LIMITS["pre_import"]


def test_bad_backup_and_failed_restore_do_not_change_live_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate = backups.create_sqlite_backup("pre_import")
    assert candidate is not None
    with closing(open_connection()) as live:
        _rename_food(live)

    invalid = tmp_path / "invalid.db"
    with pytest.raises(RuntimeError):
        backups.restore_sqlite_backup(invalid)
    assert not invalid.exists()
    invalid.write_bytes(b"not a database")
    with pytest.raises(RuntimeError):
        backups.restore_sqlite_backup(invalid)
    invalid.write_bytes(candidate.read_bytes())
    with closing(sqlite3.connect(invalid)) as partial:
        partial.execute("DROP TABLE rules")
    with pytest.raises(RuntimeError, match="incomplete data"):
        backups.restore_sqlite_backup(invalid)
    assert len(backups.list_backups()) == 1

    verify = backups.verify_db_integrity

    def fail_after_copy(conn: sqlite3.Connection) -> None:
        if (
            conn.execute("PRAGMA database_list").fetchone()[2] == str(get_app_paths().db_path)
            and _food_name(conn) == "Food"
        ):
            raise RuntimeError("simulated live verification failure")
        verify(conn)

    monkeypatch.setattr(backups, "verify_db_integrity", fail_after_copy)
    with pytest.raises(RuntimeError, match="original data has been restored"):
        backups.restore_sqlite_backup(candidate)
    with closing(open_connection()) as live:
        assert _food_name(live) == "Meals"
    assert any("pre-restore" in str(x["file_name"]) for x in backups.list_backups())


def test_two_valid_bank_ids_survive_separate_exports_and_overlap() -> None:
    fixture = (FIXTURES / "qfx" / "chase_amazon.qfx").read_bytes()
    parts = fixture.split(b"<STMTTRN>")

    def single(n: int) -> bytes:
        return (
            parts[0]
            + b"<STMTTRN>"
            + parts[n].split(b"</STMTTRN>")[0]
            + b"</STMTTRN>"
            + parts[-1].split(b"</STMTTRN>")[-1]
        )

    with closing(open_connection()) as conn:
        for idx in (4, 5):
            p = preview_statement_import(conn, raw_bytes=single(idx), file_name="individual.qfx")
            assert p.counts["new"] == 1
            assert p.rows[0].amount_cents == -240
            commit_statement_import(conn, preview_token=p.preview_token)
        overlap = preview_statement_import(conn, raw_bytes=fixture, file_name="all.qfx")
        assert overlap.counts["exact_duplicate"] == 2
        assert overlap.counts["new"] == 3
        commit_statement_import(conn, preview_token=overlap.preview_token)
        no_ids = fixture.replace(b"202610044242001", b"0")
        fallback = preview_statement_import(conn, raw_bytes=no_ids, file_name="missing.qfx")
        assert not fallback.fitids_valid and fallback.counts["exact_duplicate"] == 5
        assert not fallback.can_commit
        # CSV posts these one day later. Keep both as potential matches.
        csv = preview_statement_import(conn, raw_bytes=CARD, file_name="card.csv")
        assert sum(r.dedup_status == "possible_duplicate" for r in csv.rows if r.amount_cents == -240) == 2
        assert conn.execute("SELECT COUNT(DISTINCT fingerprint) FROM transactions").fetchone()[0] == 5


def test_multiple_qfx_statements_cannot_be_partially_imported() -> None:
    fixture = (FIXTURES / "qfx" / "chase_amazon.qfx").read_bytes()
    block = fixture[fixture.index(b"<CCSTMTTRNRS>") : fixture.index(b"</CREDITCARDMSGSRSV1>")]
    multi = fixture.replace(block, block + block.replace(b"<ACCTID>4242", b"<ACCTID>9898"))
    with closing(open_connection()) as conn:
        preview = preview_statement_import(conn, raw_bytes=multi, file_name="both.qfx")
        assert not preview.can_commit
        assert "multiple statements" in (preview.block_reason or "")


def test_account_validation_and_changed_preview() -> None:
    with closing(open_connection()) as conn:
        for bad_id in (2, 3, 4, 999):
            with pytest.raises(ValueError, match="compatible"):
                preview_statement_import(conn, raw_bytes=CARD, file_name="card.csv", override_account_id=bad_id)
        with conn:
            conn.execute("UPDATE accounts SET last_four='9999' WHERE id=1")
        with pytest.raises(ValueError, match="last four"):
            preview_statement_import(
                conn, raw_bytes=(FIXTURES / "qfx" / "chase_amazon.qfx").read_bytes(), file_name="card.qfx"
            )
        with conn:
            conn.execute(
                "INSERT INTO accounts (name,institution,account_type,created_at) VALUES ('Second','chase_card','credit_card','2026-10-01')"
            )
        with pytest.raises(ValueError, match="More than one"):
            preview_statement_import(conn, raw_bytes=CARD, file_name="card.csv")
        with conn:
            conn.execute("UPDATE accounts SET last_four='4242' WHERE id=1")
        qfx = (FIXTURES / "qfx" / "chase_amazon.qfx").read_bytes()
        assert preview_statement_import(conn, raw_bytes=qfx, file_name="card.qfx").account_id == 1
        second_id = conn.execute("SELECT id FROM accounts WHERE name='Second'").fetchone()[0]
        with pytest.raises(ValueError, match="compatible"):
            preview_statement_import(conn, raw_bytes=qfx, file_name="card.qfx", override_account_id=second_id)
        p = preview_statement_import(conn, raw_bytes=CARD, file_name="card.csv", override_account_id=1)
        with conn:
            conn.execute("UPDATE accounts SET is_active=0 WHERE id=1")
        with pytest.raises(ValueError, match="compatible"):
            commit_statement_import(conn, preview_token=p.preview_token)
        assert not conn.execute("SELECT 1 FROM import_batches").fetchone()


def test_exact_duplicate_recheck_and_undo_of_the_original() -> None:
    with closing(open_connection()) as conn:
        card = preview_statement_import(conn, raw_bytes=CARD, file_name="card.csv")
        qfx = (FIXTURES / "qfx" / "chase_amazon.qfx").read_bytes()
        stale = preview_statement_import(conn, raw_bytes=qfx, file_name="card.qfx")
        batch = commit_statement_import(conn, preview_token=card.preview_token)
        with pytest.raises(ValueError, match="ledger changed"):
            commit_statement_import(conn, preview_token=stale.preview_token)

        second = preview_statement_import(conn, raw_bytes=qfx, file_name="card.qfx")
        assert second.counts["possible_duplicate"] >= 2
        saved = commit_statement_import(conn, preview_token=second.preview_token)
        pending = conn.execute("SELECT id FROM transactions WHERE resolution_status='pending_duplicate'").fetchall()
        resolve_possible_duplicate(conn, txn_id=pending[0][0], payload=ResolveDuplicateIn(action="discard_incoming"))
        overlap = preview_statement_import(conn, raw_bytes=qfx + b"\n", file_name="overlap.qfx")
        assert not overlap.can_commit
        assert overlap.counts["exact_duplicate"] == len(second.rows)

        undo_import_batch(conn, batch.batch.id)
        assert not conn.execute("SELECT 1 FROM transactions WHERE resolution_status!='active'").fetchone()
        assert conn.execute("SELECT COUNT(*) FROM v_lines").fetchone()[0] == saved.batch.imported_count
        for txn in pending:
            assert conn.execute("SELECT needs_review FROM transactions WHERE id=?", (txn[0],)).fetchone()[0] == 1


def test_undo_restores_manual_payment_link_and_reimport_prompts_for_merge() -> None:
    with closing(open_connection()) as conn:
        gid = int(conn.execute("SELECT id FROM groups WHERE name='Rent'").fetchone()[0])
        item = create_template_item(
            conn,
            TemplateItemCreateIn(
                name="Rent",
                group_id=gid,
                expected_amount_cents=200000,
                due_day=1,
                match_description_contains="RENT APARTMENT",
                effective_from_month="2026-10",
            ),
        )
        manual = mark_template_item_paid(
            conn,
            item_id=item,
            payload=MarkTemplatePaidIn(
                month="2026-10",
                actual_amount_cents=200000,
                paid_date="2026-10-01",
            ),
        )
        data = (
            b"Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\n"
            b'DEBIT,10/02/2026,"RENT APARTMENT LLC",-2000.00,ACH_DEBIT,470.58,,\n'
        )
        for _ in range(2):
            preview = preview_statement_import(conn, raw_bytes=data, file_name="rent.csv")
            result = commit_statement_import(conn, preview_token=preview.preview_token)
            pending = conn.execute(
                "SELECT id FROM links WHERE link_type='manual_template_merge' AND status='pending'"
            ).fetchone()
            assert pending
            resolve_manual_template_merge(
                conn, payload=ResolveTemplateMergeIn(action="merge_into_import", link_id=pending[0])
            )
            undo_import_batch(conn, result.batch.id)
            restored = get_template_checklist(conn, month="2026-10")[0]
            assert restored.status == "paid" and restored.matched_txn_id == manual
            assert conn.execute("SELECT SUM(amount_cents) FROM v_lines").fetchone()[0] == -200000
