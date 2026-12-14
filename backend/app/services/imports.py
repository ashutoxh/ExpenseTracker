from __future__ import annotations

import hashlib
import secrets
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.config import ensure_data_dirs
from app.db.backups import create_sqlite_backup
from app.db.connection import database_write_lock, db_transaction, utc_now_iso
from app.domain.dedup import (
    FINGERPRINT_VERSION,
    Layer3Candidate,
    compute_fingerprint_v1,
    match_cross_format_possible_duplicates,
    normalize_raw_description_v1,
)
from app.parsers.detector import parse_statement_bytes
from app.parsers.types import (
    ParsedRow,
    ParseError,
    ParseResult,
    ReconciliationFieldDiff,
)
from app.schemas.models import (
    ImportBatchOut,
    ImportCommitResponse,
    ImportPreviewResponse,
    PreviewRowOut,
)
from app.services.classification import (
    classify_candidate_row,
    get_group_id_by_name,
    get_or_create_merchant,
    get_unsorted_group_id,
    load_alias_map,
    load_enabled_rules,
    reconcile_post_commit_links,
)


@dataclass
class CachedPreview:
    raw_bytes: bytes
    response: ImportPreviewResponse
    parse_result: ParseResult
    override_account_id: int | None
    created_at: datetime


_PREVIEW_CACHE: dict[str, CachedPreview] = {}


def _prune_preview_cache() -> None:
    cutoff = datetime.now(UTC) - timedelta(minutes=30)
    for key, cached in list(_PREVIEW_CACHE.items()):
        if cached.created_at < cutoff:
            del _PREVIEW_CACHE[key]
    while len(_PREVIEW_CACHE) > 25:
        del _PREVIEW_CACHE[next(iter(_PREVIEW_CACHE))]


def clear_import_previews() -> None:
    """A restore changes the meaning of IDs captured by previews in other tabs."""
    with database_write_lock:
        _PREVIEW_CACHE.clear()


def _resolve_account_row(
    conn: sqlite3.Connection,
    *,
    institution: str,
    last_four: str | None,
    override_account_id: int | None,
) -> sqlite3.Row:
    account_type = "checking" if institution == "chase_checking" else "credit_card"
    candidates = conn.execute(
        "SELECT * FROM accounts WHERE institution = ? AND account_type = ? AND is_active = 1",
        (institution, account_type),
    ).fetchall()
    if last_four:
        matches = [r for r in candidates if r["last_four"] == last_four]
        candidates = matches or [r for r in candidates if not r["last_four"]]
    if override_account_id is not None:
        candidates = [r for r in candidates if r["id"] == override_account_id]
        if not candidates:
            raise ValueError("This statement does not match the selected account. Choose a compatible active account.")
    if not candidates:
        raise ValueError("No active account matches this statement. Check the institution and last four digits.")
    if len(candidates) != 1:
        raise ValueError("More than one account matches this statement. Select the destination account.")
    return candidates[0]


def _identify_rows(
    conn: sqlite3.Connection, account_id: int, rows: list[ParsedRow]
) -> tuple[list[str], list[int | None]]:
    """Give bank IDs precedence without changing immutable v1 fingerprints.

    Overlapping QFX exports can each contain one of two identical charges.
    A matching ID consumes no additional occurrence. A new valid ID skips
    slots held by other valid IDs, but can still match an ID-less CSV row.
    """
    by_fitid: dict[str, tuple[str, int]] = {}
    by_fp: dict[str, tuple[str | None, int]] = {}
    for stored in conn.execute(
        """
        SELECT COALESCE(l.target_txn_id, t.id) AS id, t.fitid, t.fingerprint FROM transactions t
        LEFT JOIN links l ON l.source_txn_id = t.id AND l.link_type = 'possible_duplicate' AND l.status = 'active'
        WHERE account_id = ? AND source = 'import'
          AND (resolution_status != 'superseded' OR l.id IS NOT NULL)
        ORDER BY resolution_status = 'superseded' DESC
        """,
        (account_id,),
    ):
        if stored["fitid"]:
            by_fitid[stored["fitid"]] = (stored["fingerprint"], stored["id"])
        by_fp[stored["fingerprint"]] = (stored["fitid"], stored["id"])

    occurrences: Counter[tuple[str, int, str]] = Counter()
    fingerprints: list[str] = []
    matched: list[int | None] = []
    for row in rows:
        if row.fitid and row.fitid in by_fitid:
            fp, txn_id = by_fitid[row.fitid]
            fingerprints.append(fp)
            matched.append(txn_id)
            continue
        key = (row.post_date, row.amount_cents, normalize_raw_description_v1(row.description))
        while True:
            occurrences[key] += 1
            fp = compute_fingerprint_v1(
                account_id=account_id,
                post_date=row.post_date,
                amount_cents=row.amount_cents,
                raw_description=row.description,
                occurrence_index=occurrences[key],
            )
            existing = by_fp.get(fp)
            if not row.fitid or not existing or not existing[0]:
                break
        fingerprints.append(fp)
        matched.append(existing[1] if existing else None)
    return fingerprints, matched


