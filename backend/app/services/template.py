from __future__ import annotations

import sqlite3
from datetime import date
from typing import Literal

from app.db.connection import db_transaction, utc_now_iso
from app.domain.matching import bill_dates
from app.schemas.models import (
    EndedTemplateItemOut,
    GroupCreate,
    GroupOut,
    GroupUpdate,
    MarkTemplatePaidIn,
    MonthGoalIn,
    MonthGoalOut,
    SectionCreate,
    SectionOut,
    SectionUpdate,
    TemplateChecklistRowOut,
    TemplateItemCreateIn,
    TemplateItemUpdateIn,
)


def previous_month(month: str) -> str:
    yr, mo = (int(p) for p in month.split("-"))
    if mo == 1:
        if yr <= 0:
            return "0000-00"
        return f"{yr - 1:04d}-12"
    return f"{yr:04d}-{mo - 1:02d}"


def list_sections_with_groups(
    conn: sqlite3.Connection,
    *,
    include_archived: bool = False,
) -> list[SectionOut]:
    sec_where = "" if include_archived else "WHERE archived_at IS NULL"
    grp_where = "" if include_archived else "WHERE g.archived_at IS NULL AND s.archived_at IS NULL"
    sec_rows = conn.execute(
        f"SELECT * FROM sections {sec_where} ORDER BY (archived_at IS NOT NULL) ASC, sort_order ASC, id ASC"
    ).fetchall()
    grp_rows = conn.execute(
        f"""
        SELECT g.*, s.name AS section_name
        FROM groups g
        JOIN sections s ON s.id = g.section_id
        {grp_where}
        ORDER BY (g.archived_at IS NOT NULL) ASC, g.sort_order ASC, g.id ASC
        """
    ).fetchall()
    groups_by_sec: dict[int, list[GroupOut]] = {}
    for g in grp_rows:
        sid = int(g["section_id"])
        groups_by_sec.setdefault(sid, []).append(
            GroupOut(
                id=int(g["id"]),
                section_id=sid,
                section_name=str(g["section_name"]),
                name=str(g["name"]),
                sort_order=int(g["sort_order"]),
                is_unsorted=bool(g["is_unsorted"]),
                monthly_cap_cents=int(g["monthly_cap_cents"]) if g["monthly_cap_cents"] is not None else None,
                archived_at=str(g["archived_at"]) if g["archived_at"] else None,
            )
        )
    return [
        SectionOut(
            id=int(s["id"]),
            name=str(s["name"]),
            sort_order=int(s["sort_order"]),
            is_system=bool(s["is_system"]),
            monthly_cap_cents=int(s["monthly_cap_cents"]) if s["monthly_cap_cents"] is not None else None,
            archived_at=str(s["archived_at"]) if s["archived_at"] else None,
            groups=groups_by_sec.get(int(s["id"]), []),
        )
        for s in sec_rows
    ]


