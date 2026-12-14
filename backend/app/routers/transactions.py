from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.db.connection import open_connection
from app.schemas.models import (
    BulkUpdateIn,
    ManualTransactionCreateIn,
    PaybackResultOut,
    RecordPaybackIn,
    ResolveDuplicateIn,
    ResolveTemplateMergeIn,
    SimilarPreviewOut,
    SplitReplaceIn,
    TransactionLineOut,
    TransactionUpdateIn,
)
from app.services.transactions import (
    bulk_update_transactions,
    create_manual_transaction,
    delete_manual_transaction,
    export_lines_csv,
    list_transaction_lines,
    preview_similar_for_transaction,
    record_lent_payback,
    replace_splits,
    resolve_manual_template_merge,
    resolve_possible_duplicate,
    update_transaction,
)

router = APIRouter(prefix="/api", tags=["transactions"])


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = open_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/transactions", response_model=list[TransactionLineOut])
def list_transactions(
    month: str | None = Query(default=None),
    account_id: int | None = Query(default=None),
    section_id: int | None = Query(default=None),
    group_id: int | None = Query(default=None),
    merchant_id: int | None = Query(default=None),
    tag_id: int | None = Query(default=None),
    kind: str | None = Query(default=None),
    import_batch_id: int | None = Query(default=None),
    search: str | None = Query(default=None),
    min_abs_cents: int | None = Query(default=None),
    max_abs_cents: int | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    date_basis: Literal["transaction", "posted"] = Query(default="transaction"),
    lent_status: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[TransactionLineOut]:
    return list_transaction_lines(
        conn,
        view_mode="lines",
        month=month,
        account_id=account_id,
        section_id=section_id,
        group_id=group_id,
        merchant_id=merchant_id,
        tag_id=tag_id,
        kind=kind,
        import_batch_id=import_batch_id,
        search=search,
        min_abs_cents=min_abs_cents,
        max_abs_cents=max_abs_cents,
        date_from=date_from,
        date_to=date_to,
        date_basis=date_basis,
        lent_status=lent_status,
    )


@router.post("/transactions", response_model=TransactionLineOut)
def post_manual_transaction(
    payload: ManualTransactionCreateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> TransactionLineOut:
    try:
        return create_manual_transaction(conn, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/transactions/export.csv")
def export_transactions_csv(
    month: str | None = Query(default=None),
    import_batch_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    section_id: int | None = Query(default=None),
    group_id: int | None = Query(default=None),
    merchant_id: int | None = Query(default=None),
    tag_id: int | None = Query(default=None),
    kind: str | None = Query(default=None),
    search: str | None = Query(default=None),
    min_abs_cents: int | None = Query(default=None),
    max_abs_cents: int | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    date_basis: Literal["transaction", "posted"] = Query(default="transaction"),
    lent_status: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> Response:
    lines = list_transaction_lines(
        conn,
        view_mode="lines",
        month=month,
        account_id=account_id,
        section_id=section_id,
        group_id=group_id,
        merchant_id=merchant_id,
        tag_id=tag_id,
        kind=kind,
        search=search,
        min_abs_cents=min_abs_cents,
        max_abs_cents=max_abs_cents,
        date_from=date_from,
        date_to=date_to,
        date_basis=date_basis,
        import_batch_id=import_batch_id,
        lent_status=lent_status,
    )
    csv_body = export_lines_csv(lines)
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="finance_export.csv"'},
    )


@router.get("/inbox/count")
def inbox_count(conn: sqlite3.Connection = Depends(get_conn)) -> int:
    return int(
        conn.execute(
            """SELECT COUNT(*) FROM transactions
               WHERE (needs_review = 1 OR resolution_status = 'pending_duplicate')
                 AND resolution_status != 'superseded'"""
        ).fetchone()[0]
    )


@router.get("/inbox", response_model=list[TransactionLineOut])
def list_inbox(
    import_batch_id: int | None = Query(default=None),
    month: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[TransactionLineOut]:
    return list_transaction_lines(
        conn,
        view_mode="inbox",
        month=month,
        import_batch_id=import_batch_id,
    )


@router.get("/transactions/{txn_id}/similar-preview", response_model=SimilarPreviewOut)
def get_similar_preview(
    txn_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> SimilarPreviewOut:
    try:
        return preview_similar_for_transaction(conn, txn_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/transactions/{txn_id}", response_model=TransactionLineOut)
def patch_transaction(
    txn_id: int,
    payload: TransactionUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> TransactionLineOut:
    try:
        return update_transaction(conn, txn_id=txn_id, payload=payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/transactions/{txn_id}")
def delete_transaction_route(
    txn_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        delete_manual_transaction(conn, txn_id)
        return {"status": "deleted"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/transactions/{txn_id}/payback", response_model=PaybackResultOut)
def post_transaction_payback(
    txn_id: int,
    payload: RecordPaybackIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> PaybackResultOut:
    try:
        return record_lent_payback(conn, txn_id=txn_id, payload=payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/transactions/{txn_id}/splits", response_model=list[TransactionLineOut])
def put_transaction_splits(
    txn_id: int,
    payload: SplitReplaceIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[TransactionLineOut]:
    try:
        return replace_splits(
            conn,
            txn_id=txn_id,
            splits=payload.splits,
            mark_reviewed=payload.mark_reviewed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/transactions/bulk")
def bulk_update(
    payload: BulkUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, int]:
    try:
        count = bulk_update_transactions(conn, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"updated_count": count}


@router.post("/transactions/{txn_id}/resolve-duplicate")
def post_resolve_duplicate(
    txn_id: int,
    payload: ResolveDuplicateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        resolve_possible_duplicate(conn, txn_id=txn_id, payload=payload)
        return {"status": "ok"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/transactions/resolve-template-merge")
def post_resolve_template_merge(
    payload: ResolveTemplateMergeIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        resolve_manual_template_merge(conn, payload=payload)
        return {"status": "ok"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
