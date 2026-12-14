from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass

from app.db.connection import db_transaction, utc_now_iso
from app.domain.rules import ClassifiableLine, RuleActions, RuleConditions, rule_matches
from app.schemas.models import (
    DryRunMatchOut,
    RuleCreateIn,
    RuleDryRunOut,
    RuleOut,
    RuleUpdateIn,
)


def list_rules(conn: sqlite3.Connection) -> list[RuleOut]:
    rows = conn.execute("SELECT * FROM rules ORDER BY priority ASC, id ASC").fetchall()
    return [
        RuleOut(
            id=int(r["id"]),
            name=str(r["name"]),
            priority=int(r["priority"]),
            is_enabled=bool(r["is_enabled"]),
            conditions=RuleConditions.model_validate_json(str(r["conditions_json"])),
            actions=RuleActions.model_validate_json(str(r["actions_json"])),
            hit_count=int(r["hit_count"]),
        )
        for r in rows
    ]


@dataclass
class RuleChange:
    preview: DryRunMatchOut
    group_id: int
    kind: str
    merchant_id: int | None
    clear_review: bool
    tags: list[int]


def matching_lines(
    conn: sqlite3.Connection, conditions: RuleConditions
) -> Iterator[tuple[sqlite3.Row, ClassifiableLine]]:
    """Only resolve active, unsplit lines with no outstanding bill decision."""
    rows = conn.execute(
        """
        SELECT t.*, g.name AS group_name
        FROM transactions t
        JOIN groups g ON g.id = t.group_id
        WHERE t.is_split = 0 AND t.resolution_status = 'active'
          AND NOT EXISTS (
            SELECT 1 FROM links l WHERE l.source_txn_id = t.id
            AND l.link_type = 'manual_template_merge' AND l.status = 'pending'
          )
        ORDER BY t.txn_date DESC, t.id DESC
        """
    )
    for row in rows:
        line = ClassifiableLine(
            account_id=row["account_id"],
            amount_cents=row["amount_cents"],
            raw_description=row["raw_description"],
            merchant_id=row["merchant_id"],
            kind=row["kind"],
            group_id=row["group_id"],
            manual_group_lock=bool(row["manual_group_lock"]),
            manual_kind_lock=bool(row["manual_kind_lock"]),
        )
        if rule_matches(conditions, line):
            yield row, line


def _validate_rule(conditions: RuleConditions, actions: RuleActions | None) -> None:
    lo, hi = conditions.amount_min_cents, conditions.amount_max_cents
    if (lo is not None and lo < 0) or (hi is not None and hi < (lo or 0)):
        raise ValueError("Enter a valid nonnegative amount range")
    if actions is not None and not (actions.group_id or actions.kind or actions.tag_ids or actions.merchant_id):
        raise ValueError("Choose a rule action")


def _changes(
    conn: sqlite3.Connection, conditions: RuleConditions, actions: RuleActions | None, *, similar_to: int | None = None
) -> Iterator[RuleChange]:
    _validate_rule(conditions, actions)
    act = actions or RuleActions()
    for row, line in matching_lines(conn, conditions):
        tid = int(row["id"])
        if similar_to is not None and (tid == similar_to or line.manual_group_lock):
            continue
        can_group = act.group_id is not None and not line.manual_group_lock
        group = act.group_id if act.group_id is not None and can_group else line.group_id
        kind = act.kind if act.kind is not None and not line.manual_kind_lock and not row["lent_to"] else line.kind
        merchant = act.merchant_id if act.merchant_id is not None else line.merchant_id
        clear_review = bool(row["needs_review"]) and kind != "unclassified" and (can_group or kind != line.kind)
        tags: list[int] = []
        if act.tag_ids:
            existing = {r[0] for r in conn.execute("SELECT tag_id FROM line_tags WHERE transaction_id = ?", (tid,))}
            tags = sorted(set(act.tag_ids) - existing)
        changed = (group, kind, merchant) != (line.group_id, line.kind, line.merchant_id) or clear_review or bool(tags)
        locked = line.manual_group_lock or line.manual_kind_lock
        preview = DryRunMatchOut(
            transaction_id=tid,
            txn_date=row["txn_date"],
            raw_description=line.raw_description,
            amount_cents=line.amount_cents,
            current_group_name=row["group_name"],
            manual_locked=locked,
            would_update=changed if actions is not None else not locked,
        )
        yield RuleChange(preview, group, kind, merchant, clear_review, tags)


