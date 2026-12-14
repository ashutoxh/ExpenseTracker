from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date

from app.db.connection import db_transaction, utc_now_iso
from app.domain.merchant import clean_merchant_name
from app.domain.rules import RuleActions, RuleConditions
from app.schemas.models import (
    BulkUpdateIn,
    LineLinkSummary,
    ManualTransactionCreateIn,
    PaybackResultOut,
    RecordPaybackIn,
    ResolveDuplicateIn,
    ResolveTemplateMergeIn,
    SimilarPreviewOut,
    SplitItemIn,
    SplitOut,
    TagOut,
    TransactionLineOut,
    TransactionUpdateIn,
)
from app.services.classification import get_or_create_merchant, get_unsorted_group_id, load_alias_map
from app.services.rules import apply_matching_rule, matching_lines


def _get_or_create_tag_ids(conn: sqlite3.Connection, tag_names: list[str]) -> list[int]:
    now = utc_now_iso()
    ids: list[int] = []
    for raw in tag_names:
        cleaned = raw.strip().lstrip("#").lower()
        if not cleaned:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO tags (name, created_at) VALUES (?, ?)",
            (cleaned, now),
        )
        row = conn.execute("SELECT id FROM tags WHERE name = ?", (cleaned,)).fetchone()
        if row is not None and int(row["id"]) not in ids:
            ids.append(int(row["id"]))
    return ids


def _fetch_tags_map(
    conn: sqlite3.Connection,
    txn_ids: list[int],
    split_ids: list[int],
) -> tuple[dict[int, list[TagOut]], dict[int, list[TagOut]]]:
    txn_tags: dict[int, list[TagOut]] = {}
    split_tags: dict[int, list[TagOut]] = {}
    if txn_ids:
        ph = ",".join("?" for _ in txn_ids)
        rows = conn.execute(
            f"""
            SELECT lt.transaction_id, tg.id, tg.name
            FROM line_tags lt
            JOIN tags tg ON tg.id = lt.tag_id
            WHERE lt.transaction_id IN ({ph})
            ORDER BY tg.name ASC
            """,
            (*txn_ids,),
        ).fetchall()
        for r in rows:
            txn_tags.setdefault(int(r["transaction_id"]), []).append(TagOut(id=int(r["id"]), name=str(r["name"])))
    if split_ids:
        ph = ",".join("?" for _ in split_ids)
        rows = conn.execute(
            f"""
            SELECT lt.split_id, tg.id, tg.name
            FROM line_tags lt
            JOIN tags tg ON tg.id = lt.tag_id
            WHERE lt.split_id IN ({ph})
            ORDER BY tg.name ASC
            """,
            (*split_ids,),
        ).fetchall()
        for r in rows:
            split_tags.setdefault(int(r["split_id"]), []).append(TagOut(id=int(r["id"]), name=str(r["name"])))
    return txn_tags, split_tags


def _fetch_splits_map(conn: sqlite3.Connection, txn_ids: list[int]) -> dict[int, list[SplitOut]]:
    if not txn_ids:
        return {}
    ph = ",".join("?" for _ in txn_ids)
    rows = conn.execute(
        f"""
        SELECT s.*, g.name AS group_name, g.section_id, sec.name AS section_name
        FROM splits s
        JOIN groups g ON g.id = s.group_id
        JOIN sections sec ON sec.id = g.section_id
        WHERE s.transaction_id IN ({ph})
        ORDER BY s.sort_order ASC, s.id ASC
        """,
        (*txn_ids,),
    ).fetchall()
    split_ids = [int(r["id"]) for r in rows]
    _, split_tags = _fetch_tags_map(conn, [], split_ids)
    out: dict[int, list[SplitOut]] = {}
    for r in rows:
        sid = int(r["id"])
        out.setdefault(int(r["transaction_id"]), []).append(
            SplitOut(
                id=sid,
                amount_cents=int(r["amount_cents"]),
                group_id=int(r["group_id"]),
                group_name=str(r["group_name"]),
                section_id=int(r["section_id"]),
                section_name=str(r["section_name"]),
                kind=str(r["kind"]),  # type: ignore[arg-type]
                effective_month=str(r["effective_month"]),
                note=str(r["note"]),
                tags=split_tags.get(sid, []),
            )
        )
    return out


def _fetch_links_map(conn: sqlite3.Connection, txn_ids: list[int]) -> dict[int, list[LineLinkSummary]]:
    if not txn_ids:
        return {}
    ph = ",".join("?" for _ in txn_ids)
    rows = conn.execute(
        f"""
        SELECT l.*, ti.name AS template_name, t2.raw_description AS target_desc,
               t2.txn_date AS target_date, t2.amount_cents AS target_cents,
               a.name AS target_account, t2.source_format AS target_format
        FROM links l
        LEFT JOIN template_items ti ON ti.id = l.template_item_id
        LEFT JOIN transactions t2 ON t2.id = l.target_txn_id
        LEFT JOIN accounts a ON a.id = t2.account_id
        WHERE l.source_txn_id IN ({ph}) OR l.target_txn_id IN ({ph})
        """,
        (*txn_ids, *txn_ids),
    ).fetchall()
    out: dict[int, list[LineLinkSummary]] = {}
    for r in rows:
        ltype = str(r["link_type"])
        status = str(r["status"])
        src = int(r["source_txn_id"])
        tgt = int(r["target_txn_id"]) if r["target_txn_id"] is not None else None
        tid = int(r["template_item_id"]) if r["template_item_id"] is not None else None
        label = (
            f"Bill: {r['template_name']}"
            if r["template_name"]
            else ("Payback link" if ltype == "reimbursement_of" else f"{ltype} ({status})")
        )
        if src in txn_ids:
            out.setdefault(src, []).append(
                LineLinkSummary(
                    link_id=int(r["id"]),
                    link_type=ltype,
                    target_txn_id=tgt,
                    target_date=r["target_date"],
                    target_description=r["target_desc"],
                    target_amount_cents=r["target_cents"],
                    target_account=r["target_account"],
                    target_format=r["target_format"],
                    template_item_id=tid,
                    status=status,
                    label=label,
                )
            )
        if tgt is not None and tgt in txn_ids and tgt != src:
            out.setdefault(tgt, []).append(
                LineLinkSummary(
                    link_id=int(r["id"]),
                    link_type=ltype,
                    target_txn_id=src,
                    template_item_id=tid,
                    status=status,
                    label=label,
                )
            )
    return out