def create_section(conn: sqlite3.Connection, payload: SectionCreate) -> SectionOut:
    sec_name = payload.name.strip()
    if not sec_name:
        raise ValueError("Section name cannot be blank")

    with db_transaction(conn):
        existing = conn.execute(
            "SELECT id, archived_at FROM sections WHERE lower(name) = lower(?)",
            (sec_name,),
        ).fetchone()
        if existing is not None:
            if existing["archived_at"] is None:
                raise ValueError(f"Section '{sec_name}' already exists")
            sec_id = int(existing["id"])
            conn.execute(
                "UPDATE sections SET name = ?, archived_at = NULL, monthly_cap_cents = ? WHERE id = ?",
                (sec_name, payload.monthly_cap_cents, sec_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO sections (name, sort_order, is_system, monthly_cap_cents) VALUES (?, 100, 0, ?)",
                (sec_name, payload.monthly_cap_cents),
            )
            assert cur.lastrowid is not None
            sec_id = int(cur.lastrowid)

    for sec in list_sections_with_groups(conn):
        if sec.id == sec_id:
            return sec
    raise RuntimeError("Created section not found")


def update_section(conn: sqlite3.Connection, sec_id: int, payload: SectionUpdate) -> SectionOut:
    row = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
    if row is None:
        raise ValueError(f"Section #{sec_id} not found")
    new_name = payload.name.strip() if payload.name is not None else str(row["name"])
    if not new_name:
        raise ValueError("Section name cannot be blank")
    if payload.clear_cap:
        new_cap = None
    elif payload.monthly_cap_cents is not None:
        new_cap = payload.monthly_cap_cents
    else:
        new_cap = row["monthly_cap_cents"]

    with db_transaction(conn):
        conn.execute(
            "UPDATE sections SET name = ?, monthly_cap_cents = ? WHERE id = ?",
            (new_name, new_cap, sec_id),
        )
    for sec in list_sections_with_groups(conn, include_archived=True):
        if sec.id == sec_id:
            return sec
    raise RuntimeError("Updated section not found")


def archive_section(
    conn: sqlite3.Connection,
    sec_id: int,
    *,
    from_month: str | None = None,
) -> None:
    row = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
    if row is None:
        raise ValueError(f"Section #{sec_id} not found")
    if bool(row["is_system"]):
        raise ValueError("System sections cannot be archived")
    now = utc_now_iso()
    with db_transaction(conn):
        conn.execute(
            "UPDATE sections SET archived_at = ? WHERE id = ? AND archived_at IS NULL",
            (now, sec_id),
        )
        conn.execute(
            "UPDATE groups SET archived_at = ? WHERE section_id = ? AND archived_at IS NULL AND is_unsorted = 0",
            (now, sec_id),
        )
        if from_month:
            prev_mo = previous_month(from_month)
            group_ids = [
                int(r["id"]) for r in conn.execute("SELECT id FROM groups WHERE section_id = ?", (sec_id,)).fetchall()
            ]
            if group_ids:
                ph = ",".join("?" for _ in group_ids)
                conn.execute(
                    f"""
                    UPDATE template_items
                    SET effective_to_month = ?
                    WHERE group_id IN ({ph})
                      AND recurrence != 'one_time'
                      AND is_active = 1
                      AND effective_from_month < ?
                      AND (effective_to_month IS NULL OR effective_to_month >= ?)
                    """,
                    (prev_mo, *group_ids, from_month, from_month),
                )
                conn.execute(
                    f"""
                    UPDATE template_items
                    SET is_active = 0
                    WHERE group_id IN ({ph})
                      AND recurrence != 'one_time'
                      AND is_active = 1
                      AND effective_from_month >= ?
                    """,
                    (*group_ids, from_month),
                )


def restore_section(conn: sqlite3.Connection, sec_id: int) -> SectionOut:
    row = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
    if row is None:
        raise ValueError(f"Section #{sec_id} not found")
    old_archived_at = row["archived_at"]
    with db_transaction(conn):
        conn.execute("UPDATE sections SET archived_at = NULL WHERE id = ?", (sec_id,))
        if old_archived_at is not None:
            conn.execute(
                "UPDATE groups SET archived_at = NULL WHERE section_id = ? AND archived_at = ?",
                (sec_id, old_archived_at),
            )
    for sec in list_sections_with_groups(conn):
        if sec.id == sec_id:
            return sec
    raise RuntimeError("Restored section not found")


def create_group(conn: sqlite3.Connection, payload: GroupCreate) -> GroupOut:
    grp_name = payload.name.strip()
    if not grp_name:
        raise ValueError("Group name cannot be blank")

    with db_transaction(conn):
        sec_id = payload.section_id
        if payload.new_section_name:
            sec_name = payload.new_section_name.strip()
            existing_sec = conn.execute(
                "SELECT id, archived_at FROM sections WHERE lower(name) = lower(?)",
                (sec_name,),
            ).fetchone()
            if existing_sec is not None:
                sec_id = int(existing_sec["id"])
                if existing_sec["archived_at"] is not None:
                    conn.execute("UPDATE sections SET archived_at = NULL WHERE id = ?", (sec_id,))
            else:
                cur_sec = conn.execute(
                    "INSERT INTO sections (name, sort_order, is_system) VALUES (?, 100, 0)",
                    (sec_name,),
                )
                assert cur_sec.lastrowid is not None
                sec_id = int(cur_sec.lastrowid)
        if sec_id is None:
            raise ValueError("Either section_id or new_section_name is required")

        existing_grp = conn.execute(
            "SELECT id, archived_at FROM groups WHERE section_id = ? AND lower(name) = lower(?)",
            (sec_id, grp_name),
        ).fetchone()
        if existing_grp is not None:
            if existing_grp["archived_at"] is None:
                raise ValueError(f"Group '{grp_name}' already exists in this section")
            gid = int(existing_grp["id"])
            conn.execute(
                "UPDATE groups SET name = ?, archived_at = NULL, monthly_cap_cents = ? WHERE id = ?",
                (grp_name, payload.monthly_cap_cents, gid),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO groups (section_id, name, sort_order, is_unsorted, monthly_cap_cents)
                VALUES (?, ?, 100, 0, ?)
                """,
                (sec_id, grp_name, payload.monthly_cap_cents),
            )
            assert cur.lastrowid is not None
            gid = int(cur.lastrowid)

    row = conn.execute(
        """
        SELECT g.*, s.name AS section_name
        FROM groups g
        JOIN sections s ON s.id = g.section_id
        WHERE g.id = ?
        """,
        (gid,),
    ).fetchone()
    assert row is not None
    return GroupOut(
        id=int(row["id"]),
        section_id=int(row["section_id"]),
        section_name=str(row["section_name"]),
        name=str(row["name"]),
        sort_order=int(row["sort_order"]),
        is_unsorted=bool(row["is_unsorted"]),
        monthly_cap_cents=int(row["monthly_cap_cents"]) if row["monthly_cap_cents"] is not None else None,
        archived_at=str(row["archived_at"]) if row["archived_at"] else None,
    )


def update_group(conn: sqlite3.Connection, group_id: int, payload: GroupUpdate) -> GroupOut:
    row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
    if row is None:
        raise ValueError(f"Group #{group_id} not found")
    new_name = payload.name.strip() if payload.name is not None else str(row["name"])
    if not new_name:
        raise ValueError("Group name cannot be blank")
    new_sec = payload.section_id if payload.section_id is not None else int(row["section_id"])
    if payload.clear_cap:
        new_cap = None
    elif payload.monthly_cap_cents is not None:
        new_cap = payload.monthly_cap_cents
    else:
        new_cap = row["monthly_cap_cents"]

    with db_transaction(conn):
        conn.execute(
            "UPDATE groups SET name = ?, section_id = ?, monthly_cap_cents = ? WHERE id = ?",
            (new_name, new_sec, new_cap, group_id),
        )

    upd = conn.execute(
        """
        SELECT g.*, s.name AS section_name
        FROM groups g
        JOIN sections s ON s.id = g.section_id
        WHERE g.id = ?
        """,
        (group_id,),
    ).fetchone()
    assert upd is not None
    return GroupOut(
        id=int(upd["id"]),
        section_id=int(upd["section_id"]),
        section_name=str(upd["section_name"]),
        name=str(upd["name"]),
        sort_order=int(upd["sort_order"]),
        is_unsorted=bool(upd["is_unsorted"]),
        monthly_cap_cents=int(upd["monthly_cap_cents"]) if upd["monthly_cap_cents"] is not None else None,
        archived_at=str(upd["archived_at"]) if upd["archived_at"] else None,
    )


def archive_group(
    conn: sqlite3.Connection,
    group_id: int,
    *,
    from_month: str | None = None,
) -> None:
    row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
    if row is None:
        raise ValueError(f"Group #{group_id} not found")
    if bool(row["is_unsorted"]):
        raise ValueError("The Unsorted group cannot be archived")
    now = utc_now_iso()
    with db_transaction(conn):
        conn.execute(
            "UPDATE groups SET archived_at = ? WHERE id = ? AND archived_at IS NULL",
            (now, group_id),
        )
        if from_month:
            prev_mo = previous_month(from_month)
            conn.execute(
                """
                UPDATE template_items
                SET effective_to_month = ?
                WHERE group_id = ?
                  AND recurrence != 'one_time'
                  AND is_active = 1
                  AND effective_from_month < ?
                  AND (effective_to_month IS NULL OR effective_to_month >= ?)
                """,
                (prev_mo, group_id, from_month, from_month),
            )
            conn.execute(
                """
                UPDATE template_items
                SET is_active = 0
                WHERE group_id = ?
                  AND recurrence != 'one_time'
                  AND is_active = 1
                  AND effective_from_month >= ?
                """,
                (group_id, from_month),
            )


def restore_group(conn: sqlite3.Connection, group_id: int) -> GroupOut:
    row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
    if row is None:
        raise ValueError(f"Group #{group_id} not found")
    with db_transaction(conn):
        conn.execute("UPDATE sections SET archived_at = NULL WHERE id = ?", (int(row["section_id"]),))
        conn.execute("UPDATE groups SET archived_at = NULL WHERE id = ?", (group_id,))
    upd = conn.execute(
        """
        SELECT g.*, s.name AS section_name
        FROM groups g
        JOIN sections s ON s.id = g.section_id
        WHERE g.id = ?
        """,
        (group_id,),
    ).fetchone()
    assert upd is not None
    return GroupOut(
        id=int(upd["id"]),
        section_id=int(upd["section_id"]),
        section_name=str(upd["section_name"]),
        name=str(upd["name"]),
        sort_order=int(upd["sort_order"]),
        is_unsorted=bool(upd["is_unsorted"]),
        monthly_cap_cents=int(upd["monthly_cap_cents"]) if upd["monthly_cap_cents"] is not None else None,
        archived_at=None,
    )


def get_template_checklist(
    conn: sqlite3.Connection,
    *,
    month: str,
    as_of_date: date | None = None,
) -> list[TemplateChecklistRowOut]:
    today = as_of_date or date.today()
    items = conn.execute(
        """
        SELECT ti.*, g.name AS group_name, g.section_id, s.name AS section_name
        FROM template_items ti
        JOIN groups g ON g.id = ti.group_id
        JOIN sections s ON s.id = g.section_id
        WHERE (
            ti.is_active = 1
            AND ti.effective_from_month <= ?
            AND (ti.effective_to_month IS NULL OR ti.effective_to_month >= ?)
            AND (ti.recurrence != 'one_time' OR ti.target_month = ?)
        )
        OR EXISTS (
            SELECT 1
            FROM links l
            JOIN transactions t ON t.id = l.source_txn_id
            WHERE l.template_item_id = ti.id
              AND l.link_type = 'template_match'
              AND l.target_month = ?
              AND l.status = 'active'
              AND t.resolution_status = 'active'
        )
        ORDER BY ti.due_day ASC, ti.id ASC
        """,
        (month, month, month, month),
    ).fetchall()

    skips = {
        (int(r["template_item_id"]), str(r["occurrence_date"]))
        for r in conn.execute(
            "SELECT template_item_id, occurrence_date FROM template_skips WHERE occurrence_date LIKE ?",
            (month + "-%",),
        ).fetchall()
    }

    matches = conn.execute(
        """
        SELECT l.template_item_id, l.occurrence_date, l.source_txn_id, t.amount_cents, t.source, t.txn_date
        FROM links l
        JOIN transactions t ON t.id = l.source_txn_id
        WHERE l.link_type = 'template_match'
          AND l.target_month = ?
          AND l.status = 'active'
          AND t.resolution_status = 'active'
        """,
        (month,),
    ).fetchall()
    match_map = {(int(m["template_item_id"]), str(m["occurrence_date"])): m for m in matches}

    out: list[TemplateChecklistRowOut] = []
    for item in items:
        iid = int(item["id"])
        due_day = int(item["due_day"])
        scheduled = (
            item["is_active"]
            and item["effective_from_month"] <= month
            and (not item["effective_to_month"] or item["effective_to_month"] >= month)
        )
        dates = (
            set(
                bill_dates(
                    month,
                    item["recurrence"],
                    due_day,
                    target_month=item["target_month"],
                    anchor_date=item["anchor_date"],
                )
            )
            if scheduled
            else set()
        )
        # Keep actual payments visible after a schedule has ended or been archived.
        dates.update(date.fromisoformat(day) for tid, day in match_map if tid == iid)
        for due_dt in sorted(dates):
            key = (iid, due_dt.isoformat())
            m_row = match_map.get(key)
            if m_row is not None:
                status = "paid"
                actual = abs(int(m_row["amount_cents"]))
                matched_txn_id = int(m_row["source_txn_id"])
                matched_source = str(m_row["source"])
                matched_date: str | None = str(m_row["txn_date"])
            elif key in skips:
                status = "skipped"
                actual = None
                matched_txn_id = None
                matched_source = None
                matched_date = None
            elif today > due_dt:
                status = "overdue"
                actual = None
                matched_txn_id = None
                matched_source = None
                matched_date = None
            else:
                status = "due"
                actual = None
                matched_txn_id = None
                matched_source = None
                matched_date = None

            out.append(
                TemplateChecklistRowOut(
                    id=iid,
                    name=str(item["name"]),
                    group_id=int(item["group_id"]),
                    group_name=str(item["group_name"]),
                    section_id=int(item["section_id"]),
                    section_name=str(item["section_name"]),
                    expected_amount_cents=int(item["expected_amount_cents"]),
                    actual_amount_cents=actual,
                    due_day=due_day,
                    due_date=due_dt.isoformat(),
                    recurrence=str(item["recurrence"]),  # type: ignore[arg-type]
                    anchor_date=item["anchor_date"],
                    target_month=str(item["target_month"]) if item["target_month"] else None,
                    effective_from_month=str(item["effective_from_month"] or "0000-00"),
                    effective_to_month=str(item["effective_to_month"]) if item["effective_to_month"] else None,
                    status=status,  # type: ignore[arg-type]
                    matched_txn_id=matched_txn_id,
                    matched_txn_source=matched_source,
                    matched_txn_date=matched_date,
                    match_merchant_id=int(item["match_merchant_id"]) if item["match_merchant_id"] is not None else None,
                    match_description_contains=str(item["match_description_contains"])
                    if item["match_description_contains"]
                    else None,
                    amount_tolerance_cents=int(item["amount_tolerance_cents"]),
                    date_window_days=int(item["date_window_days"]),
                )
            )
    return sorted(out, key=lambda bill: (bill.due_date, bill.id))


def list_ended_template_items(conn: sqlite3.Connection, *, month: str) -> list[EndedTemplateItemOut]:
    rows = conn.execute(
        """
        SELECT ti.*, g.name AS group_name, s.name AS section_name
        FROM template_items ti
        JOIN groups g ON g.id = ti.group_id
        JOIN sections s ON s.id = g.section_id
        WHERE ti.recurrence != 'one_time'
          AND ti.effective_from_month <= ?
          AND (
              ti.is_active = 0
              OR (ti.effective_to_month IS NOT NULL AND ti.effective_to_month < ?)
          )
          AND NOT EXISTS (
              SELECT 1 FROM template_items ti2
              WHERE lower(ti2.name) = lower(ti.name)
                AND ti2.group_id = ti.group_id
                AND ti2.is_active = 1
                AND ti2.effective_from_month <= ?
                AND (ti2.effective_to_month IS NULL OR ti2.effective_to_month >= ?)
          )
        ORDER BY COALESCE(ti.effective_to_month, '0000-00') DESC, ti.id DESC
        """,
        (month, month, month, month),
    ).fetchall()
    seen: set[tuple[str, int]] = set()
    out: list[EndedTemplateItemOut] = []
    for r in rows:
        key = (str(r["name"]).strip().lower(), int(r["group_id"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(
            EndedTemplateItemOut(
                id=int(r["id"]),
                name=str(r["name"]),
                group_id=int(r["group_id"]),
                group_name=str(r["group_name"]),
                section_name=str(r["section_name"]),
                expected_amount_cents=int(r["expected_amount_cents"]),
                due_day=int(r["due_day"]),
                recurrence=str(r["recurrence"]),  # type: ignore[arg-type]
                effective_from_month=str(r["effective_from_month"] or "0000-00"),
                effective_to_month=str(r["effective_to_month"]) if r["effective_to_month"] else None,
            )
        )
    return out


def create_template_item(conn: sqlite3.Connection, payload: TemplateItemCreateIn) -> int:
    if payload.recurrence == "one_time" and not payload.target_month:
        raise ValueError("target_month (YYYY-MM) is required for one-time template items")
    eff_from = (
        payload.effective_from_month
        if payload.effective_from_month
        else (payload.target_month if payload.recurrence == "one_time" and payload.target_month else "0000-00")
    )
    if not payload.name.strip():
        raise ValueError("Enter a bill name")
    anchor = payload.anchor_date
    if payload.recurrence in ("yearly", "weekly"):
        if anchor:
            first = date.fromisoformat(anchor)
            if first.day != payload.due_day:
                raise ValueError("The first due date must match the due day")
            eff_from = payload.effective_from_month or anchor[:7]
        elif payload.effective_from_month:
            anchor = bill_dates(eff_from, "monthly", payload.due_day, target_month=None, anchor_date=None)[
                0
            ].isoformat()
        else:
            raise ValueError("Specify the first due date")
    else:
        anchor = None
    if eff_from != "0000-00":
        date.fromisoformat(eff_from + "-01")
    if payload.recurrence == "one_time" and payload.target_month != eff_from:
        raise ValueError("A one-time bill must start in its due month")
    now = utc_now_iso()
    with db_transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO template_items (
                name, group_id, expected_amount_cents, due_day, recurrence, target_month,
                match_merchant_id, match_description_contains, amount_tolerance_cents,
                date_window_days, is_active, created_at, effective_from_month, effective_to_month, anchor_date
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL, ?)
            """,
            (
                payload.name.strip(),
                payload.group_id,
                payload.expected_amount_cents,
                payload.due_day,
                payload.recurrence,
                payload.target_month,
                payload.match_merchant_id,
                payload.match_description_contains,
                payload.amount_tolerance_cents,
                payload.date_window_days,
                now,
                eff_from,
                anchor,
            ),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)


def update_template_item(conn: sqlite3.Connection, item_id: int, payload: TemplateItemUpdateIn) -> int:
    row = conn.execute("SELECT * FROM template_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise ValueError(f"Template item #{item_id} not found")

    new_name = payload.name.strip() if payload.name is not None else str(row["name"])
    new_group = payload.group_id if payload.group_id is not None else int(row["group_id"])
    new_exp = (
        payload.expected_amount_cents
        if payload.expected_amount_cents is not None
        else int(row["expected_amount_cents"])
    )
    new_due = payload.due_day if payload.due_day is not None else int(row["due_day"])
    new_rec = payload.recurrence if payload.recurrence is not None else str(row["recurrence"])
    new_tgt_month = payload.target_month if payload.target_month is not None else row["target_month"]
    if payload.clear_match_merchant:
        new_merch = None
    elif payload.match_merchant_id is not None:
        new_merch = payload.match_merchant_id
    else:
        new_merch = row["match_merchant_id"]

    if payload.clear_match_description:
        new_desc = None
    elif payload.match_description_contains is not None:
        new_desc = payload.match_description_contains.strip() or None
    else:
        new_desc = row["match_description_contains"]

    new_tol = (
        payload.amount_tolerance_cents
        if payload.amount_tolerance_cents is not None
        else int(row["amount_tolerance_cents"])
    )
    new_win = payload.date_window_days if payload.date_window_days is not None else int(row["date_window_days"])
    new_active = int(payload.is_active) if payload.is_active is not None else int(row["is_active"])

    eff_from = str(row["effective_from_month"] or "0000-00")
    if not new_name:
        raise ValueError("Enter a bill name")
    anchor = payload.anchor_date or row["anchor_date"]
    if new_rec in ("weekly", "yearly"):
        if not anchor or date.fromisoformat(anchor).day != new_due:
            raise ValueError("Specify a matching first due date")
    else:
        anchor = None
    if new_rec != row["recurrence"]:
        raise ValueError("End this bill and create a new schedule to change recurrence")
    if new_rec == "one_time" and new_tgt_month != row["target_month"]:
        raise ValueError("A one-time bill belongs to its original month")
    if new_due != row["due_day"] or anchor != row["anchor_date"]:
        cutoff = payload.effective_month if payload.edit_scope == "from_month" else "0000-00"
        if conn.execute(
            """SELECT 1 FROM links WHERE template_item_id=? AND target_month>=?
               UNION ALL SELECT 1 FROM template_skips WHERE template_item_id=? AND occurrence_date>=?""",
            (item_id, cutoff, item_id, cutoff),
        ).fetchone():
            raise ValueError("This schedule has payments or skips. Change the due date from a later month.")
    should_split = (
        payload.edit_scope == "from_month"
        and payload.effective_month is not None
        and str(row["recurrence"]) != "one_time"
        and eff_from < payload.effective_month
    )

    with db_transaction(conn):
        if should_split and payload.effective_month is not None:
            cutoff = previous_month(payload.effective_month)
            old_end = row["effective_to_month"]
            now = utc_now_iso()
            conn.execute(
                "UPDATE template_items SET effective_to_month = ? WHERE id = ?",
                (cutoff, item_id),
            )
            cur = conn.execute(
                """
                INSERT INTO template_items (
                    name, group_id, expected_amount_cents, due_day, recurrence, target_month,
                    match_merchant_id, match_description_contains, amount_tolerance_cents,
                    date_window_days, is_active, created_at, effective_from_month, effective_to_month, anchor_date
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_name,
                    new_group,
                    new_exp,
                    new_due,
                    new_rec,
                    new_tgt_month,
                    new_merch,
                    new_desc,
                    new_tol,
                    new_win,
                    new_active,
                    now,
                    payload.effective_month,
                    old_end,
                    anchor,
                ),
            )
            assert cur.lastrowid is not None
            new_id = int(cur.lastrowid)
            conn.execute(
                """
                UPDATE links
                SET template_item_id = ?
                WHERE template_item_id = ?
                  AND link_type IN ('template_match', 'manual_template_merge')
                  AND target_month >= ?
                """,
                (new_id, item_id, payload.effective_month),
            )
            conn.execute(
                """
                UPDATE template_skips
                SET template_item_id = ?
                WHERE template_item_id = ? AND occurrence_date >= ?
                """,
                (new_id, item_id, payload.effective_month),
            )
            return new_id

        conn.execute(
            """
            UPDATE template_items
            SET name = ?,
                group_id = ?,
                expected_amount_cents = ?,
                due_day = ?,
                recurrence = ?,
                target_month = ?,
                match_merchant_id = ?,
                match_description_contains = ?,
                amount_tolerance_cents = ?,
                date_window_days = ?,
                is_active = ?,
                anchor_date = ?
            WHERE id = ?
            """,
            (
                new_name,
                new_group,
                new_exp,
                new_due,
                new_rec,
                new_tgt_month,
                new_merch,
                new_desc,
                new_tol,
                new_win,
                new_active,
                anchor,
                item_id,
            ),
        )
        return item_id


def delete_template_item(
    conn: sqlite3.Connection,
    item_id: int,
    *,
    from_month: str | None = None,
) -> None:
    row = conn.execute("SELECT * FROM template_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        return
    links_cnt_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM links WHERE template_item_id = ?",
        (item_id,),
    ).fetchone()
    has_links = int(links_cnt_row["cnt"]) > 0 if links_cnt_row else False
    eff_from = str(row["effective_from_month"] or "0000-00")

    with db_transaction(conn):
        if from_month and str(row["recurrence"]) != "one_time" and eff_from < from_month:
            conn.execute(
                "UPDATE template_items SET effective_to_month = ? WHERE id = ?",
                (previous_month(from_month), item_id),
            )
        elif has_links or (from_month and str(row["recurrence"]) != "one_time"):
            conn.execute(
                "UPDATE template_items SET is_active = 0, effective_to_month = COALESCE(effective_to_month, ?) WHERE id = ?",
                (previous_month(from_month) if from_month else None, item_id),
            )
        else:
            conn.execute("DELETE FROM template_items WHERE id = ?", (item_id,))


def resume_template_item(
    conn: sqlite3.Connection,
    item_id: int,
    *,
    from_month: str,
) -> int:
    row = conn.execute("SELECT * FROM template_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise ValueError(f"Template item #{item_id} not found")

    prev_mo = previous_month(from_month)
    now = utc_now_iso()
    with db_transaction(conn):
        if row["effective_to_month"] == prev_mo:
            conn.execute(
                "UPDATE template_items SET effective_to_month = NULL, is_active = 1 WHERE id = ?",
                (item_id,),
            )
            return item_id

        cur = conn.execute(
            """
            INSERT INTO template_items (
                name, group_id, expected_amount_cents, due_day, recurrence, target_month,
                match_merchant_id, match_description_contains, amount_tolerance_cents,
                date_window_days, is_active, created_at, effective_from_month, effective_to_month, anchor_date
            )
            VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, 1, ?, ?, NULL, ?)
            """,
            (
                str(row["name"]),
                int(row["group_id"]),
                int(row["expected_amount_cents"]),
                int(row["due_day"]),
                row["recurrence"],
                row["match_merchant_id"],
                row["match_description_contains"],
                int(row["amount_tolerance_cents"]),
                int(row["date_window_days"]),
                now,
                from_month,
                row["anchor_date"],
            ),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)


def _occurrence(item: sqlite3.Row, month: str, occurrence_date: str | None) -> str:
    if (
        not item["is_active"]
        or month < item["effective_from_month"]
        or (item["effective_to_month"] and month > item["effective_to_month"])
    ):
        raise ValueError("This bill is inactive for that month")
    dates = bill_dates(
        month, item["recurrence"], item["due_day"], target_month=item["target_month"], anchor_date=item["anchor_date"]
    )
    if occurrence_date is None and len(dates) == 1:
        return dates[0].isoformat()
    if occurrence_date is None or date.fromisoformat(occurrence_date) not in dates:
        raise ValueError("Select a scheduled due date in this month")
    return occurrence_date


def mark_template_item_paid(
    conn: sqlite3.Connection,
    *,
    item_id: int,
    payload: MarkTemplatePaidIn,
) -> int:
    """Create a manual hand-paid expense line linked to this template item for the given month."""
    with db_transaction(conn):
        item = conn.execute("SELECT * FROM template_items WHERE id = ?", (item_id,)).fetchone()
        if item is None:
            raise ValueError(f"Template item #{item_id} not found")

        occurrence = _occurrence(item, payload.month, payload.occurrence_date)
        existing = conn.execute(
            """
            SELECT l.source_txn_id
            FROM links l
            JOIN transactions t ON t.id = l.source_txn_id
            WHERE l.link_type = 'template_match'
              AND l.template_item_id = ?
              AND l.occurrence_date = ?
              AND l.status = 'active'
              AND t.resolution_status = 'active'
            """,
            (item_id, occurrence),
        ).fetchone()
        if existing is not None:
            return int(existing["source_txn_id"])

        acct_id = payload.account_id
        if acct_id is None:
            chk = conn.execute(
                "SELECT id FROM accounts WHERE is_active = 1 ORDER BY (account_type = 'checking') DESC, id ASC LIMIT 1"
            ).fetchone()
            if chk:
                acct_id = int(chk["id"])

        if not conn.execute("SELECT id FROM accounts WHERE id = ? AND is_active = 1", (acct_id,)).fetchone():
            raise ValueError("Choose an active account")
        paid_dt = date.fromisoformat(payload.paid_date or occurrence).isoformat()
        amt_cents = -(payload.actual_amount_cents or int(item["expected_amount_cents"]))
        now = utc_now_iso()
        desc = f"Manual Bill: {item['name']}"

        conn.execute(
            "DELETE FROM template_skips WHERE template_item_id = ? AND occurrence_date = ?",
            (item_id, occurrence),
        )
        cur = conn.execute(
            """
            INSERT INTO transactions (
                account_id, import_batch_id, source, source_format,
                raw_txn_date, raw_post_date, raw_description, raw_amount_cents,
                txn_date, post_date, effective_month, amount_cents, kind,
                group_id, merchant_id, is_split, split_version, needs_review,
                manual_group_lock, manual_kind_lock, resolution_status, note, created_at, updated_at
            )
            VALUES (?, NULL, 'manual', 'manual', ?, ?, ?, ?, ?, ?, ?, ?, 'expense', ?, ?, 0, 0, 0, 1, 1, 'active', ?, ?, ?)
            """,
            (
                acct_id,
                paid_dt,
                paid_dt,
                desc,
                amt_cents,
                paid_dt,
                paid_dt,
                payload.month,
                amt_cents,
                int(item["group_id"]),
                item["match_merchant_id"],
                payload.note,
                now,
                now,
            ),
        )
        assert cur.lastrowid is not None
        txn_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO links (link_type, source_txn_id, template_item_id, target_month, occurrence_date, status, created_at)
            VALUES ('template_match', ?, ?, ?, ?, 'active', ?)
            """,
            (txn_id, item_id, payload.month, occurrence, now),
        )
    return txn_id


def set_template_month_skip(
    conn: sqlite3.Connection, *, item_id: int, month: str, skip: bool, occurrence_date: str | None = None
) -> None:
    with db_transaction(conn):
        item = conn.execute("SELECT * FROM template_items WHERE id=?", (item_id,)).fetchone()
        if not item:
            raise ValueError("Bill not found")
        occurrence = _occurrence(item, month, occurrence_date)
        if conn.execute(
            """SELECT 1 FROM links WHERE template_item_id=? AND occurrence_date=?
               AND status='active' AND link_type='template_match'""",
            (item_id, occurrence),
        ).fetchone():
            raise ValueError("This bill is already paid")
        if skip:
            conn.execute(
                "INSERT OR IGNORE INTO template_skips (template_item_id, occurrence_date) VALUES (?, ?)",
                (item_id, occurrence),
            )
        else:
            conn.execute(
                "DELETE FROM template_skips WHERE template_item_id = ? AND occurrence_date = ?",
                (item_id, occurrence),
            )


def get_month_goal(conn: sqlite3.Connection, month: str) -> MonthGoalOut:
    row = conn.execute("SELECT * FROM month_goals WHERE month = ?", (month,)).fetchone()
    is_overridden = month != "default" and row is not None
    if row is None:
        row = conn.execute("SELECT * FROM month_goals WHERE month = 'default'").fetchone()
    if row is None:
        return MonthGoalOut(month=month, spending_goal_cents=None, savings_target_cents=None, is_overridden=False)
    return MonthGoalOut(
        month=month,
        is_overridden=is_overridden,
        spending_goal_cents=int(row["spending_goal_cents"]) if row["spending_goal_cents"] is not None else None,
        savings_target_cents=int(row["savings_target_cents"]) if row["savings_target_cents"] is not None else None,
    )


def upsert_month_goal(conn: sqlite3.Connection, payload: MonthGoalIn) -> MonthGoalOut:
    now = utc_now_iso()
    with db_transaction(conn):
        conn.execute(
            """
            INSERT INTO month_goals (month, spending_goal_cents, savings_target_cents, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(month) DO UPDATE SET
                spending_goal_cents = excluded.spending_goal_cents,
                savings_target_cents = excluded.savings_target_cents,
                updated_at = excluded.updated_at
            """,
            (payload.month, payload.spending_goal_cents, payload.savings_target_cents, now),
        )
    return get_month_goal(conn, payload.month)


CapKind = Literal["section", "group"]


def change_budget_cap(
    conn: sqlite3.Connection, month: str, kind: CapKind, entity_id: int, cap_cents: int | None, *, reset: bool = False
) -> None:
    # A missing override inherits the default, but an explicit null means "uncapped".
    table, key, categories = (
        ("month_section_caps", "section_id", "sections")
        if kind == "section"
        else ("month_group_caps", "group_id", "groups")
    )
    with db_transaction(conn):
        if not conn.execute(f"SELECT 1 FROM {categories} WHERE id=?", (entity_id,)).fetchone():
            raise ValueError("Budget category not found")
        if reset:
            conn.execute(f"DELETE FROM {table} WHERE month=? AND {key}=?", (month, entity_id))
        else:
            conn.execute(
                f"""INSERT INTO {table} (month, {key}, cap_cents) VALUES (?, ?, ?)
                    ON CONFLICT (month, {key}) DO UPDATE SET cap_cents=excluded.cap_cents""",
                (month, entity_id, cap_cents),
            )


def reset_month_goal(conn: sqlite3.Connection, month: str) -> MonthGoalOut:
    with db_transaction(conn):
        conn.execute("DELETE FROM month_goals WHERE month=?", (month,))
    return get_month_goal(conn, month)


def replace_month_budget(conn: sqlite3.Connection, month: str, *, copy_previous: bool) -> None:
    """Replace only the selected month's limits and goals, never actuals, bills or balances."""
    with db_transaction(conn):
        conn.execute("DELETE FROM month_goals WHERE month=?", (month,))
        prev = previous_month(month)
        if copy_previous:
            goal = get_month_goal(conn, prev)
            conn.execute(
                "INSERT INTO month_goals (month, spending_goal_cents, savings_target_cents, updated_at) VALUES (?, ?, ?, ?)",
                (month, goal.spending_goal_cents, goal.savings_target_cents, utc_now_iso()),
            )
        for table, key, category in (
            ("month_section_caps", "section_id", "sections"),
            ("month_group_caps", "group_id", "groups"),
        ):
            conn.execute(f"DELETE FROM {table} WHERE month=?", (month,))
            if copy_previous:
                conn.execute(
                    f"""INSERT INTO {table} (month, {key}, cap_cents)
                        SELECT ?, c.id, CASE WHEN prev.month IS NULL THEN c.monthly_cap_cents ELSE prev.cap_cents END
                        FROM {category} c LEFT JOIN {table} prev ON prev.{key}=c.id AND prev.month=?
                        WHERE c.archived_at IS NULL""",
                    (month, prev),
                )