def _check_statement_reconciliation_for_non_pdf(
    conn: sqlite3.Connection,
    *,
    account_id: int,
    account_type: str,
    parse_result: ParseResult,
) -> tuple[list[ReconciliationFieldDiff], str | None, int]:
    """Check if a CSV/QFX import overlaps a stored PDF statement's FULL period.

    Per spec: the first real CSV or QFX import that covers a stored statement period
    must reconcile against that statement's totals or it's blocked with the diff.
    """
    if parse_result.file_format == "pdf" or not parse_result.rows:
        return [], None, 0

    min_date = min(r.post_date for r in parse_result.rows)
    max_date = max(r.post_date for r in parse_result.rows)

    statements = conn.execute(
        """
        SELECT * FROM statements
        WHERE account_id = ?
        ORDER BY period_end DESC
        """,
        (account_id,),
    ).fetchall()

    checked = 0
    for stmt in statements:
        p_start = str(stmt["period_start"])
        p_end = str(stmt["period_end"])
        # Check if this CSV/QFX import covers the full statement period
        if not (min_date <= p_start and max_date >= p_end):
            continue

        # Check existing non-PDF rows already in DB for this period; only enforce on first coverage
        existing_non_pdf = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM transactions
            WHERE account_id = ?
              AND source_format IN ('csv', 'qfx')
              AND resolution_status = 'active'
              AND post_date BETWEEN ? AND ?
            """,
            (account_id, p_start, p_end),
        ).fetchone()
        if existing_non_pdf is not None and int(existing_non_pdf["cnt"]) > 0:
            continue

        checked += 1
        period_rows = [r for r in parse_result.rows if p_start <= r.post_date <= p_end]
        diffs: list[ReconciliationFieldDiff] = []

        if account_type == "checking":
            parsed_dep = sum(r.amount_cents for r in period_rows if r.amount_cents > 0)
            parsed_wd = sum(r.amount_cents for r in period_rows if r.amount_cents < 0)
            exp_dep = stmt["deposits_cents"]
            exp_wd = stmt["withdrawals_cents"]
            if exp_dep is not None and parsed_dep != int(exp_dep):
                diffs.append(
                    ReconciliationFieldDiff(
                        field=f"Deposits ({p_start}..{p_end})",
                        statement_cents=int(exp_dep),
                        parsed_cents=parsed_dep,
                        diff_cents=parsed_dep - int(exp_dep),
                    )
                )
            if exp_wd is not None and parsed_wd != int(exp_wd):
                diffs.append(
                    ReconciliationFieldDiff(
                        field=f"Withdrawals ({p_start}..{p_end})",
                        statement_cents=int(exp_wd),
                        parsed_cents=parsed_wd,
                        diff_cents=parsed_wd - int(exp_wd),
                    )
                )
        else:
            parsed_in = sum(r.amount_cents for r in period_rows if r.amount_cents > 0)
            parsed_out = sum(r.amount_cents for r in period_rows if r.amount_cents < 0)
            exp_pay = stmt["payments_cents"]
            exp_pur = (
                int(stmt["purchases_cents"] or 0) + int(stmt["fees_cents"] or 0) + int(stmt["interest_cents"] or 0)
            )
            if exp_pay is not None and parsed_in != int(exp_pay):
                diffs.append(
                    ReconciliationFieldDiff(
                        field=f"Payments & Credits ({p_start}..{p_end})",
                        statement_cents=int(exp_pay),
                        parsed_cents=parsed_in,
                        diff_cents=parsed_in - int(exp_pay),
                    )
                )
            if stmt["purchases_cents"] is not None and parsed_out != exp_pur:
                diffs.append(
                    ReconciliationFieldDiff(
                        field=f"Purchases/Fees/Interest ({p_start}..{p_end})",
                        statement_cents=exp_pur,
                        parsed_cents=parsed_out,
                        diff_cents=parsed_out - exp_pur,
                    )
                )

        if diffs:
            return (
                diffs,
                f"Import covers statement period {p_start} to {p_end} but totals do not reconcile.",
                checked,
            )

    return [], None, checked


def preview_statement_import(
    conn: sqlite3.Connection,
    *,
    raw_bytes: bytes,
    file_name: str,
    override_account_id: int | None = None,
) -> ImportPreviewResponse:
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    parse_result = parse_statement_bytes(raw_bytes, file_name=file_name)

    with database_write_lock:
        response = _build_preview(
            conn,
            parse_result=parse_result,
            file_sha256=file_sha256,
            override_account_id=override_account_id,
            token=secrets.token_urlsafe(24),
        )
        if response.can_commit:
            _PREVIEW_CACHE[response.preview_token] = CachedPreview(
                raw_bytes=raw_bytes,
                response=response,
                parse_result=parse_result,
                override_account_id=override_account_id,
                created_at=datetime.now(UTC),
            )
        _prune_preview_cache()
        return response


def _build_preview(
    conn: sqlite3.Connection,
    *,
    parse_result: ParseResult,
    file_sha256: str,
    override_account_id: int | None,
    token: str,
) -> ImportPreviewResponse:
    try:
        account_row = _resolve_account_row(
            conn,
            institution=parse_result.institution,
            last_four=parse_result.account_last_four,
            override_account_id=override_account_id,
        )
    except ValueError as exc:
        # Unsupported files have no reliable institution. Do not suggest
        # changing accounts when the real problem is the file itself.
        if parse_result.errors and not parse_result.rows:
            raise ValueError(parse_result.errors[0].reason) from exc
        raise
    account_id = int(account_row["id"])
    account_name = str(account_row["name"])
    account_type = str(account_row["account_type"])

    # Whole-file SHA-256 duplicate check against active batches
    existing_batch = conn.execute(
        "SELECT id FROM import_batches WHERE file_sha256 = ? AND status = 'active' LIMIT 1",
        (file_sha256,),
    ).fetchone()
    already_batch_id = int(existing_batch["id"]) if existing_batch is not None else None

    fingerprints, matched_ids = _identify_rows(conn, account_id, parse_result.rows)
    matched_existing = set(matched_ids)
    exact_dup_flags = [already_batch_id is not None or tid is not None for tid in matched_ids]
    remaining_for_layer3: list[Layer3Candidate] = []
    for idx, row in enumerate(parse_result.rows):
        if not exact_dup_flags[idx]:
            remaining_for_layer3.append(
                Layer3Candidate(
                    index=idx,
                    account_id=account_id,
                    post_date=row.post_date,
                    amount_cents=row.amount_cents,
                    description=row.description,
                    source_format=parse_result.file_format,
                )
            )

    # Layer 3 cross-format possible duplicate check (against other imported formats only;
    # manual template bills are handled by manual_template_merge!)
    existing_l3_rows = conn.execute(
        """
        SELECT id, account_id, post_date, amount_cents, raw_description, source_format
        FROM transactions
        WHERE account_id = ?
          AND source = 'import'
          AND source_format != ?
          AND resolution_status = 'active'
        """,
        (account_id, parse_result.file_format),
    ).fetchall()
    existing_l3 = [
        Layer3Candidate(
            index=int(r["id"]),
            account_id=int(r["account_id"]),
            post_date=str(r["post_date"]),
            amount_cents=int(r["amount_cents"]),
            description=str(r["raw_description"]),
            source_format=str(r["source_format"]),
        )
        for r in existing_l3_rows
        if r["id"] not in matched_existing
    ]
    possible_dup_map = match_cross_format_possible_duplicates(remaining_for_layer3, existing_l3)

    # Classification preview
    unsorted_id = get_unsorted_group_id(conn)
    rewards_id = get_group_id_by_name(conn, "Rewards")
    rules = load_enabled_rules(conn)
    alias_map = load_alias_map(conn)
    group_names = {int(r["id"]): str(r["name"]) for r in conn.execute("SELECT id, name FROM groups").fetchall()}

    preview_rows: list[PreviewRowOut] = []
    new_count = 0
    exact_dup_count = 0
    possible_dup_count = 0

    for idx, row in enumerate(parse_result.rows):
        fp = fingerprints[idx]
        if exact_dup_flags[idx]:
            dedup_status = "exact_duplicate"
            possible_dup_of = None
            possible_reason = None
            exact_dup_count += 1
        elif idx in possible_dup_map:
            dedup_status = "possible_duplicate"
            possible_dup_of = possible_dup_map[idx]
            possible_reason = "Same amount within 3 days from a different file format"
            possible_dup_count += 1
        else:
            dedup_status = "new"
            possible_dup_of = None
            possible_reason = None
            new_count += 1

        cls = classify_candidate_row(
            conn,
            account_id=account_id,
            account_type=account_type,
            description=row.description,
            amount_cents=row.amount_cents,
            raw_category=row.raw_category,
            raw_type=row.raw_type,
            rules=rules,
            alias_map=alias_map,
            unsorted_group_id=unsorted_id,
            rewards_group_id=rewards_id,
        )
        pred_gid = int(cls["group_id"])  # type: ignore[arg-type]
        sugg_gid = int(cls["suggested_group_id"]) if cls["suggested_group_id"] is not None else None  # type: ignore[arg-type]
        needs_rev = bool(cls["needs_review"]) or dedup_status == "possible_duplicate"
        rev_reason = (
            "Possible duplicate (confirm keep or discard)"
            if dedup_status == "possible_duplicate"
            else (str(cls["review_reason"]) if cls["review_reason"] else None)
        )

        preview_rows.append(
            PreviewRowOut(
                row_number=row.row_number,
                txn_date=row.txn_date,
                post_date=row.post_date,
                description=row.description,
                clean_merchant=str(cls["clean_merchant"]),
                amount_cents=row.amount_cents,
                raw_category=row.raw_category,
                raw_type=row.raw_type,
                fitid=row.fitid,
                fingerprint=fp,
                dedup_status=dedup_status,  # type: ignore[arg-type]
                possible_duplicate_of_txn_id=possible_dup_of,
                possible_duplicate_reason=possible_reason,
                predicted_kind=str(cls["kind"]),  # type: ignore[arg-type]
                predicted_group_id=pred_gid,
                predicted_group_name=group_names.get(pred_gid, "Unsorted"),
                suggested_group_id=sugg_gid,
                suggested_group_name=group_names.get(sugg_gid) if sugg_gid else None,
                needs_review=needs_rev,
                review_reason=rev_reason,
            )
        )

    all_diffs = list(parse_result.reconciliation_diffs)
    block_reason: str | None = None
    checked = 0

    if already_batch_id is not None:
        block_reason = f"This file was already imported in batch #{already_batch_id}. No rows will be added."
    elif parse_result.errors:
        first_err = parse_result.errors[0]
        block_reason = (
            f"{first_err.file_name} (row/page {first_err.row_number or first_err.page_number}): {first_err.reason}"
        )
    elif not parse_result.rows and parse_result.statement_summary is None:
        block_reason = "There are no non-zero transactions to import."
    elif all_diffs:
        block_reason = "Parsed transactions do not reconcile with PDF statement summary totals."
    else:
        non_pdf_diffs, non_pdf_reason, checked = _check_statement_reconciliation_for_non_pdf(
            conn,
            account_id=account_id,
            account_type=account_type,
            parse_result=parse_result,
        )
        if non_pdf_diffs:
            all_diffs.extend(non_pdf_diffs)
            block_reason = non_pdf_reason
        elif not new_count and not possible_dup_count and not parse_result.statement_summary:
            block_reason = "All transactions are already in the ledger. No new rows to save."

    return ImportPreviewResponse(
        preview_token=token,
        file_name=parse_result.file_name,
        file_sha256=file_sha256,
        already_imported_batch_id=already_batch_id,
        institution=parse_result.institution,
        file_format=parse_result.file_format,
        account_id=account_id,
        account_name=account_name,
        fitids_valid=parse_result.fitids_valid,
        can_commit=block_reason is None,
        block_reason=block_reason,
        statement_summary=parse_result.statement_summary,
        reconciliation_diffs=all_diffs,
        unparsed_lines=parse_result.unparsed_lines,
        errors=parse_result.errors,
        skipped_zero_rows=parse_result.skipped_zero_rows,
        rows=preview_rows,
        counts={
            "total_parsed": len(parse_result.rows),
            "new": new_count,
            "exact_duplicate": exact_dup_count,
            "possible_duplicate": possible_dup_count,
            "skipped_zero": len(parse_result.skipped_zero_rows),
            "errors": len(parse_result.errors),
            "statements_checked": checked,
        },
    )


def commit_statement_import(
    conn: sqlite3.Connection,
    *,
    preview_token: str,
) -> ImportCommitResponse:
    with database_write_lock:
        _prune_preview_cache()
        cached = _PREVIEW_CACHE.pop(preview_token, None)
        if cached is None:
            raise ValueError("Import preview expired or not found. Preview the file again.")
        return _commit_preview(conn, cached)


def _commit_preview(conn: sqlite3.Connection, cached: CachedPreview) -> ImportCommitResponse:
    refreshed = _build_preview(
        conn,
        parse_result=cached.parse_result,
        file_sha256=cached.response.file_sha256,
        override_account_id=cached.override_account_id,
        token=cached.response.preview_token,
    )
    if refreshed != cached.response:
        raise ValueError(refreshed.block_reason or "The ledger changed. Preview the file again before saving.")
    # Take pre-import backup BEFORE mutating DB
    if create_sqlite_backup("pre_import", label="pre-import") is None:
        raise RuntimeError("Could not create a recovery copy before import.")

    paths = ensure_data_dirs()
    now = utc_now_iso()
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in refreshed.file_name)
    stored_path = paths.imports_dir / f"{refreshed.file_sha256[:12]}-{safe_name}"

    parse_res = cached.parse_result
    refreshed_rows = refreshed.rows

    new_inbox_count = 0
    batch_id = 0

    with db_transaction(conn):
        cur_batch = conn.execute(
            """
            INSERT INTO import_batches (
                account_id, file_name, file_format, file_sha256, stored_file_path,
                row_count, imported_count, duplicate_count, skipped_zero_count, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (
                refreshed.account_id,
                refreshed.file_name,
                refreshed.file_format,
                refreshed.file_sha256,
                str(stored_path),
                len(parse_res.rows),
                refreshed.counts["new"] + refreshed.counts["possible_duplicate"],
                refreshed.counts["exact_duplicate"],
                len(parse_res.skipped_zero_rows),
                now,
            ),
        )
        assert cur_batch.lastrowid is not None
        batch_id = int(cur_batch.lastrowid)

        if parse_res.statement_summary is not None:
            st = parse_res.statement_summary
            conn.execute(
                """
                INSERT INTO statements (
                    account_id, import_batch_id, period_start, period_end, statement_month,
                    beginning_balance_cents, ending_balance_cents, payments_cents,
                    purchases_cents, fees_cents, interest_cents, deposits_cents,
                    withdrawals_cents, reconciled_status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reconciled', ?)
                """,
                (
                    refreshed.account_id,
                    batch_id,
                    st.period_start,
                    st.period_end,
                    st.statement_month,
                    st.beginning_balance_cents,
                    st.ending_balance_cents,
                    st.payments_cents,
                    st.purchases_cents,
                    st.fees_cents,
                    st.interest_cents,
                    st.deposits_cents,
                    st.withdrawals_cents,
                    now,
                ),
            )

        rules = load_enabled_rules(conn)
        alias_map = load_alias_map(conn)
        unsorted_id = get_unsorted_group_id(conn)
        rewards_id = get_group_id_by_name(conn, "Rewards")
        acct_row = conn.execute("SELECT account_type FROM accounts WHERE id = ?", (refreshed.account_id,)).fetchone()
        assert acct_row is not None
        account_type = str(acct_row["account_type"])

        for idx, p_row in enumerate(parse_res.rows):
            prev_row = refreshed_rows[idx]
            if prev_row.dedup_status == "exact_duplicate":
                continue

            cls = classify_candidate_row(
                conn,
                account_id=refreshed.account_id,
                account_type=account_type,
                description=p_row.description,
                amount_cents=p_row.amount_cents,
                raw_category=p_row.raw_category,
                raw_type=p_row.raw_type,
                rules=rules,
                alias_map=alias_map,
                unsorted_group_id=unsorted_id,
                rewards_group_id=rewards_id,
            )

            merchant_id = (
                int(cls["merchant_id"])  # type: ignore[arg-type]
                if cls["merchant_id"] is not None
                else None
            )
            if merchant_id is None:
                merchant_id, _, _ = get_or_create_merchant(conn, str(cls["clean_merchant"]), batch_id=batch_id)

            is_possible_dup = prev_row.dedup_status == "possible_duplicate"
            resolution_status = "pending_duplicate" if is_possible_dup else "active"
            needs_review = 1 if (bool(cls["needs_review"]) or is_possible_dup) else 0
            review_reason = (
                "Possible duplicate (confirm keep or discard)"
                if is_possible_dup
                else (str(cls["review_reason"]) if cls["review_reason"] else None)
            )

            eff_month = p_row.txn_date[:7]
            cur_tx = conn.execute(
                """
                INSERT INTO transactions (
                    account_id, import_batch_id, source, source_format,
                    raw_txn_date, raw_post_date, raw_description, raw_amount_cents,
                    raw_category, raw_type, fitid, fingerprint, fingerprint_version,
                    txn_date, post_date, effective_month, amount_cents, kind,
                    group_id, merchant_id, is_split, split_version, needs_review,
                    review_reason, suggested_group_id, manual_group_lock, manual_kind_lock,
                    resolution_status, note, created_at, updated_at
                )
                VALUES (?, ?, 'import', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 0, 0, ?, '', ?, ?)
                """,
                (
                    refreshed.account_id,
                    batch_id,
                    refreshed.file_format,
                    p_row.txn_date,
                    p_row.post_date,
                    p_row.description,
                    p_row.amount_cents,
                    p_row.raw_category,
                    p_row.raw_type,
                    p_row.fitid,
                    prev_row.fingerprint,
                    FINGERPRINT_VERSION,
                    p_row.txn_date,
                    p_row.post_date,
                    eff_month,
                    p_row.amount_cents,
                    str(cls["kind"]),
                    int(cls["group_id"]),  # type: ignore[arg-type]
                    merchant_id,
                    needs_review,
                    review_reason,
                    int(cls["suggested_group_id"]) if cls["suggested_group_id"] is not None else None,  # type: ignore[arg-type]
                    resolution_status,
                    now,
                    now,
                ),
            )
            assert cur_tx.lastrowid is not None
            new_txn_id = int(cur_tx.lastrowid)

            for tag_id in list(cls["tag_ids"]):  # type: ignore[arg-type]
                conn.execute(
                    "INSERT OR IGNORE INTO line_tags (transaction_id, tag_id) VALUES (?, ?)",
                    (new_txn_id, int(tag_id)),
                )
            for rid in list(cls["matched_rule_ids"]):  # type: ignore[arg-type]
                conn.execute("UPDATE rules SET hit_count = hit_count + 1 WHERE id = ?", (int(rid),))

            if is_possible_dup and prev_row.possible_duplicate_of_txn_id is not None:
                conn.execute(
                    """
                    INSERT INTO links (link_type, source_txn_id, target_txn_id, status, created_at)
                    VALUES ('possible_duplicate', ?, ?, 'pending', ?)
                    """,
                    (new_txn_id, prev_row.possible_duplicate_of_txn_id, now),
                )

        # Post-commit linking inside the same atomic transaction
        transfers_cnt, refunds_cnt, templates_cnt = reconcile_post_commit_links(conn, batch_id)

        inbox_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM transactions WHERE import_batch_id = ? AND needs_review = 1",
            (batch_id,),
        ).fetchone()
        new_inbox_count = int(inbox_row["cnt"]) if inbox_row else 0

        # Only archive the statement once all database operations have succeeded.
        # A write failure rolls back the batch, and re-imports preserve the original.
        if not stored_path.exists():
            try:
                stored_path.write_bytes(cached.raw_bytes)
            except OSError:
                stored_path.unlink(missing_ok=True)
                raise
    batch_out = get_import_batch(conn, batch_id)
    return ImportCommitResponse(
        batch=batch_out,
        new_inbox_count=new_inbox_count,
        matched_transfers_count=transfers_cnt,
        matched_refunds_count=refunds_cnt,
        matched_templates_count=templates_cnt,
    )


