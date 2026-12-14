"""Account and net worth regression tests using only the temporary fixture ledger."""

from contextlib import closing
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db.connection import open_connection
from app.schemas.portfolio import AccountBalance, PortfolioOut
from app.services.portfolio import portfolio


def snapshot(client: TestClient, day: str | None = None) -> PortfolioOut:
    result = client.get("/api/portfolio", params={"as_of": day} if day else {})
    assert result.is_success, result.text
    return PortfolioOut.model_validate(result.json())


def account_at(data: PortfolioOut, account_id: int) -> AccountBalance:
    return next(a for a in data.accounts if a.id == account_id)


def add_account(client: TestClient, name: str, kind: str, starting: int) -> int:
    response = client.post(
        "/api/accounts",
        json={"name": name, "account_type": kind, "opening_date": "2024-01-31", "opening_cents": starting},
    )
    assert response.is_success, response.text
    return int(response.json()["id"])


def seed_activity(lines: list[tuple[int, str, int, str, str]]) -> None:
    # Place every charge in a different budget month from its posting date.
    with closing(open_connection()) as conn, conn:
        conn.executemany(
            """INSERT INTO transactions
               (account_id, post_date, amount_cents, kind, resolution_status, raw_post_date, raw_amount_cents,
                txn_date, effective_month, raw_description, source, source_format, group_id, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?, '2024-01-29','2024-04','Fixture','manual','manual',
                       (SELECT MIN(id) FROM groups), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
            [(*line, line[1], line[2]) for line in lines],
        )


def test_balances_use_posting_after_opening_close_and_count_transfers(client: TestClient) -> None:
    bank = add_account(client, "Checking fixture", "checking", 100_000)
    card = add_account(client, "Card fixture", "credit_card", -25_000)
    seed_activity(
        [
            (bank, "2024-01-30", 1_000, "income", "active"),
            (bank, "2024-01-31", -900, "expense", "active"),
            (bank, "2024-02-01", -10_000, "transfer", "active"),
            (card, "2024-02-01", 10_000, "transfer", "active"),
            (card, "2024-02-02", -1_200, "expense", "active"),
            (card, "2024-02-02", -1_200, "expense", "pending_duplicate"),
            (card, "2024-02-02", -1_200, "expense", "superseded"),
            (bank, "2024-02-03", 20_000, "income", "active"),
        ]
    )
    before = snapshot(client, "2024-01-30")
    assert account_at(before, bank).balance_cents is None
    assert before.summary.net_cents is None
    opening = snapshot(client, "2024-01-31")
    assert account_at(opening, bank).balance_cents == 100_000
    assert opening.summary.net_cents == 75_000
    posted = snapshot(client, "2024-02-01")
    assert posted.summary.bank_cents == 90_000
    assert posted.summary.cards_cents == 15_000
    assert posted.summary.net_cents == opening.summary.net_cents
    assert account_at(posted, card).balance_cents == -15_000
    with closing(open_connection()) as conn:
        feb = portfolio(conn, date(2024, 2, 2))
        assert feb.summary.net_cents == 73_800
        assert portfolio(conn, date(2024, 2, 3)).summary.net_cents == 93_800


def test_card_statement_includes_both_endpoints_and_compares_signed_balances(client: TestClient) -> None:
    card = add_account(client, "Test card", "credit_card", -20_000)
    seed_activity(
        [
            (card, "2024-01-31", -400, "expense", "active"),
            (card, "2024-02-01", -5_000, "expense", "active"),
            (card, "2024-02-29", 7_000, "transfer", "active"),
            (card, "2024-03-01", 1_000, "refund", "active"),
        ]
    )
    with closing(open_connection()) as conn, conn:
        # A split line belongs to another budget month. It still posts once, on the parent date.
        parent = conn.execute("SELECT id FROM transactions WHERE post_date='2024-02-01'").fetchone()["id"]
        conn.executemany(
            """INSERT INTO splits (transaction_id, amount_cents, effective_month, kind, group_id)
               VALUES (?,?,?,'expense',(SELECT MIN(id) FROM groups))""",
            [(parent, -3_000, "2024-02"), (parent, -2_000, "2024-03")],
        )
        conn.execute("UPDATE transactions SET is_split=1 WHERE id=?", (parent,))
        batch = conn.execute(
            """INSERT INTO import_batches (account_id, file_name, file_format, file_sha256, stored_file_path,
               row_count, imported_count, created_at) VALUES (?, 'fixture.pdf','pdf','fixture','fixture',2,2,CURRENT_TIMESTAMP)""",
            (card,),
        ).lastrowid
        conn.execute(
            """INSERT INTO statements (account_id, import_batch_id, period_start, period_end, statement_month,
               beginning_balance_cents, ending_balance_cents, reconciled_status, created_at)
               VALUES (?,?,'2024-02-01','2024-02-29','2024-02',21000,19500,'partial',CURRENT_TIMESTAMP)""",
            (card, batch),
        )
    assert not account_at(snapshot(client, "2024-02-28"), card).statements
    entry = account_at(snapshot(client, "2024-03-01"), card)
    assert entry.balance_cents == -17_000
    (check,) = entry.statements
    assert (check.opening_cents, check.closing_cents) == (-21_000, -19_500)
    assert (check.inflow_cents, check.outflow_cents) == (7_000, -5_000)
    assert check.calculated_cents == -19_000
    assert check.difference_cents == -500
    assert check.ledger_difference_cents == -1_500


def test_missing_balances_are_distinct_from_known_zero(client: TestClient) -> None:
    initial = snapshot(client)
    assert initial.accounts
    assert initial.summary.net_cents is None
    assert set(initial.summary.missing_accounts) == {a.name for a in initial.accounts}
    first = initial.accounts[0]
    seed_activity([(first.id, "2024-02-01", -900, "expense", "active")])
    assert account_at(snapshot(client), first.id).balance_cents is None
    known = add_account(client, "Empty savings", "savings", 0)
    after = snapshot(client, "2024-02-29")
    assert account_at(after, known).balance_cents == 0
    assert after.summary.net_cents == 0
    assert after.summary.missing_accounts == initial.summary.missing_accounts


def test_holdings_history_uses_latest_known_value_and_upserts_same_day(client: TestClient) -> None:
    asset = {"kind": "investment", "name": "Brokerage", "value_cents": 50_000, "as_of": "2024-01-20"}
    account = client.post("/api/holdings", json=asset)
    assert account.is_success
    path = f"/api/holdings/{account.json()['id']}/values"
    assert client.post("/api/holdings", json={**asset, "name": " brokerage "}).status_code == 409
    assert client.post(
        "/api/holdings", json={"name": "Loan", "kind": "loan", "value_cents": 8_000, "as_of": "2024-02-29"}
    ).is_success
    for day, value in [("2024-04-01", 75_000), ("2024-02-02", 60_000), ("2024-02-02", 61_000)]:
        assert client.put(path, json={"as_of": day, "value_cents": value}).is_success
    assert snapshot(client, "2024-01-19").holdings == []
    data = snapshot(client, "2024-03-15")
    assert [v.value_cents for v in data.holdings[0].valuations] == [61_000, 50_000]
    assert len(data.history) == 12 and data.history[-1] == data.summary
    assert [(p.as_of.isoformat(), p.net_cents) for p in data.history[-4:]] == [
        ("2023-12-31", None),
        ("2024-01-31", 50_000),
        ("2024-02-29", 53_000),
        ("2024-03-15", 53_000),
    ]
    assert (data.summary.assets_cents, data.summary.debts_cents) == (61_000, 8_000)
    assert snapshot(client, "2024-04-01").summary.net_cents == 67_000


def test_archiving_excludes_account_from_today_and_preserves_prior_balance(client: TestClient) -> None:
    savings = add_account(client, "Savings fixture", "savings", 42_000)
    payload = {"name": "Rainy day", "is_active": False, "opening_cents": 42_000, "opening_date": "2024-01-31"}
    assert client.put(f"/api/accounts/{savings}", json=payload).is_success
    now = snapshot(client)
    archived = account_at(now, savings)
    assert not archived.is_active and archived.archived_on == date.today()
    assert now.summary.net_cents is None and "Rainy day" not in now.summary.missing_accounts
    assert snapshot(client, (date.today() - timedelta(days=1)).isoformat()).summary.net_cents == 42_000
    assert client.put(f"/api/accounts/{savings}", json={**payload, "is_active": True}).is_success
    reopened = snapshot(client)
    assert reopened.summary.net_cents == 42_000 and account_at(reopened, savings).archived_on is None
    for account in now.accounts:
        if account.id != savings:
            assert client.put(f"/api/accounts/{account.id}", json={"name": account.name, "is_active": False}).is_success
    assert client.put(f"/api/accounts/{savings}", json=payload).status_code == 409
    assert account_at(snapshot(client), savings).is_active


def test_invalid_accounts_valuations_and_dates_rejected(client: TestClient) -> None:
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    account = {"account_type": "checking", "name": "Fixture", "institution": "chase_checking", "last_four": "0077"}
    for change in [
        {"name": "  "},
        {"account_type": "cash"},
        {"last_four": "007x"},
        {"opening_cents": 0},
        {"opening_date": "2024-01-31"},
        {"opening_date": tomorrow, "opening_cents": 12},
        {"opening_date": "2024-02-30", "opening_cents": 15},
    ]:
        assert client.post("/api/accounts", json={**account, **change}).status_code == 422
    assert client.post("/api/accounts", json=account).is_success
    assert client.post("/api/accounts", json={**account, "name": "Other"}).status_code == 409
    assert client.post("/api/accounts", json={**account, "name": " fixture ", "last_four": "1234"}).status_code == 409
    assert client.put("/api/accounts/99999", json={"name": "Missing", "is_active": True}).status_code == 404
    value = {"as_of": "2024-02-29", "value_cents": 0}
    assert client.put("/api/holdings/99999/values", json=value).status_code == 404
    for change in [{"kind": "cash"}, {"value_cents": -1}, {"as_of": tomorrow}]:
        assert (
            client.post("/api/holdings", json={"name": "Invalid", "kind": "debt", **value, **change}).status_code == 422
        )
    for day in ["1899-12-31", "2024-02-30", tomorrow]:
        assert client.get("/api/portfolio", params={"as_of": day}).status_code == 422


@pytest.mark.parametrize(
    ("day", "cents"),
    [("1899-12-31", 100), ("2024-01-01", True), ("2024-01-01", False), ("2024-01-01", 1.5)],
)
def test_baselines_require_supported_dates_and_integer_cents(client: TestClient, day: str, cents: int | float) -> None:
    account = {"name": "Invalid account", "account_type": "cash", "opening_date": day, "opening_cents": cents}
    holding = {"name": "Invalid asset", "kind": "property", "as_of": day, "value_cents": cents}
    assert client.post("/api/accounts", json=account).status_code == 422
    assert client.post("/api/holdings", json=holding).status_code == 422