def list_transaction_lines(
    conn: sqlite3.Connection,
    *,
    view_mode: str = "lines",  # 'lines' | 'inbox'
    month: str | None = None,
    account_id: int | None = None,
    section_id: int | None = None,
    group_id: int | None = None,
    merchant_id: int | None = None,
    tag_id: int | None = None,
    kind: str | None = None,
    import_batch_id: int | None = None,
    search: str | None = None,
    min_abs_cents: int | None = None,
    max_abs_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    lent_status: str | None = None,
    date_basis: str = "transaction",
    transaction_id: int | None = None,
) -> list[TransactionLineOut]:
    """Query either active lines via v_lines OR inbox review rows (including pending_duplicate)."""
    clauses: list[str] = []
    params: list[object] = []

    if view_mode == "inbox":
        base_sql = """
            SELECT
                't:' || t.id AS line_id,
                t.id AS transaction_id,
                NULL AS split_id,
                t.account_id,
                a.name AS account_name,
                t.import_batch_id,
                t.source,
                t.source_format,
                t.raw_description,
                t.txn_date,
                t.post_date,
                t.effective_month,
                t.amount_cents,
                t.amount_cents AS parent_amount_cents,
                t.kind,
                t.group_id,
                g.name AS group_name,
                g.section_id,
                sec.name AS section_name,
                t.merchant_id,
                m.canonical_name AS merchant_name,
                t.is_split,
                t.needs_review,
                t.review_reason,
                t.suggested_group_id,
                sg.name AS suggested_group_name,
                t.resolution_status,
                t.note,
                t.lent_to,
                t.lent_amount_cents,
                t.lent_settled_cents
            FROM transactions t
            JOIN accounts a ON a.id = t.account_id
            JOIN groups g ON g.id = t.group_id
            JOIN sections sec ON sec.id = g.section_id
            LEFT JOIN merchants m ON m.id = t.merchant_id
            LEFT JOIN groups sg ON sg.id = t.suggested_group_id
            WHERE (t.needs_review = 1 OR t.resolution_status = 'pending_duplicate')
              AND t.resolution_status != 'superseded'
        """
        prefix = "t"
    else:
        base_sql = """
            SELECT
                v.line_id,
                v.transaction_id,
                v.split_id,
                v.account_id,
                a.name AS account_name,
                v.import_batch_id,
                v.source,
                v.source_format,
                v.raw_description,
                v.txn_date,
                v.post_date,
                v.effective_month,
                v.amount_cents,
                t.amount_cents AS parent_amount_cents,
                v.kind,
                v.group_id,
                g.name AS group_name,
                v.section_id,
                sec.name AS section_name,
                v.merchant_id,
                m.canonical_name AS merchant_name,
                t.is_split,
                v.needs_review,
                t.review_reason,
                t.suggested_group_id,
                sg.name AS suggested_group_name,
                t.resolution_status,
                v.note,
                v.lent_to,
                v.lent_amount_cents,
                v.lent_settled_cents
            FROM v_lines v
            JOIN transactions t ON t.id = v.transaction_id
            JOIN accounts a ON a.id = v.account_id
            JOIN groups g ON g.id = v.group_id
            JOIN sections sec ON sec.id = v.section_id
            LEFT JOIN merchants m ON m.id = v.merchant_id
            LEFT JOIN groups sg ON sg.id = t.suggested_group_id
            WHERE 1 = 1
        """
        prefix = "v"

    if transaction_id is not None:
        clauses.append("t.id = ?")
        params.append(transaction_id)
    if month:
        clauses.append(f"{prefix}.effective_month = ?")
        params.append(month)
    if account_id is not None:
        clauses.append(f"{prefix}.account_id = ?")
        params.append(account_id)
    if section_id is not None:
        if prefix == "t":
            clauses.append("g.section_id = ?")
        else:
            clauses.append("v.section_id = ?")
        params.append(section_id)
    if group_id is not None:
        clauses.append(f"{prefix}.group_id = ?")
        params.append(group_id)
    if merchant_id is not None:
        clauses.append(f"{prefix}.merchant_id = ?")
        params.append(merchant_id)
    if kind == "spending":
        clauses.append(f"{prefix}.kind IN ('expense','refund','reimbursement')")
    elif kind:
        clauses.append(f"{prefix}.kind = ?")
        params.append(kind)
    if import_batch_id is not None:
        clauses.append(f"{prefix}.import_batch_id = ?")
        params.append(import_batch_id)
    if min_abs_cents is not None:
        clauses.append(f"ABS({prefix}.amount_cents) >= ?")
        params.append(min_abs_cents)
    if max_abs_cents is not None:
        clauses.append(f"ABS({prefix}.amount_cents) <= ?")
        params.append(max_abs_cents)
    date_column = "post_date" if date_basis == "posted" else "txn_date"
    if date_from:
        clauses.append(f"{prefix}.{date_column} >= ?")
        params.append(date_from)
    if date_to:
        clauses.append(f"{prefix}.{date_column} <= ?")
        params.append(date_to)
    if lent_status == "open":
        clauses.append(
            f"{prefix}.lent_amount_cents IS NOT NULL AND {prefix}.lent_settled_cents < {prefix}.lent_amount_cents"
        )
    elif lent_status == "settled":
        clauses.append(
            f"{prefix}.lent_amount_cents IS NOT NULL AND {prefix}.lent_settled_cents >= {prefix}.lent_amount_cents"
        )
    elif lent_status == "any":
        clauses.append(f"{prefix}.lent_amount_cents IS NOT NULL")
    if search:
        like = f"%{search.strip()}%"
        clauses.append(
            f"({prefix}.raw_description LIKE ? OR COALESCE(m.canonical_name, '') LIKE ? OR {prefix}.note LIKE ? OR COALESCE({prefix}.lent_to, '') LIKE ?)"
        )
        params.extend([like, like, like, like])
    if tag_id is not None:
        if prefix == "v":
            clauses.append(
                """
                (
                    (v.split_id IS NULL AND EXISTS (SELECT 1 FROM line_tags lt WHERE lt.transaction_id = v.transaction_id AND lt.tag_id = ?))
                    OR (v.split_id IS NOT NULL AND EXISTS (SELECT 1 FROM line_tags lt WHERE lt.split_id = v.split_id AND lt.tag_id = ?))
                )
                """
            )
            params.extend([tag_id, tag_id])
        else:
            clauses.append("EXISTS (SELECT 1 FROM line_tags lt WHERE lt.transaction_id = t.id AND lt.tag_id = ?)")
            params.append(tag_id)

    where_extra = (" AND " + " AND ".join(clauses)) if clauses else ""
    sql = f"{base_sql} {where_extra} ORDER BY {prefix}.txn_date DESC, {prefix}.post_date DESC, transaction_id DESC"
    rows = conn.execute(sql, tuple(params)).fetchall()

    txn_ids = sorted({int(r["transaction_id"]) for r in rows})
    split_ids = [int(r["split_id"]) for r in rows if r["split_id"] is not None]
    txn_tags, split_tags = _fetch_tags_map(conn, txn_ids, split_ids)
    splits_map = _fetch_splits_map(conn, [int(r["transaction_id"]) for r in rows if bool(r["is_split"])])
    links_map = _fetch_links_map(conn, txn_ids)

    out: list[TransactionLineOut] = []
    for r in rows:
        tid = int(r["transaction_id"])
        sid = int(r["split_id"]) if r["split_id"] is not None else None
        tags = split_tags.get(sid, []) if sid is not None else txn_tags.get(tid, [])
        lent_amt = int(r["lent_amount_cents"]) if r["lent_amount_cents"] is not None else None
        lent_settled = int(r["lent_settled_cents"])
        lent_rem = max(0, lent_amt - lent_settled) if lent_amt is not None else 0
        out.append(
            TransactionLineOut(
                line_id=str(r["line_id"]),
                parent_amount_cents=int(r["parent_amount_cents"]),
                transaction_id=tid,
                split_id=sid,
                account_id=int(r["account_id"]),
                account_name=str(r["account_name"]),
                import_batch_id=int(r["import_batch_id"]) if r["import_batch_id"] is not None else None,
                source=str(r["source"]),  # type: ignore[arg-type]
                source_format=str(r["source_format"]),
                raw_description=str(r["raw_description"]),
                txn_date=str(r["txn_date"]),
                post_date=str(r["post_date"]),
                effective_month=str(r["effective_month"]),
                amount_cents=int(r["amount_cents"]),
                kind=str(r["kind"]),  # type: ignore[arg-type]
                group_id=int(r["group_id"]),
                group_name=str(r["group_name"]),
                section_id=int(r["section_id"]),
                section_name=str(r["section_name"]),
                merchant_id=int(r["merchant_id"]) if r["merchant_id"] is not None else None,
                merchant_name=str(r["merchant_name"]) if r["merchant_name"] else None,
                is_split=bool(r["is_split"]),
                needs_review=bool(r["needs_review"]),
                review_reason=str(r["review_reason"]) if r["review_reason"] else None,
                suggested_group_id=int(r["suggested_group_id"]) if r["suggested_group_id"] is not None else None,
                suggested_group_name=str(r["suggested_group_name"]) if r["suggested_group_name"] else None,
                resolution_status=str(r["resolution_status"]),  # type: ignore[arg-type]
                note=str(r["note"]),
                lent_to=str(r["lent_to"]) if r["lent_to"] else None,
                lent_amount_cents=lent_amt,
                lent_settled_cents=lent_settled,
                lent_remaining_cents=lent_rem,
                tags=tags,
                splits=splits_map.get(tid, []),
                links=links_map.get(tid, []),
            )
        )
    return out