def list_import_batches(conn: sqlite3.Connection) -> list[ImportBatchOut]:
    rows = conn.execute(
        """
        SELECT b.*, a.name AS account_name,
               (SELECT s.reconciled_status FROM statements s WHERE s.import_batch_id = b.id LIMIT 1) AS stmt_status
        FROM import_batches b
        JOIN accounts a ON a.id = b.account_id
        ORDER BY b.id DESC
        """
    ).fetchall()
    return [
        ImportBatchOut(
            id=int(r["id"]),
            account_id=int(r["account_id"]),
            account_name=str(r["account_name"]),
            file_name=str(r["file_name"]),
            file_format=str(r["file_format"]),  # type: ignore[arg-type]
            row_count=int(r["row_count"]),
            imported_count=int(r["imported_count"]),
            duplicate_count=int(r["duplicate_count"]),
            skipped_zero_count=int(r["skipped_zero_count"]),
            status=str(r["status"]),  # type: ignore[arg-type]
            statement_reconciled_status=str(r["stmt_status"]) if r["stmt_status"] else None,
            created_at=str(r["created_at"]),
        )
        for r in rows
    ]


def get_import_batch(conn: sqlite3.Connection, batch_id: int) -> ImportBatchOut:
    for item in list_import_batches(conn):
        if item.id == batch_id:
            return item
    raise ValueError(f"Import batch #{batch_id} not found")


