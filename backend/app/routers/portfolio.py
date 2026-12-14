import sqlite3
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.db.connection import db_transaction, utc_now_iso
from app.routers.taxonomy import get_conn
from app.schemas.portfolio import AccountCreate, AccountEdit, AccountInput, HoldingCreate, PortfolioOut, ValuationIn
from app.services.portfolio import portfolio

router = APIRouter(prefix="/api", tags=["balances"])


@router.get("/portfolio")
def get_portfolio(
    as_of: date = Query(default_factory=date.today), conn: sqlite3.Connection = Depends(get_conn)
) -> PortfolioOut:
    if not date(1900, 1, 1) <= as_of <= date.today():
        raise HTTPException(422, "Choose a date between 1900 and today")
    return portfolio(conn, as_of)


def validate_account(conn: sqlite3.Connection, data: AccountInput, institution: str, account_id: int = -1) -> None:
    if conn.execute(
        "SELECT 1 FROM accounts WHERE id != ? AND name = ? COLLATE NOCASE", (account_id, data.name)
    ).fetchone():
        raise HTTPException(409, "That account name is already in use")
    if (
        data.last_four
        and institution != "manual"
        and conn.execute(
            "SELECT 1 FROM accounts WHERE id != ? AND institution = ? AND last_four = ? AND is_active = 1",
            (account_id, institution, data.last_four),
        ).fetchone()
    ):
        raise HTTPException(409, "An active account at this institution already has those last four digits")


@router.post("/accounts")
def create_account(data: AccountCreate, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, int]:
    if data.institution != "manual" and data.account_type != (
        "checking" if data.institution == "chase_checking" else "credit_card"
    ):
        raise HTTPException(422, "The chosen statement format is incompatible with this account type")
    with db_transaction(conn):
        validate_account(conn, data, data.institution)
        account_id = conn.execute(
            """INSERT INTO accounts (name,institution,account_type,last_four,created_at,opening_date,opening_cents)
               VALUES (?,?,?,?,?,?,?)""",
            (
                data.name,
                data.institution,
                data.account_type,
                data.last_four,
                utc_now_iso(),
                data.opening_date.isoformat() if data.opening_date else None,
                data.opening_cents,
            ),
        ).lastrowid
        assert account_id is not None
    return {"id": account_id}


@router.put("/accounts/{account_id}")
def edit_account(account_id: int, data: AccountEdit, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, int]:
    with db_transaction(conn):
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Account not found")
        if (
            not data.is_active
            and not conn.execute("SELECT 1 FROM accounts WHERE id != ? AND is_active = 1", (account_id,)).fetchone()
        ):
            raise HTTPException(409, "Keep at least one account active")
        validate_account(conn, data, row["institution"], account_id)
        archived = None if data.is_active else row["archived_on"] or date.today().isoformat()
        conn.execute(
            """UPDATE accounts SET name=?,last_four=?,opening_date=?,opening_cents=?,is_active=?,archived_on=? WHERE id=?""",
            (
                data.name,
                data.last_four,
                data.opening_date.isoformat() if data.opening_date else None,
                data.opening_cents,
                data.is_active,
                archived,
                account_id,
            ),
        )
    return {"id": account_id}


@router.post("/holdings")
def create_holding(data: HoldingCreate, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, int]:
    with db_transaction(conn):
        if conn.execute("SELECT 1 FROM holdings WHERE name=?", (data.name,)).fetchone():
            raise HTTPException(409, "This name is in use. Select the item to update its value.")
        holding_id = conn.execute("INSERT INTO holdings (name,kind) VALUES (?,?)", (data.name, data.kind)).lastrowid
        assert holding_id is not None
        conn.execute("INSERT INTO valuations VALUES (?,?,?)", (holding_id, data.as_of.isoformat(), data.value_cents))
    return {"id": holding_id}


@router.put("/holdings/{holding_id}/values")
def record_value(holding_id: int, data: ValuationIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, int]:
    with db_transaction(conn):
        if not conn.execute("SELECT 1 FROM holdings WHERE id=?", (holding_id,)).fetchone():
            raise HTTPException(404, "Item not found")
        conn.execute(
            """INSERT INTO valuations VALUES (?,?,?)
                        ON CONFLICT(holding_id,as_of) DO UPDATE SET value_cents=excluded.value_cents""",
            (holding_id, data.as_of.isoformat(), data.value_cents),
        )
    return {"id": holding_id}