def dry_run_rule_conditions(
    conn: sqlite3.Connection, *, conditions: RuleConditions, actions: RuleActions | None = None
) -> RuleDryRunOut:
    matches = [change.preview for change in _changes(conn, conditions, actions)]
    return RuleDryRunOut(
        total_matches=len(matches), would_update_count=sum(m.would_update for m in matches), matches=matches[:100]
    )


def apply_matching_rule(
    conn: sqlite3.Connection,
    rule_id: int,
    conditions: RuleConditions,
    actions: RuleActions,
    *,
    similar_to: int | None = None,
) -> int:
    """Run the same plan as preview inside the caller's write transaction."""
    now = utc_now_iso()
    changes = [c for c in _changes(conn, conditions, actions, similar_to=similar_to) if c.preview.would_update]
    for change in changes:
        tid = change.preview.transaction_id
        conn.execute(
            """
            UPDATE transactions
            SET group_id = ?, kind = ?, merchant_id = ?,
                needs_review = CASE WHEN ? THEN 0 ELSE needs_review END,
                review_reason = CASE WHEN ? THEN NULL ELSE review_reason END,
                updated_at = ?
            WHERE id = ?
            """,
            (change.group_id, change.kind, change.merchant_id, change.clear_review, change.clear_review, now, tid),
        )
        for tag_id in change.tags:
            conn.execute("INSERT INTO line_tags (transaction_id, tag_id) VALUES (?, ?)", (tid, tag_id))
    if changes:
        conn.execute("UPDATE rules SET hit_count = hit_count + ? WHERE id = ?", (len(changes), rule_id))
    return len(changes)


def apply_rule_retroactively(conn: sqlite3.Connection, rule_id: int) -> int:
    with db_transaction(conn):
        row = conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
        if row is None:
            raise ValueError(f"Rule #{rule_id} not found")
        return apply_matching_rule(
            conn,
            rule_id,
            RuleConditions.model_validate_json(row["conditions_json"]),
            RuleActions.model_validate_json(row["actions_json"]),
        )


def create_rule(conn: sqlite3.Connection, payload: RuleCreateIn) -> RuleOut:
    _validate_rule(payload.conditions, payload.actions)
    now = utc_now_iso()
    with db_transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO rules (name, priority, is_enabled, conditions_json, actions_json, hit_count, created_at)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (
                payload.name.strip(),
                payload.priority,
                1 if payload.is_enabled else 0,
                payload.conditions.model_dump_json(),
                payload.actions.model_dump_json(),
                now,
            ),
        )
        assert cur.lastrowid is not None
        rid = int(cur.lastrowid)

        if payload.apply_now and payload.is_enabled:
            apply_matching_rule(conn, rid, payload.conditions, payload.actions)

    for rule in list_rules(conn):
        if rule.id == rid:
            return rule
    raise RuntimeError("Created rule not found")


def update_rule(conn: sqlite3.Connection, rule_id: int, payload: RuleUpdateIn) -> RuleOut:
    row = conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
    if row is None:
        raise ValueError(f"Rule #{rule_id} not found")
    with db_transaction(conn):
        conn.execute(
            """
            UPDATE rules
            SET name = ?, priority = ?, is_enabled = ?, conditions_json = ?, actions_json = ?
            WHERE id = ?
            """,
            (
                payload.name.strip() if payload.name is not None else str(row["name"]),
                payload.priority if payload.priority is not None else int(row["priority"]),
                (1 if payload.is_enabled else 0) if payload.is_enabled is not None else int(row["is_enabled"]),
                payload.conditions.model_dump_json() if payload.conditions is not None else str(row["conditions_json"]),
                payload.actions.model_dump_json() if payload.actions is not None else str(row["actions_json"]),
                rule_id,
            ),
        )
    for rule in list_rules(conn):
        if rule.id == rule_id:
            return rule
    raise RuntimeError("Updated rule not found")


def delete_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    with db_transaction(conn):
        conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