def undo_import_batch(conn: sqlite3.Connection, batch_id: int) -> ImportBatchOut:
    with database_write_lock:
        return _undo_import_batch(conn, batch_id)


def _restore_duplicate_sources(conn: sqlite3.Connection, batch_id: int, now: str) -> None:
    """Keep one copy when undo removes the row chosen over another statement's charge."""
    candidates = conn.execute(
        """
        SELECT l.id, l.source_txn_id, l.target_txn_id
        FROM links l
        JOIN transactions kept ON kept.id = l.target_txn_id
        JOIN transactions incoming ON incoming.id = l.source_txn_id
        WHERE kept.import_batch_id = ? AND incoming.import_batch_id != ?
          AND l.link_type = 'possible_duplicate' AND l.status IN ('active', 'pending')
          AND incoming.resolution_status IN ('pending_duplicate', 'superseded')
        ORDER BY l.status = 'active' DESC, l.id
        """,
        (batch_id, batch_id),
    ).fetchall()
    replacements: dict[int, int] = {}
    for link in candidates:
        target = int(link["target_txn_id"])
        source = int(link["source_txn_id"])
        if target in replacements:
            conn.execute("UPDATE links SET target_txn_id = ? WHERE id = ?", (replacements[target], link["id"]))
            continue
        # Older ledgers could contain an overlapping export with a second
        # copy of a discarded row. Respect its existing unique ID or fingerprint.
        result = conn.execute(
            """
            UPDATE OR IGNORE transactions SET resolution_status = 'active', needs_review = 1,
                review_reason = 'Original import undone. Review this transaction.', updated_at = ?
            WHERE id = ?
            """,
            (now, source),
        )
        if result.rowcount:
            replacements[target] = source


