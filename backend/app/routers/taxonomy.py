from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query

from app.db.connection import db_transaction, open_connection, utc_now_iso
from app.schemas.models import (
    AccountOut,
    GroupCreate,
    GroupOut,
    GroupUpdate,
    MerchantMergeRequest,
    MerchantOut,
    MerchantUpdate,
    SectionCreate,
    SectionOut,
    SectionUpdate,
    TagOut,
)
from app.services.template import (
    archive_group,
    archive_section,
    create_group,
    create_section,
    list_sections_with_groups,
    restore_group,
    restore_section,
    update_group,
    update_section,
)

router = APIRouter(prefix="/api", tags=["taxonomy"])


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = open_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(conn: sqlite3.Connection = Depends(get_conn)) -> list[AccountOut]:
    rows = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
    return [
        AccountOut(
            id=int(r["id"]),
            name=str(r["name"]),
            institution=str(r["institution"]),  # type: ignore[arg-type]
            account_type=str(r["account_type"]),  # type: ignore[arg-type]
            last_four=str(r["last_four"]) if r["last_four"] else None,
            is_active=bool(r["is_active"]),
        )
        for r in rows
    ]


@router.get("/sections", response_model=list[SectionOut])
def get_sections(
    include_archived: bool = Query(default=False),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[SectionOut]:
    return list_sections_with_groups(conn, include_archived=include_archived)


@router.post("/sections", response_model=SectionOut)
def post_section(
    payload: SectionCreate,
    conn: sqlite3.Connection = Depends(get_conn),
) -> SectionOut:
    try:
        return create_section(conn, payload)
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/sections/{section_id}", response_model=SectionOut)
def patch_section(
    section_id: int,
    payload: SectionUpdate,
    conn: sqlite3.Connection = Depends(get_conn),
) -> SectionOut:
    try:
        return update_section(conn, section_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=400, detail="A section with this name already exists") from exc


@router.delete("/sections/{section_id}")
def delete_section_route(
    section_id: int,
    from_month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        archive_section(conn, section_id, from_month=from_month)
        return {"status": "archived"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sections/{section_id}/restore", response_model=SectionOut)
def restore_section_route(
    section_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> SectionOut:
    try:
        return restore_section(conn, section_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/groups", response_model=GroupOut)
def post_group(
    payload: GroupCreate,
    conn: sqlite3.Connection = Depends(get_conn),
) -> GroupOut:
    try:
        return create_group(conn, payload)
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/groups/{group_id}", response_model=GroupOut)
def patch_group(
    group_id: int,
    payload: GroupUpdate,
    conn: sqlite3.Connection = Depends(get_conn),
) -> GroupOut:
    try:
        return update_group(conn, group_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=400, detail="A group with this name already exists in that section") from exc


@router.delete("/groups/{group_id}")
def delete_group_route(
    group_id: int,
    from_month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        archive_group(conn, group_id, from_month=from_month)
        return {"status": "archived"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/groups/{group_id}/restore", response_model=GroupOut)
def restore_group_route(
    group_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> GroupOut:
    try:
        return restore_group(conn, group_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/merchants", response_model=list[MerchantOut])
def list_merchants(conn: sqlite3.Connection = Depends(get_conn)) -> list[MerchantOut]:
    rows = conn.execute(
        """
        SELECT
            m.*,
            g.name AS default_group_name,
            COALESCE(SUM(CASE WHEN v.kind IN ('expense', 'refund', 'reimbursement') THEN -v.amount_cents ELSE 0 END), 0) AS spent_cents,
            COUNT(v.line_id) AS txn_count
        FROM merchants m
        LEFT JOIN groups g ON g.id = m.default_group_id
        LEFT JOIN v_lines v ON v.merchant_id = m.id
        GROUP BY m.id
        ORDER BY spent_cents DESC, m.canonical_name ASC
        """
    ).fetchall()
    alias_rows = conn.execute("SELECT merchant_id, pattern FROM merchant_aliases").fetchall()
    aliases_by_m: dict[int, list[str]] = {}
    for ar in alias_rows:
        aliases_by_m.setdefault(int(ar["merchant_id"]), []).append(str(ar["pattern"]))
    return [
        MerchantOut(
            id=int(r["id"]),
            canonical_name=str(r["canonical_name"]),
            default_group_id=int(r["default_group_id"]) if r["default_group_id"] is not None else None,
            default_group_name=str(r["default_group_name"]) if r["default_group_name"] else None,
            always_review=bool(r["always_review"]),
            aliases=aliases_by_m.get(int(r["id"]), []),
            all_time_spent_cents=int(r["spent_cents"]),
            txn_count=int(r["txn_count"]),
        )
        for r in rows
    ]


@router.patch("/merchants/{merchant_id}", response_model=MerchantOut)
def patch_merchant(
    merchant_id: int,
    payload: MerchantUpdate,
    conn: sqlite3.Connection = Depends(get_conn),
) -> MerchantOut:
    row = conn.execute("SELECT * FROM merchants WHERE id = ?", (merchant_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Merchant #{merchant_id} not found")

    new_name = payload.canonical_name.strip() if payload.canonical_name else str(row["canonical_name"])
    if payload.clear_default_group:
        new_dg = None
    elif payload.default_group_id is not None:
        new_dg = payload.default_group_id
    else:
        new_dg = row["default_group_id"]
    new_ar = int(payload.always_review) if payload.always_review is not None else int(row["always_review"])

    with db_transaction(conn):
        conn.execute(
            "UPDATE merchants SET canonical_name = ?, default_group_id = ?, always_review = ? WHERE id = ?",
            (new_name, new_dg, new_ar, merchant_id),
        )
    for m in list_merchants(conn):
        if m.id == merchant_id:
            return m
    raise HTTPException(status_code=404, detail="Updated merchant not found")


@router.post("/merchants/merge")
def merge_merchants(
    payload: MerchantMergeRequest,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    if payload.source_merchant_id == payload.target_merchant_id:
        raise HTTPException(status_code=400, detail="Source and target merchants must differ")
    src = conn.execute("SELECT * FROM merchants WHERE id = ?", (payload.source_merchant_id,)).fetchone()
    tgt = conn.execute("SELECT * FROM merchants WHERE id = ?", (payload.target_merchant_id,)).fetchone()
    if src is None or tgt is None:
        raise HTTPException(status_code=404, detail="Merchant not found")

    now = utc_now_iso()
    with db_transaction(conn):
        conn.execute(
            "UPDATE transactions SET merchant_id = ?, updated_at = ? WHERE merchant_id = ?",
            (payload.target_merchant_id, now, payload.source_merchant_id),
        )
        conn.execute(
            "UPDATE template_items SET match_merchant_id = ? WHERE match_merchant_id = ?",
            (payload.target_merchant_id, payload.source_merchant_id),
        )
        conn.execute(
            "UPDATE merchant_aliases SET merchant_id = ? WHERE merchant_id = ?",
            (payload.target_merchant_id, payload.source_merchant_id),
        )
        conn.execute(
            "INSERT OR IGNORE INTO merchant_aliases (merchant_id, pattern) VALUES (?, ?)",
            (payload.target_merchant_id, str(src["canonical_name"]).upper()),
        )
        conn.execute("DELETE FROM merchants WHERE id = ?", (payload.source_merchant_id,))
    return {"status": "merged"}


@router.get("/tags", response_model=list[TagOut])
def list_tags(conn: sqlite3.Connection = Depends(get_conn)) -> list[TagOut]:
    rows = conn.execute("SELECT id, name FROM tags ORDER BY name ASC").fetchall()
    return [TagOut(id=int(r["id"]), name=str(r["name"])) for r in rows]
