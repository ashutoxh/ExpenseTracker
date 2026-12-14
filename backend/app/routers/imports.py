from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.db.connection import open_connection
from app.schemas.models import (
    ImportBatchOut,
    ImportCommitRequest,
    ImportCommitResponse,
    ImportPreviewResponse,
)
from app.services.imports import (
    commit_statement_import,
    list_import_batches,
    preview_statement_import,
    undo_import_batch,
)

router = APIRouter(prefix="/api/imports", tags=["imports"])


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = open_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.post("/preview", response_model=ImportPreviewResponse)
def preview_import(
    file: UploadFile = File(...),
    account_id: int | None = Form(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> ImportPreviewResponse:
    try:
        return preview_statement_import(
            conn,
            raw_bytes=file.file.read(),
            file_name=file.filename or "upload",
            override_account_id=account_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(
            status_code=500, detail="Could not read the statement or local database. Try again."
        ) from exc


@router.post("/commit", response_model=ImportCommitResponse)
def commit_import(
    payload: ImportCommitRequest,
    conn: sqlite3.Connection = Depends(get_conn),
) -> ImportCommitResponse:
    try:
        return commit_statement_import(conn, preview_token=payload.preview_token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        raise HTTPException(
            status_code=500,
            detail="Could not save the import. Check local storage and backups before trying again.",
        ) from exc


@router.get("", response_model=list[ImportBatchOut])
def get_import_history(
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[ImportBatchOut]:
    return list_import_batches(conn)


@router.post("/{batch_id}/undo", response_model=ImportBatchOut)
def undo_import(
    batch_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> ImportBatchOut:
    try:
        return undo_import_batch(conn, batch_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        raise HTTPException(
            status_code=500, detail="Undo failed. Check local storage and backups before trying again."
        ) from exc