def _require_active_account(conn: sqlite3.Connection, account_id: int) -> None:
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ? AND is_active = 1", (account_id,)).fetchone():
        raise ValueError("Choose an active account")


def _pending_bill(conn: sqlite3.Connection, txn_id: int) -> bool:
    return bool(
        conn.execute(
            """SELECT 1 FROM links WHERE source_txn_id = ?
        AND link_type = 'manual_template_merge' AND status = 'pending'""",
            (txn_id,),
        ).fetchone()
    )


def create_manual_transaction(
    conn: sqlite3.Connection,
    payload: ManualTransactionCreateIn,
) -> TransactionLineOut:
    desc = payload.description.strip()
    if not desc:
        raise ValueError("Description is required")

    acct_id = payload.account_id
    if acct_id is None:
        acct = conn.execute(
            "SELECT id FROM accounts WHERE institution = 'manual' AND is_active = 1 ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if acct is None:
            acct = conn.execute("SELECT id FROM accounts WHERE is_active = 1 ORDER BY id ASC LIMIT 1").fetchone()
        if acct is None:
            raise ValueError("No active account available")
        acct_id = int(acct["id"])

    _require_active_account(conn, acct_id)
    group_id = payload.group_id if payload.group_id is not None else get_unsorted_group_id(conn)
    eff_month = payload.effective_month or payload.txn_date[:7]
    signed_cents = -payload.amount_cents if payload.kind == "expense" else payload.amount_cents

    lent_to: str | None = payload.lent_to.strip() if payload.lent_to and payload.lent_to.strip() else None
    lent_amount_cents: int | None = None
    if lent_to is not None:
        if payload.kind != "expense":
            raise ValueError("Only expense transactions can be marked as lent / expecting back")
        lent_amount_cents = payload.lent_amount_cents if payload.lent_amount_cents is not None else payload.amount_cents
        if lent_amount_cents <= 0 or lent_amount_cents > payload.amount_cents:
            raise ValueError("Lent amount must be positive and cannot exceed transaction amount")

    alias_map = load_alias_map(conn)
    now = utc_now_iso()

    with db_transaction(conn):
        merchant_id: int | None = None
        if payload.merchant_name and payload.merchant_name.strip():
            clean_m = clean_merchant_name(payload.merchant_name.strip(), alias_map)
            merchant_id, _, _ = get_or_create_merchant(conn, clean_m)

        cur = conn.execute(
            """
            INSERT INTO transactions (
                account_id, import_batch_id, source, source_format,
                raw_txn_date, raw_post_date, raw_description, raw_amount_cents,
                txn_date, post_date, effective_month, amount_cents, kind,
                group_id, merchant_id, is_split, split_version, needs_review,
                manual_group_lock, manual_kind_lock, resolution_status, note,
                lent_to, lent_amount_cents, lent_settled_cents, created_at, updated_at
            )
            VALUES (?, NULL, 'manual', 'manual', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 1, 1, 'active', ?, ?, ?, 0, ?, ?)
            """,
            (
                acct_id,
                payload.txn_date,
                payload.txn_date,
                desc,
                signed_cents,
                payload.txn_date,
                payload.txn_date,
                eff_month,
                signed_cents,
                payload.kind,
                group_id,
                merchant_id,
                payload.note.strip(),
                lent_to,
                lent_amount_cents,
                now,
                now,
            ),
        )
        assert cur.lastrowid is not None
        txn_id = int(cur.lastrowid)
        for tid in _get_or_create_tag_ids(conn, payload.tags):
            conn.execute(
                "INSERT OR IGNORE INTO line_tags (transaction_id, tag_id) VALUES (?, ?)",
                (txn_id, tid),
            )

    return get_transaction_line_by_txn_id(conn, txn_id)


def record_lent_payback(
    conn: sqlite3.Connection,
    *,
    txn_id: int,
    payload: RecordPaybackIn,
) -> PaybackResultOut:
    lent = conn.execute(
        "SELECT * FROM transactions WHERE id = ? AND resolution_status = 'active'",
        (txn_id,),
    ).fetchone()
    if lent is None:
        raise ValueError(f"Transaction #{txn_id} not found")
    if _pending_bill(conn, txn_id):
        raise ValueError("Resolve the bill match before recording a payback")
    if (
        lent["kind"] != "expense"
        or lent["amount_cents"] >= 0
        or not lent["lent_to"]
        or lent["lent_amount_cents"] is None
    ):
        raise ValueError("Transaction is not marked as lent / expecting money back")

    lent_total = int(lent["lent_amount_cents"])
    settled_so_far = int(lent["lent_settled_cents"])
    remaining = lent_total - settled_so_far
    if remaining <= 0:
        raise ValueError("This lent transaction is already fully settled")

    lent_person = str(lent["lent_to"])
    now = utc_now_iso()

    with db_transaction(conn):
        current = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
        if current != lent:
            raise ValueError("The balance changed. Refresh and try again.")
        if payload.existing_txn_id is not None:
            if payload.existing_txn_id == txn_id:
                raise ValueError("Cannot link a transaction to itself")
            inflow = conn.execute(
                "SELECT * FROM transactions WHERE id = ? AND resolution_status = 'active'",
                (payload.existing_txn_id,),
            ).fetchone()
            if inflow is None:
                raise ValueError(f"Selected transaction #{payload.existing_txn_id} not found")
            if int(inflow["amount_cents"]) <= 0:
                raise ValueError("Payback transaction must be a positive inflow")
            if inflow["is_split"] or inflow["kind"] not in ("unclassified", "reimbursement", "income"):
                raise ValueError("Select an unsplit income, unclassified inflow or reimbursement")
            if conn.execute(
                """SELECT 1 FROM links WHERE (source_txn_id = ? OR target_txn_id = ?)
                   AND status IN ('active', 'pending') AND link_type != 'possible_duplicate'""",
                (payload.existing_txn_id, payload.existing_txn_id),
            ).fetchone():
                raise ValueError("The selected inflow already has a payment link")
            credit_cents = int(inflow["amount_cents"])
            if credit_cents > remaining:
                raise ValueError("Selected inflow exceeds the outstanding balance")
            existing_note = str(inflow["note"]).strip()
            new_note = payload.note.strip() or existing_note or f"Payback from {lent_person}"
            conn.execute(
                """
                UPDATE transactions
                SET kind = 'reimbursement',
                    group_id = ?,
                    needs_review = 0,
                    review_reason = NULL,
                    manual_group_lock = 1,
                    manual_kind_lock = 1,
                    note = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (int(lent["group_id"]), new_note, now, payload.existing_txn_id),
            )
            payback_txn_id = payload.existing_txn_id
        else:
            credit_cents = payload.amount_cents if payload.amount_cents is not None else remaining
            if credit_cents <= 0 or credit_cents > remaining:
                raise ValueError(f"Payback amount must be between $0.01 and ${remaining / 100:.2f}")
            paid_dt = payload.paid_date or date.today().isoformat()
            eff_month = paid_dt[:7]
            acct_id = payload.account_id
            if acct_id is None:
                acct = conn.execute(
                    "SELECT id FROM accounts WHERE institution = 'manual' AND is_active = 1 ORDER BY id ASC LIMIT 1"
                ).fetchone()
                acct_id = int(acct["id"]) if acct is not None else int(lent["account_id"])

            _require_active_account(conn, acct_id)
            desc = f"Payback from {lent_person}: {lent['raw_description']}"
            cur = conn.execute(
                """
                INSERT INTO transactions (
                    account_id, import_batch_id, source, source_format,
                    raw_txn_date, raw_post_date, raw_description, raw_amount_cents,
                    txn_date, post_date, effective_month, amount_cents, kind,
                    group_id, merchant_id, is_split, split_version, needs_review,
                    manual_group_lock, manual_kind_lock, resolution_status, note, created_at, updated_at
                )
                VALUES (?, NULL, 'manual', 'manual', ?, ?, ?, ?, ?, ?, ?, ?, 'reimbursement', ?, NULL, 0, 0, 0, 1, 1, 'active', ?, ?, ?)
                """,
                (
                    acct_id,
                    paid_dt,
                    paid_dt,
                    desc,
                    credit_cents,
                    paid_dt,
                    paid_dt,
                    eff_month,
                    credit_cents,
                    int(lent["group_id"]),
                    payload.note.strip(),
                    now,
                    now,
                ),
            )
            assert cur.lastrowid is not None
            payback_txn_id = int(cur.lastrowid)

        conn.execute(
            """
            INSERT INTO links (link_type, source_txn_id, target_txn_id, status, created_at)
            VALUES ('reimbursement_of', ?, ?, 'active', ?)
            """,
            (payback_txn_id, txn_id, now),
        )
        conn.execute(
            """
            UPDATE transactions
            SET lent_settled_cents = lent_settled_cents + ?, updated_at = ?
            WHERE id = ?
            """,
            (credit_cents, now, txn_id),
        )

    return PaybackResultOut(
        lent_transaction=get_transaction_line_by_txn_id(conn, txn_id),
        payback_transaction=get_transaction_line_by_txn_id(conn, payback_txn_id),
    )


def delete_manual_transaction(conn: sqlite3.Connection, txn_id: int) -> None:
    row = conn.execute("SELECT id, source, amount_cents FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if row is None:
        raise ValueError(f"Transaction #{txn_id} not found")
    if str(row["source"]) != "manual":
        raise ValueError("Only manual transactions can be deleted; undo an import batch to remove imported rows")

    now = utc_now_iso()
    with db_transaction(conn):
        if conn.execute(
            """SELECT 1 FROM links WHERE target_txn_id = ? AND
            ((link_type = 'reimbursement_of' AND status = 'active')
             OR (link_type = 'manual_template_merge' AND status = 'pending'))""",
            (txn_id,),
        ).fetchone():
            raise ValueError("Resolve linked payments before deleting this transaction")
        reimb_links = conn.execute(
            """
            SELECT target_txn_id FROM links
            WHERE link_type = 'reimbursement_of' AND source_txn_id = ? AND status = 'active' AND target_txn_id IS NOT NULL
            """,
            (txn_id,),
        ).fetchall()
        for lk in reimb_links:
            conn.execute(
                """
                UPDATE transactions
                SET lent_settled_cents = MAX(0, lent_settled_cents - ?), updated_at = ?
                WHERE id = ?
                """,
                (abs(int(row["amount_cents"])), now, int(lk["target_txn_id"])),
            )
        conn.execute("DELETE FROM transactions WHERE id = ?", (txn_id,))


def get_transaction_line_by_txn_id(conn: sqlite3.Connection, txn_id: int) -> TransactionLineOut:
    for mode in ("lines", "inbox"):
        rows = list_transaction_lines(conn, view_mode=mode, transaction_id=txn_id)
        if rows:
            return rows[0]
    raise ValueError(f"Transaction #{txn_id} is not active")


def replace_splits(
    conn: sqlite3.Connection,
    *,
    txn_id: int,
    splits: list[SplitItemIn],
    mark_reviewed: bool = True,
) -> list[TransactionLineOut]:
    """Single authorized service function for creating or replacing splits on a transaction.

    Validates split count >= 2, non-zero integer cents, and exact sum == parent amount_cents.
    Triggers trg_splits_sum_check in SQLite upon bumping split_version.
    """
    parent = conn.execute(
        "SELECT id, amount_cents, effective_month, split_version, resolution_status FROM transactions WHERE id = ?",
        (txn_id,),
    ).fetchone()
    if parent is None:
        raise ValueError(f"Transaction #{txn_id} not found")
    if parent["resolution_status"] != "active" or _pending_bill(conn, txn_id):
        raise ValueError("Resolve the pending match before splitting")
    if any(sp.kind == "unclassified" for sp in splits) and mark_reviewed:
        raise ValueError("Classify each split before marking it reviewed")
    if len(splits) < 2:
        raise ValueError("Splitting a transaction requires at least 2 split lines")
    if any(sp.amount_cents == 0 for sp in splits):
        raise ValueError("Split lines cannot have $0.00 amount")

    parent_amt = int(parent["amount_cents"])
    split_sum = sum(sp.amount_cents for sp in splits)
    if split_sum != parent_amt:
        raise ValueError(f"Split total ({split_sum} cents) must equal transaction amount ({parent_amt} cents)")

    now = utc_now_iso()
    default_month = str(parent["effective_month"])
    next_version = int(parent["split_version"]) + 1

    with db_transaction(conn):
        previous = {sp.id: sp for sp in _fetch_splits_map(conn, [txn_id]).get(txn_id, [])}
        prior_ids = [sp.id for sp in splits if sp.id is not None]
        if len(set(prior_ids)) != len(prior_ids) or not set(prior_ids).issubset(previous):
            raise ValueError("The original split changed. Reopen it and try again.")
        parent_tags = _fetch_tags_map(conn, [txn_id], [])[0].get(txn_id, [])
        conn.execute("DELETE FROM splits WHERE transaction_id = ?", (txn_id,))
        for idx, sp in enumerate(splits):
            original = previous.get(sp.id) if sp.id is not None else None
            eff_month = sp.effective_month or (original.effective_month if original else default_month)
            inserted = conn.execute(
                """
                INSERT INTO splits (transaction_id, amount_cents, group_id, kind, effective_month, note, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (txn_id, sp.amount_cents, sp.group_id, sp.kind, eff_month, sp.note, idx),
            )
            if sp.tags is not None:
                tag_ids = _get_or_create_tag_ids(conn, sp.tags)
            else:
                tag_ids = [tag.id for tag in (original.tags if original else parent_tags)]
            for tag_id in tag_ids:
                conn.execute("INSERT INTO line_tags (split_id, tag_id) VALUES (?, ?)", (inserted.lastrowid, tag_id))
        conn.execute(
            """
            UPDATE transactions
            SET is_split = 1,
                split_version = ?,
                needs_review = ?,
                review_reason = CASE WHEN ? = 0 THEN NULL ELSE review_reason END,
                manual_group_lock = 1,
                manual_kind_lock = 1,
                updated_at = ?
            WHERE id = ?
            """,
            (
                next_version,
                0 if mark_reviewed else 1,
                0 if mark_reviewed else 1,
                now,
                txn_id,
            ),
        )

    return list_transaction_lines(conn, transaction_id=txn_id)


def _similar_conditions(txn: sqlite3.Row) -> RuleConditions:
    return RuleConditions(
        merchant_id=txn["merchant_id"],
        description_contains=None if txn["merchant_id"] is not None else str(txn["raw_description"])[:24],
    )


def preview_similar_for_transaction(conn: sqlite3.Connection, txn_id: int) -> SimilarPreviewOut:
    txn = conn.execute(
        """
        SELECT t.id, t.merchant_id, t.raw_description, m.canonical_name
        FROM transactions t
        LEFT JOIN merchants m ON m.id = t.merchant_id
        WHERE t.id = ?
        """,
        (txn_id,),
    ).fetchone()
    if txn is None:
        raise ValueError(f"Transaction #{txn_id} not found")

    merchant_id = int(txn["merchant_id"]) if txn["merchant_id"] is not None else None
    merchant_name = str(txn["canonical_name"]) if txn["canonical_name"] else None
    conditions = _similar_conditions(txn)
    pattern = conditions.description_contains or merchant_name or ""
    cnt = sum(1 for row, line in matching_lines(conn, conditions) if row["id"] != txn_id and not line.manual_group_lock)

    return SimilarPreviewOut(
        matching_count=cnt,
        merchant_id=merchant_id,
        merchant_name=merchant_name,
        description_pattern=pattern,
    )


def update_transaction(
    conn: sqlite3.Connection,
    *,
    txn_id: int,
    payload: TransactionUpdateIn,
) -> TransactionLineOut:
    txn = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if txn is None:
        raise ValueError(f"Transaction #{txn_id} not found")

    now = utc_now_iso()
    new_group_id = payload.group_id if payload.group_id is not None else int(txn["group_id"])
    new_kind = payload.kind if payload.kind is not None else str(txn["kind"])
    new_month = payload.effective_month if payload.effective_month is not None else str(txn["effective_month"])
    new_note = payload.note if payload.note is not None else str(txn["note"])

    manual_group_lock = 1 if (payload.group_id is not None or bool(txn["manual_group_lock"])) else 0
    manual_kind_lock = 1 if (payload.kind is not None or bool(txn["manual_kind_lock"])) else 0

    needs_review = int(payload.needs_review if payload.needs_review is not None else txn["needs_review"])

    if txn["resolution_status"] == "superseded":
        raise ValueError("This transaction was replaced")
    if txn["is_split"] and (
        payload.kind is not None
        or payload.group_id is not None
        or payload.effective_month is not None
        or payload.tags is not None
    ):
        raise ValueError("Edit split lines in the split editor")
    if txn["resolution_status"] == "pending_duplicate" or _pending_bill(conn, txn_id):
        if payload.needs_review is False or payload.apply_to_similar:
            raise ValueError("Resolve the pending match first")
        needs_review = 1
    if new_kind == "unclassified":
        if payload.needs_review is False:
            raise ValueError("Choose a classification before marking reviewed")
        needs_review = 1

    review_reason = None if needs_review == 0 else txn["review_reason"]

    cur_lent_to = str(txn["lent_to"]) if txn["lent_to"] else None
    cur_lent_amt = int(txn["lent_amount_cents"]) if txn["lent_amount_cents"] is not None else None
    cur_lent_settled = int(txn["lent_settled_cents"])

    if payload.clear_lent:
        new_lent_to: str | None = None
        new_lent_amt: int | None = None
        new_lent_settled = 0
    elif payload.lent_to is not None or payload.lent_amount_cents is not None:
        candidate_person = (payload.lent_to.strip() or None) if payload.lent_to is not None else cur_lent_to
        if candidate_person is None:
            new_lent_to = None
            new_lent_amt = None
            new_lent_settled = 0
        else:
            if new_kind != "expense" or txn["amount_cents"] >= 0:
                raise ValueError("Only expense transactions can be marked as lent / expecting back")
            candidate_amt = (
                payload.lent_amount_cents
                if payload.lent_amount_cents is not None
                else (cur_lent_amt if cur_lent_amt is not None else abs(int(txn["amount_cents"])))
            )
            if candidate_amt <= 0 or candidate_amt > abs(int(txn["amount_cents"])):
                raise ValueError("Lent amount must be positive and cannot exceed transaction amount")
            new_lent_to = candidate_person
            new_lent_amt = candidate_amt
            new_lent_settled = min(cur_lent_settled, candidate_amt)
    else:
        new_lent_to = cur_lent_to
        new_lent_amt = cur_lent_amt
        new_lent_settled = cur_lent_settled

    if new_lent_to and new_kind != "expense":
        raise ValueError("Only expenses can have outstanding paybacks")
    if cur_lent_settled and (not new_lent_amt or new_lent_amt < cur_lent_settled or new_lent_to != cur_lent_to):
        raise ValueError("Linked repayments must be preserved")
    if (
        new_kind != txn["kind"]
        and conn.execute(
            "SELECT 1 FROM links WHERE link_type = 'reimbursement_of' AND status = 'active' AND source_txn_id = ?",
            (txn_id,),
        ).fetchone()
    ):
        raise ValueError("A linked repayment must stay a reimbursement")

    with db_transaction(conn):
        current = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
        if current != txn:
            raise ValueError("This transaction changed. Refresh and try again.")
        conn.execute(
            """
            UPDATE transactions
            SET group_id = ?,
                kind = ?,
                effective_month = ?,
                note = ?,
                needs_review = ?,
                review_reason = ?,
                manual_group_lock = ?,
                manual_kind_lock = ?,
                lent_to = ?,
                lent_amount_cents = ?,
                lent_settled_cents = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_group_id,
                new_kind,
                new_month,
                new_note,
                needs_review,
                review_reason,
                manual_group_lock,
                manual_kind_lock,
                new_lent_to,
                new_lent_amt,
                new_lent_settled,
                now,
                txn_id,
            ),
        )

        tag_ids: list[int] = []
        if payload.tags is not None:
            tag_ids = _get_or_create_tag_ids(conn, payload.tags)
            conn.execute("DELETE FROM line_tags WHERE transaction_id = ?", (txn_id,))
            for tid in tag_ids:
                conn.execute(
                    "INSERT OR IGNORE INTO line_tags (transaction_id, tag_id) VALUES (?, ?)",
                    (txn_id, tid),
                )

        if payload.apply_to_similar and (
            payload.group_id is not None or payload.kind is not None or payload.tags is not None
        ):
            merchant_id = int(txn["merchant_id"]) if txn["merchant_id"] is not None else None
            m_row = (
                conn.execute("SELECT canonical_name FROM merchants WHERE id = ?", (merchant_id,)).fetchone()
                if merchant_id is not None
                else None
            )
            m_name = str(m_row["canonical_name"]) if m_row else clean_merchant_name(str(txn["raw_description"]))
            cond = _similar_conditions(txn)
            act = RuleActions(
                group_id=payload.group_id,
                kind=payload.kind,
                tag_ids=tag_ids,
            )
            existing = conn.execute(
                """SELECT id FROM rules WHERE is_enabled = 1
                AND conditions_json = ? AND actions_json = ? LIMIT 1""",
                (cond.model_dump_json(), act.model_dump_json()),
            ).fetchone()
            if existing is None:
                created = conn.execute(
                    """
                    INSERT INTO rules (name, priority, is_enabled, conditions_json, actions_json, hit_count, created_at)
                    VALUES (?, 50, 1, ?, ?, 1, ?)
                    """,
                    (f"Auto: {m_name}", cond.model_dump_json(), act.model_dump_json(), now),
                )
                assert created.lastrowid is not None
                rule_id = created.lastrowid
            else:
                rule_id = int(existing["id"])
            apply_matching_rule(conn, rule_id, cond, act, similar_to=txn_id)

    return get_transaction_line_by_txn_id(conn, txn_id)


def bulk_update_transactions(conn: sqlite3.Connection, payload: BulkUpdateIn) -> int:
    now = utc_now_iso()
    if not (payload.add_tags or payload.group_id is not None or payload.kind or payload.mark_reviewed):
        raise ValueError("Choose a bulk action")
    updated = 0
    with db_transaction(conn):
        tag_ids = _get_or_create_tag_ids(conn, payload.add_tags)
        for tid in dict.fromkeys(payload.transaction_ids):
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tid,)).fetchone()
            if row is None or row["resolution_status"] != "active" or _pending_bill(conn, tid) or row["is_split"]:
                raise ValueError("Select only active, unsplit transactions with no pending match")
            if payload.mark_reviewed and (payload.kind or row["kind"]) == "unclassified":
                raise ValueError("Classify deposits before marking reviewed")
            if (
                payload.kind
                and payload.kind != row["kind"]
                and (
                    row["lent_to"]
                    or conn.execute(
                        "SELECT 1 FROM links WHERE link_type = 'reimbursement_of' AND status = 'active' AND source_txn_id = ?",
                        (tid,),
                    ).fetchone()
                )
            ):
                raise ValueError("Cannot reclassify a linked payment")
            sets: list[str] = ["updated_at = ?"]
            params: list[object] = [now]
            if payload.group_id is not None:
                sets.append("group_id = ?")
                sets.append("manual_group_lock = 1")
                params.append(payload.group_id)
            if payload.kind is not None:
                sets.append("kind = ?")
                sets.append("manual_kind_lock = 1")
                params.append(payload.kind)
            if payload.mark_reviewed:
                sets.append("needs_review = 0")
                sets.append("review_reason = NULL")
            params.append(tid)
            conn.execute(f"UPDATE transactions SET {', '.join(sets)} WHERE id = ?", tuple(params))
            for tag_id in tag_ids:
                conn.execute(
                    "INSERT OR IGNORE INTO line_tags (transaction_id, tag_id) VALUES (?, ?)",
                    (tid, tag_id),
                )
            updated += 1
    return updated


def resolve_possible_duplicate(
    conn: sqlite3.Connection,
    *,
    txn_id: int,
    payload: ResolveDuplicateIn,
) -> None:
    now = utc_now_iso()
    unsorted_id = get_unsorted_group_id(conn)
    row = conn.execute(
        "SELECT id, group_id, kind, resolution_status FROM transactions WHERE id = ?",
        (txn_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Transaction #{txn_id} not found")

    with db_transaction(conn):
        if not conn.execute(
            "SELECT 1 FROM transactions WHERE id = ? AND resolution_status = 'pending_duplicate'", (txn_id,)
        ).fetchone():
            raise ValueError("This duplicate has already been resolved")
        if payload.action == "keep_both":
            still_needs = (
                1 if (int(row["group_id"]) == unsorted_id or str(row["kind"]) in ("unclassified", "refund")) else 0
            )
            conn.execute(
                """
                UPDATE transactions
                SET resolution_status = 'active',
                    needs_review = ?,
                    review_reason = CASE WHEN ? = 0 THEN NULL ELSE 'Needs category' END,
                    updated_at = ?
                WHERE id = ?
                """,
                (still_needs, still_needs, now, txn_id),
            )
            conn.execute(
                "UPDATE links SET status = 'dismissed' WHERE source_txn_id = ? AND link_type = 'possible_duplicate'",
                (txn_id,),
            )
        else:
            # Mark superseded so it stays out of v_lines & dedup doesn't re-add it unless batch undone
            conn.execute(
                """
                UPDATE transactions
                SET resolution_status = 'superseded', needs_review = 0, review_reason = NULL, updated_at = ?
                WHERE id = ?
                """,
                (now, txn_id),
            )
            conn.execute(
                "UPDATE links SET status = 'active' WHERE source_txn_id = ? AND link_type = 'possible_duplicate'",
                (txn_id,),
            )


def resolve_manual_template_merge(
    conn: sqlite3.Connection,
    *,
    payload: ResolveTemplateMergeIn,
) -> None:
    link = conn.execute(
        "SELECT * FROM links WHERE id = ? AND link_type = 'manual_template_merge'",
        (payload.link_id,),
    ).fetchone()
    if link is None:
        raise ValueError(f"Merge link #{payload.link_id} not found")

    import_txn_id = int(link["source_txn_id"])
    manual_txn_id = int(link["target_txn_id"])
    template_item_id = int(link["template_item_id"])
    target_month = str(link["target_month"])
    now = utc_now_iso()

    with db_transaction(conn):
        if not conn.execute("SELECT 1 FROM links WHERE id = ? AND status = 'pending'", (payload.link_id,)).fetchone():
            raise ValueError("This bill match has already been resolved")
        if payload.action == "merge_into_import":
            t_item = conn.execute("SELECT group_id FROM template_items WHERE id = ?", (template_item_id,)).fetchone()
            # Supersede manual line so it stops counting & preserves undo recovery
            conn.execute(
                """
                UPDATE transactions
                SET resolution_status = 'superseded',
                    superseded_by_txn_id = ?,
                    needs_review = 0,
                    updated_at = ?
                WHERE id = ?
                """,
                (import_txn_id, now, manual_txn_id),
            )
            # Repoint template_match link to the real imported transaction
            conn.execute(
                """
                UPDATE links
                SET status = 'dismissed'
                WHERE template_item_id = ? AND target_month = ? AND link_type = 'template_match'
                  AND occurrence_date IS ? AND source_txn_id = ?
                """,
                (template_item_id, target_month, link["occurrence_date"], manual_txn_id),
            )
            conn.execute(
                """
                INSERT INTO links (link_type, source_txn_id, template_item_id, target_month, occurrence_date, status, created_at)
                VALUES ('template_match', ?, ?, ?, ?, 'active', ?)
                """,
                (import_txn_id, template_item_id, target_month, link["occurrence_date"], now),
            )
            conn.execute(
                "UPDATE links SET status = 'active' WHERE id = ?",
                (payload.link_id,),
            )
            if t_item is not None:
                conn.execute(
                    """
                    UPDATE transactions
                    SET group_id = ?, needs_review = 0, review_reason = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (int(t_item["group_id"]), now, import_txn_id),
                )
        else:
            conn.execute("UPDATE links SET status = 'dismissed' WHERE id = ?", (payload.link_id,))
            conn.execute(
                "UPDATE transactions SET needs_review = 0, review_reason = NULL, updated_at = ? WHERE id = ?",
                (now, import_txn_id),
            )


def export_lines_csv(lines: list[TransactionLineOut]) -> str:
    """Export filtered lines to CSV (with splits listed separately and section/group/tags/merchant)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Line ID",
            "Txn Date",
            "Post Date",
            "Effective Month",
            "Account",
            "Kind",
            "Amount",
            "Section",
            "Group",
            "Merchant",
            "Tags",
            "Raw Description",
            "Note",
            "Lent To",
            "Lent Amount",
            "Lent Remaining",
            "Is Split Line",
        ]
    )
    for ln in lines:
        amt_str = f"{ln.amount_cents / 100:.2f}"
        tags_str = ", ".join(t.name for t in ln.tags)
        lent_amt_str = f"{ln.lent_amount_cents / 100:.2f}" if ln.lent_amount_cents is not None else ""
        lent_rem_str = f"{ln.lent_remaining_cents / 100:.2f}" if ln.lent_amount_cents is not None else ""
        writer.writerow(
            [
                ln.line_id,
                ln.txn_date,
                ln.post_date,
                ln.effective_month,
                ln.account_name,
                ln.kind,
                amt_str,
                ln.section_name,
                ln.group_name,
                ln.merchant_name or "",
                tags_str,
                ln.raw_description,
                ln.note,
                ln.lent_to or "",
                lent_amt_str,
                lent_rem_str,
                "yes" if ln.split_id is not None else "no",
            ]
        )
    return buf.getvalue()