def _undo_import_batch(conn: sqlite3.Connection, batch_id: int) -> ImportBatchOut:
    """Atomically undo an import batch without touching any other batches or later work.

    - Takes a pre-undo backup first.
    - Restores any manual template lines superseded by rows in this batch.
    - Reverts surviving paired transfer / refund partners back to unmatched inbox state.
    - Deletes only this batch's transactions (cascading splits, line_tags, links) and statements.
    - Marks import_batches.status = 'undone' (freeing active SHA-256 index for clean re-import).
    - Prunes auto-created merchants with zero remaining references.
    """
    batch = conn.execute("SELECT id, status FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError(f"Import batch #{batch_id} not found")
    if str(batch["status"]) == "undone":
        raise ValueError(f"Import batch #{batch_id} was already undone")

    if create_sqlite_backup("pre_import", label=f"pre-undo-{batch_id}") is None:
        raise RuntimeError("Could not create a recovery copy before undo.")
    now = utc_now_iso()

    with db_transaction(conn):
        batch_txn_rows = conn.execute("SELECT id FROM transactions WHERE import_batch_id = ?", (batch_id,)).fetchall()
        batch_txn_ids = [int(r["id"]) for r in batch_txn_rows]

        if batch_txn_ids:
            placeholders = ",".join("?" for _ in batch_txn_ids)
            _restore_duplicate_sources(conn, batch_id, now)

            # A merged payment has a dismissed manual match. Reopen only the exact
            # bill occurrence that the imported transaction replaced.
            conn.execute(
                """
                UPDATE links AS manual SET status = 'active'
                WHERE manual.link_type = 'template_match' AND manual.status = 'dismissed'
                  AND EXISTS (
                      SELECT 1 FROM links AS merge
                      JOIN transactions AS imported ON imported.id = merge.source_txn_id
                      JOIN transactions AS original ON original.id = merge.target_txn_id
                      WHERE merge.link_type = 'manual_template_merge' AND merge.status = 'active'
                        AND imported.import_batch_id = ?
                        AND original.superseded_by_txn_id = imported.id
                        AND original.id = manual.source_txn_id
                        AND merge.template_item_id = manual.template_item_id
                        AND merge.target_month = manual.target_month
                        AND merge.occurrence_date IS manual.occurrence_date
                  )
                """,
                (batch_id,),
            )

            # 1. Restore any manual transactions superseded by this batch
            conn.execute(
                f"""
                UPDATE transactions
                SET resolution_status = 'active', superseded_by_txn_id = NULL, updated_at = ?
                WHERE superseded_by_txn_id IN ({placeholders})
                """,
                (now, *batch_txn_ids),
            )

            # 2. Revert surviving transfer_pair partners back to unmatched in Inbox
            partner_transfers = conn.execute(
                f"""
                SELECT DISTINCT
                    CASE WHEN source_txn_id IN ({placeholders}) THEN target_txn_id ELSE source_txn_id END AS partner_id
                FROM links
                WHERE link_type = 'transfer_pair'
                  AND status = 'active'
                  AND (source_txn_id IN ({placeholders}) OR target_txn_id IN ({placeholders}))
                """,
                (*batch_txn_ids, *batch_txn_ids, *batch_txn_ids),
            ).fetchall()
            for pr in partner_transfers:
                pid = pr["partner_id"]
                if pid is not None and int(pid) not in batch_txn_ids:
                    conn.execute(
                        """
                        UPDATE transactions
                        SET needs_review = 1, review_reason = 'Unmatched transfer', updated_at = ?
                        WHERE id = ?
                        """,
                        (now, int(pid)),
                    )

            # 3. Revert surviving refund partners if their matched purchase was in this batch
            partner_refunds = conn.execute(
                f"""
                SELECT DISTINCT source_txn_id AS refund_id
                FROM links
                WHERE link_type = 'refund_of'
                  AND status = 'active'
                  AND target_txn_id IN ({placeholders})
                """,
                (*batch_txn_ids,),
            ).fetchall()
            for rr in partner_refunds:
                rid = int(rr["refund_id"])
                if rid not in batch_txn_ids:
                    conn.execute(
                        """
                        UPDATE transactions
                        SET needs_review = 1, review_reason = 'Needs refund match', updated_at = ?
                        WHERE id = ?
                        """,
                        (now, rid),
                    )

            # 3b. Revert lent_settled_cents if a surviving lent txn was paid back by an inflow in this batch
            reimb_sources = conn.execute(
                f"""
                SELECT l.target_txn_id AS lent_id, ABS(t.amount_cents) AS pay_cents
                FROM links l
                JOIN transactions t ON t.id = l.source_txn_id
                WHERE l.link_type = 'reimbursement_of'
                  AND l.status = 'active'
                  AND l.source_txn_id IN ({placeholders})
                  AND l.target_txn_id IS NOT NULL
                  AND l.target_txn_id NOT IN ({placeholders})
                """,
                (*batch_txn_ids, *batch_txn_ids),
            ).fetchall()
            for rb in reimb_sources:
                conn.execute(
                    """
                    UPDATE transactions
                    SET lent_settled_cents = MAX(0, lent_settled_cents - ?), updated_at = ?
                    WHERE id = ?
                    """,
                    (int(rb["pay_cents"]), now, int(rb["lent_id"])),
                )

            # 4. Delete this batch's transactions (cascades splits, line_tags, links)
            conn.execute(
                f"DELETE FROM transactions WHERE id IN ({placeholders})",
                (*batch_txn_ids,),
            )

        # 5. Delete statements tied to this batch and mark batch undone
        conn.execute("DELETE FROM statements WHERE import_batch_id = ?", (batch_id,))
        conn.execute(
            "UPDATE import_batches SET status = 'undone' WHERE id = ?",
            (batch_id,),
        )

        # 6. Prune unreferenced auto-created merchants from this batch
        conn.execute(
            """
            DELETE FROM merchants
            WHERE created_by_batch_id = ?
              AND id NOT IN (SELECT DISTINCT merchant_id FROM transactions WHERE merchant_id IS NOT NULL)
              AND id NOT IN (SELECT DISTINCT match_merchant_id FROM template_items WHERE match_merchant_id IS NOT NULL)
            """,
            (batch_id,),
        )

    return get_import_batch(conn, batch_id)


def parse_error_summary(errors: list[ParseError]) -> str:
    return "; ".join(f"{e.file_name} row/page {e.row_number or e.page_number}: {e.reason}" for e in errors)
