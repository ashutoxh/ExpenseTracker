"""Posted balances, statement comparisons and as-of valuations in signed cents."""

import sqlite3
from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta

from app.schemas.portfolio import AccountBalance, HoldingOut, PortfolioOut, StatementCheck, ValuationIn, WorthPoint


class PostedActivity:
    def __init__(self) -> None:
        self.dates: list[str] = []
        self.credits = [0]
        self.debits = [0]

    def add(self, day: str, credit: int, debit: int) -> None:
        self.dates.append(day)
        self.credits.append(self.credits[-1] + credit)
        self.debits.append(self.debits[-1] + debit)

    def between(self, after: str, through: str) -> tuple[int, int]:
        start, end = bisect_right(self.dates, after), bisect_right(self.dates, through)
        return self.credits[end] - self.credits[start], self.debits[end] - self.debits[start]

    def balance(self, row: sqlite3.Row, through: str) -> int | None:
        if row["opening_date"] is None or row["opening_date"] > through:
            return None
        credits, debits = self.between(row["opening_date"], through)
        return int(row["opening_cents"]) + credits + debits


def compare_statement(account: sqlite3.Row, statement: sqlite3.Row, activity: PostedActivity) -> StatementCheck:
    # PDFs report card debt as positive. Convert to the same sign as posted ledger activity.
    sign = -1 if account["account_type"] == "credit_card" else 1
    opening = statement["beginning_balance_cents"]
    closing = statement["ending_balance_cents"]
    opening = int(opening) * sign if opening is not None else None
    closing = int(closing) * sign if closing is not None else None
    start = date.fromisoformat(statement["period_start"])
    end = statement["period_end"]
    credits, debits = activity.between((start - timedelta(days=1)).isoformat(), end)
    calculated = opening + credits + debits if opening is not None else None
    ledger = activity.balance(account, end)
    return StatementCheck(
        id=statement["id"],
        period_start=start,
        period_end=end,
        opening_cents=opening,
        closing_cents=closing,
        inflow_cents=credits,
        outflow_cents=debits,
        calculated_cents=calculated,
        difference_cents=closing - calculated if closing is not None and calculated is not None else None,
        ledger_difference_cents=closing - ledger if closing is not None and ledger is not None else None,
    )


def portfolio(conn: sqlite3.Connection, as_of: date) -> PortfolioOut:
    cutoff = as_of.isoformat()
    accounts = conn.execute("SELECT * FROM accounts ORDER BY is_active DESC, id").fetchall()
    postings: dict[int, PostedActivity] = defaultdict(PostedActivity)
    # Sum each parent once. v_lines also excludes proposed duplicates and displaced manual payments.
    for row in conn.execute(
        """
        WITH posted AS (SELECT account_id, post_date, transaction_id, SUM(amount_cents) AS amount
          FROM v_lines WHERE post_date <= ? GROUP BY account_id, post_date, transaction_id)
        SELECT account_id, post_date, SUM(MAX(amount,0)), SUM(MIN(amount,0))
        FROM posted GROUP BY account_id, post_date ORDER BY post_date
    """,
        (cutoff,),
    ):
        postings[row[0]].add(row[1], row[2], row[3])
    statements: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for row in conn.execute(
        "SELECT * FROM statements WHERE period_end <= ? ORDER BY period_end DESC, id DESC", (cutoff,)
    ):
        statements[row["account_id"]].append(row)
    balances = [
        AccountBalance.model_validate(
            {
                **dict(a),
                "balance_cents": postings[a["id"]].balance(a, cutoff),
                "statements": [compare_statement(a, s, postings[a["id"]]) for s in statements[a["id"]]],
            }
        )
        for a in accounts
    ]
    values: dict[int, list[ValuationIn]] = defaultdict(list)
    for row in conn.execute("SELECT * FROM valuations WHERE as_of <= ? ORDER BY as_of DESC", (cutoff,)):
        values[row["holding_id"]].append(ValuationIn.model_validate(dict(row)))
    holdings = [
        HoldingOut(id=h["id"], name=h["name"], kind=h["kind"], valuations=values[h["id"]])
        for h in conn.execute("SELECT * FROM holdings ORDER BY id")
        if values[h["id"]]
    ]

    def point(day: date) -> WorthPoint:
        bank = cards = assets = debts = 0
        missing: list[str] = []
        has_value = False
        for a in accounts:
            if a["archived_on"] and a["archived_on"] <= day.isoformat():
                continue
            amount = postings[a["id"]].balance(a, day.isoformat())
            if amount is None:
                missing.append(a["name"])
                continue
            has_value = True
            if a["account_type"] == "credit_card":
                cards -= amount
            else:
                bank += amount
        for h in holdings:
            value = next((v.value_cents for v in h.valuations if v.as_of <= day), None)
            if value is None:
                continue
            has_value = True
            if h.kind in ("loan", "debt"):
                debts += value
            else:
                assets += value
        return WorthPoint(
            as_of=day,
            bank_cents=bank,
            cards_cents=cards,
            assets_cents=assets,
            debts_cents=debts,
            net_cents=bank - cards + assets - debts if has_value else None,
            missing_accounts=missing,
        )

    history = [point(as_of)]
    for _ in range(11):
        history.append(point(history[-1].as_of.replace(day=1) - timedelta(days=1)))
    return PortfolioOut(accounts=balances, holdings=holdings, summary=history[0], history=history[::-1])
