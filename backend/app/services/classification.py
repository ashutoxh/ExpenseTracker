from __future__ import annotations

import sqlite3

from app.db.connection import utc_now_iso
from app.domain.matching import (
    PurchaseCandidate,
    TemplateMatcherItem,
    TemplateTxnCandidate,
    TransferSide,
    is_card_payment_evidence,
    is_checking_card_payment_evidence,
    is_reward_statement_credit,
    match_refund_to_purchase,
    matching_bill_date,
    pair_card_payments,
)
from app.domain.merchant import clean_merchant_name
from app.domain.rules import ClassifiableLine, RuleActions, RuleConditions, RuleInput, evaluate_rules


def get_unsorted_group_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM groups WHERE is_unsorted = 1 LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("System Unsorted group missing")
    return int(row["id"])


def get_group_id_by_name(conn: sqlite3.Connection, name: str) -> int | None:
    row = conn.execute("SELECT id FROM groups WHERE name = ? LIMIT 1", (name,)).fetchone()
    return int(row["id"]) if row else None


def load_alias_map(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute(
        """
        SELECT ma.pattern, m.canonical_name
        FROM merchant_aliases ma
        JOIN merchants m ON m.id = ma.merchant_id
        """
    ).fetchall()
    return {str(r["pattern"]): str(r["canonical_name"]) for r in rows}


def load_enabled_rules(conn: sqlite3.Connection) -> list[RuleInput]:
    rows = conn.execute(
        "SELECT id, name, priority, is_enabled, conditions_json, actions_json FROM rules WHERE is_enabled = 1 ORDER BY priority ASC, id ASC"
    ).fetchall()
    return [
        RuleInput(
            id=int(r["id"]),
            name=str(r["name"]),
            priority=int(r["priority"]),
            is_enabled=bool(r["is_enabled"]),
            conditions=RuleConditions.model_validate_json(str(r["conditions_json"])),
            actions=RuleActions.model_validate_json(str(r["actions_json"])),
        )
        for r in rows
    ]


def get_or_create_merchant(
    conn: sqlite3.Connection,
    canonical_name: str,
    *,
    batch_id: int | None = None,
) -> tuple[int, int | None, bool]:
    """Return (merchant_id, default_group_id, always_review)."""
    row = conn.execute(
        "SELECT id, default_group_id, always_review FROM merchants WHERE canonical_name = ?",
        (canonical_name,),
    ).fetchone()
    if row is not None:
        return (
            int(row["id"]),
            int(row["default_group_id"]) if row["default_group_id"] is not None else None,
            bool(row["always_review"]),
        )
    always_review = 1 if canonical_name.lower() == "amazon" else 0
    cur = conn.execute(
        """
        INSERT INTO merchants (canonical_name, default_group_id, always_review, created_by_batch_id, created_at)
        VALUES (?, NULL, ?, ?, ?)
        """,
        (canonical_name, always_review, batch_id, utc_now_iso()),
    )
    assert cur.lastrowid is not None
    return int(cur.lastrowid), None, bool(always_review)


def suggest_group_from_history_or_category(
    conn: sqlite3.Connection,
    *,
    merchant_id: int | None,
    raw_category: str | None,
    unsorted_group_id: int,
) -> int | None:
    """Pick the most frequent manual group for this merchant, else map bank category."""
    if merchant_id is not None:
        hist = conn.execute(
            """
            SELECT group_id, COUNT(*) AS cnt
            FROM transactions
            WHERE merchant_id = ? AND group_id != ? AND resolution_status = 'active' AND is_split = 0
            GROUP BY group_id
            ORDER BY cnt DESC
            LIMIT 1
            """,
            (merchant_id, unsorted_group_id),
        ).fetchone()
        if hist is not None:
            return int(hist["group_id"])

    if raw_category:
        cat_u = raw_category.strip().upper()
        cat_map = {
            "FOOD & DRINK": "Restaurants",
            "RESTAURANTS": "Restaurants",
            "GROCERIES": "Groceries",
            "TRAVEL": "Transit",
            "TRAVEL/ ENTERTAINMENT": "Transit",
            "TRAVEL/ENTERTAINMENT": "Transit",
            "BILLS & UTILITIES": "Electricity",
            "SHOPPING": "Shopping",
            "MERCHANDISE": "Shopping",
            "HEALTH & WELLNESS": "Health & Pharmacy",
            "SERVICES": "Household & Maintenance",
        }
        target_name = cat_map.get(cat_u)
        if target_name:
            return get_group_id_by_name(conn, target_name)
    return None


def classify_candidate_row(
    conn: sqlite3.Connection,
    *,
    account_id: int,
    account_type: str,
    description: str,
    amount_cents: int,
    raw_category: str | None,
    raw_type: str | None,
    rules: list[RuleInput],
    alias_map: dict[str, str],
    unsorted_group_id: int,
    rewards_group_id: int | None,
) -> dict[str, object]:
    """Pure classification preview against current DB state without mutating DB."""
    clean_name = clean_merchant_name(description, alias_map)
    m_row = conn.execute(
        "SELECT id, default_group_id, always_review FROM merchants WHERE canonical_name = ?",
        (clean_name,),
    ).fetchone()
    merchant_id = int(m_row["id"]) if m_row else None
    default_group_id = int(m_row["default_group_id"]) if (m_row and m_row["default_group_id"] is not None) else None
    always_review = bool(m_row["always_review"]) if m_row else (clean_name.lower() == "amazon")

    # Initial kind from strict bank evidence
    if account_type == "credit_card":
        if amount_cents < 0:
            initial_kind = "expense"
        elif is_reward_statement_credit(description, raw_category):
            initial_kind = "income"
        elif is_card_payment_evidence(description, raw_type):
            initial_kind = "transfer"
        else:
            initial_kind = "refund"
    else:
        if amount_cents < 0:
            initial_kind = "transfer" if is_checking_card_payment_evidence(description) else "expense"
        else:
            initial_kind = "unclassified"

    initial_group = unsorted_group_id
    if initial_kind == "income" and is_reward_statement_credit(description, raw_category) and rewards_group_id:
        initial_group = rewards_group_id

    rule_res = evaluate_rules(
        rules,
        ClassifiableLine(
            account_id=account_id,
            amount_cents=amount_cents,
            raw_description=description,
            merchant_id=merchant_id,
            kind=initial_kind,
            group_id=initial_group,
        ),
    )

    kind = rule_res.kind
    group_id = rule_res.group_id
    merchant_id = rule_res.merchant_id
    matched_rules = rule_res.matched_rule_ids

    # Apply merchant default group only if no rule set group and not always_review
    if (
        group_id == unsorted_group_id
        and default_group_id is not None
        and not always_review
        and kind in ("expense", "income", "refund", "reimbursement")
    ):
        group_id = default_group_id

    needs_review = False
    review_reason: str | None = None
    if kind == "unclassified":
        needs_review = True
        review_reason = "Unclassified inflow"
    elif kind == "transfer":
        # Transfers stay in inbox until paired
        needs_review = True
        review_reason = "Unmatched transfer"
    elif kind == "refund":
        needs_review = True
        review_reason = "Needs refund match"
    elif always_review and group_id == unsorted_group_id:
        needs_review = True
        review_reason = "Amazon order needs review"
    elif group_id == unsorted_group_id and kind == "expense":
        needs_review = True
        review_reason = "No group assigned"

    suggested_group_id: int | None = None
    if group_id == unsorted_group_id and kind in ("expense", "refund"):
        suggested_group_id = suggest_group_from_history_or_category(
            conn,
            merchant_id=merchant_id,
            raw_category=raw_category,
            unsorted_group_id=unsorted_group_id,
        )

    return {
        "clean_merchant": clean_name,
        "merchant_id": merchant_id,
        "kind": kind,
        "group_id": group_id,
        "suggested_group_id": suggested_group_id,
        "needs_review": needs_review,
        "review_reason": review_reason,
        "tag_ids": rule_res.tag_ids,
        "matched_rule_ids": matched_rules,
    }


def reconcile_post_commit_links(conn: sqlite3.Connection, batch_id: int) -> tuple[int, int, int]:
    """Run transfer pairing, refund matching, and template matching after committing a batch.

    Returns (matched_transfers_count, matched_refunds_count, matched_templates_count).
    """
    now = utc_now_iso()
    unsorted_id = get_unsorted_group_id(conn)

    # 1. Card payment transfer pairing across all active unpaired transfers
    all_transfers = conn.execute(
        """
        SELECT t.id, t.account_id, a.account_type, a.last_four, a.institution,
               t.post_date, t.amount_cents, t.raw_description, t.raw_type
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE t.kind = 'transfer'
          AND t.resolution_status = 'active'
          AND NOT EXISTS (
              SELECT 1 FROM links l
              WHERE l.link_type = 'transfer_pair'
                AND l.status = 'active'
                AND (l.source_txn_id = t.id OR l.target_txn_id = t.id)
          )
        """
    ).fetchall()

    chk_sides: list[TransferSide] = []
    crd_sides: list[TransferSide] = []
    for r in all_transfers:
        side = TransferSide(
            txn_id=int(r["id"]),
            account_id=int(r["account_id"]),
            account_type=str(r["account_type"]),
            account_last_four=str(r["last_four"]) if r["last_four"] else None,
            institution=str(r["institution"]),
            post_date=str(r["post_date"]),
            amount_cents=int(r["amount_cents"]),
            raw_description=str(r["raw_description"]),
            raw_type=str(r["raw_type"]) if r["raw_type"] else None,
        )
        if side.account_type == "checking" and side.amount_cents < 0:
            chk_sides.append(side)
        elif side.account_type == "credit_card" and side.amount_cents > 0:
            crd_sides.append(side)

    pairs = pair_card_payments(chk_sides, crd_sides)
    for chk_id, crd_id in pairs:
        conn.execute(
            """
            INSERT INTO links (link_type, source_txn_id, target_txn_id, status, created_at)
            VALUES ('transfer_pair', ?, ?, 'active', ?)
            """,
            (chk_id, crd_id, now),
        )
        conn.execute(
            """
            UPDATE transactions
            SET needs_review = 0, review_reason = NULL, updated_at = ?
            WHERE id IN (?, ?)
            """,
            (now, chk_id, crd_id),
        )

    # 2. Refund matching for newly imported card refunds
    new_refunds = conn.execute(
        """
        SELECT id, account_id, merchant_id, post_date, amount_cents, manual_group_lock
        FROM transactions
        WHERE import_batch_id = ? AND kind = 'refund' AND resolution_status = 'active'
        """,
        (batch_id,),
    ).fetchall()

    matched_refunds = 0
    if new_refunds:
        purchases_rows = conn.execute(
            """
            SELECT t.id, t.account_id, t.merchant_id, t.post_date, t.amount_cents,
                   t.group_id, t.is_split, COALESCE(m.always_review, 0) AS always_review
            FROM transactions t
            LEFT JOIN merchants m ON m.id = t.merchant_id
            WHERE t.kind = 'expense'
              AND t.amount_cents < 0
              AND t.resolution_status = 'active'
            """
        ).fetchall()
        purchase_candidates = [
            PurchaseCandidate(
                txn_id=int(p["id"]),
                account_id=int(p["account_id"]),
                merchant_id=int(p["merchant_id"]) if p["merchant_id"] is not None else None,
                post_date=str(p["post_date"]),
                amount_cents=int(p["amount_cents"]),
                group_id=int(p["group_id"]),
                is_split=bool(p["is_split"]),
                always_review=bool(p["always_review"]),
            )
            for p in purchases_rows
        ]
        for ref in new_refunds:
            decision = match_refund_to_purchase(
                account_id=int(ref["account_id"]),
                merchant_id=int(ref["merchant_id"]) if ref["merchant_id"] is not None else None,
                refund_post_date=str(ref["post_date"]),
                refund_amount_cents=int(ref["amount_cents"]),
                purchases=purchase_candidates,
            )
            if decision.auto_link and decision.matched_purchase_id and decision.inherited_group_id:
                conn.execute(
                    """
                    INSERT INTO links (link_type, source_txn_id, target_txn_id, status, created_at)
                    VALUES ('refund_of', ?, ?, 'active', ?)
                    """,
                    (int(ref["id"]), decision.matched_purchase_id, now),
                )
                if not bool(ref["manual_group_lock"]):
                    conn.execute(
                        """
                        UPDATE transactions
                        SET group_id = ?, needs_review = 0, review_reason = NULL, updated_at = ?
                        WHERE id = ?
                        """,
                        (decision.inherited_group_id, now, int(ref["id"])),
                    )
                matched_refunds += 1
            elif decision.suggested_purchase_ids:
                # Surface best suggested purchase as pending link for inbox
                conn.execute(
                    """
                    INSERT INTO links (link_type, source_txn_id, target_txn_id, status, created_at)
                    VALUES ('refund_of', ?, ?, 'pending', ?)
                    """,
                    (int(ref["id"]), decision.suggested_purchase_ids[0], now),
                )

    # 3. Template matching for newly imported active expenses
    template_rows = conn.execute(
        """
        SELECT id, name, expected_amount_cents, due_day, recurrence, target_month,
               match_merchant_id, match_description_contains, amount_tolerance_cents, date_window_days,
               effective_from_month, effective_to_month, anchor_date
        FROM template_items
        WHERE is_active = 1
        """
    ).fetchall()
    template_items = [
        TemplateMatcherItem(
            id=int(t["id"]),
            name=str(t["name"]),
            expected_amount_cents=int(t["expected_amount_cents"]),
            due_day=int(t["due_day"]),
            recurrence=str(t["recurrence"]),
            target_month=str(t["target_month"]) if t["target_month"] else None,
            match_merchant_id=int(t["match_merchant_id"]) if t["match_merchant_id"] is not None else None,
            match_description_contains=str(t["match_description_contains"])
            if t["match_description_contains"]
            else None,
            amount_tolerance_cents=int(t["amount_tolerance_cents"]),
            date_window_days=int(t["date_window_days"]),
            anchor_date=t["anchor_date"],
            effective_from_month=str(t["effective_from_month"] or "0000-00"),
            effective_to_month=str(t["effective_to_month"]) if t["effective_to_month"] else None,
        )
        for t in template_rows
    ]

    new_txns = conn.execute(
        """
        SELECT id, effective_month, txn_date, amount_cents, merchant_id, raw_description, kind, group_id, manual_group_lock
        FROM transactions
        WHERE import_batch_id = ? AND resolution_status = 'active' AND kind = 'expense'
        """,
        (batch_id,),
    ).fetchall()

    matched_templates = 0
    for tx in new_txns:
        cand = TemplateTxnCandidate(
            txn_id=int(tx["id"]),
            effective_month=str(tx["effective_month"]),
            txn_date=str(tx["txn_date"]),
            amount_cents=int(tx["amount_cents"]),
            merchant_id=int(tx["merchant_id"]) if tx["merchant_id"] is not None else None,
            raw_description=str(tx["raw_description"]),
            kind=str(tx["kind"]),
        )
        for t_item in template_items:
            occurrence = matching_bill_date(t_item, cand)
            if (
                not occurrence
                or conn.execute(
                    "SELECT 1 FROM template_skips WHERE template_item_id = ? AND occurrence_date = ?",
                    (t_item.id, occurrence),
                ).fetchone()
            ):
                continue
            # Check if a manual hand-paid txn already exists for this (template_item_id, month)
            existing_link = conn.execute(
                """
                SELECT l.id, l.source_txn_id, t.source
                FROM links l
                JOIN transactions t ON t.id = l.source_txn_id
                WHERE l.link_type = 'template_match'
                  AND l.template_item_id = ?
                  AND l.occurrence_date = ?
                  AND l.status = 'active'
                  AND t.resolution_status = 'active'
                LIMIT 1
                """,
                (t_item.id, occurrence),
            ).fetchone()

            if existing_link is not None:
                if str(existing_link["source"]) == "manual":
                    # Flag imported transaction in Inbox to merge with manual payment (avoid double-count!)
                    conn.execute(
                        """
                        INSERT INTO links (link_type, source_txn_id, target_txn_id, template_item_id, target_month, occurrence_date, status, created_at)
                        VALUES ('manual_template_merge', ?, ?, ?, ?, ?, 'pending', ?)
                        """,
                        (
                            cand.txn_id,
                            int(existing_link["source_txn_id"]),
                            t_item.id,
                            cand.effective_month,
                            occurrence,
                            now,
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE transactions
                        SET needs_review = 1,
                            review_reason = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (f"Matches hand-paid bill '{t_item.name}' — merge to avoid double count", now, cand.txn_id),
                    )
                break

            # Auto-link imported transaction to template item and inherit template item's group if Unsorted
            t_group_row = conn.execute("SELECT group_id FROM template_items WHERE id = ?", (t_item.id,)).fetchone()
            conn.execute(
                """
                INSERT INTO links (link_type, source_txn_id, template_item_id, target_month, occurrence_date, status, created_at)
                VALUES ('template_match', ?, ?, ?, ?, 'active', ?)
                """,
                (cand.txn_id, t_item.id, cand.effective_month, occurrence, now),
            )
            if t_group_row is not None and int(tx["group_id"]) == unsorted_id and not bool(tx["manual_group_lock"]):
                conn.execute(
                    """
                    UPDATE transactions
                    SET group_id = ?, needs_review = 0, review_reason = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (int(t_group_row["group_id"]), now, cand.txn_id),
                )
            matched_templates += 1
            break

    return len(pairs), matched_refunds, matched_templates
