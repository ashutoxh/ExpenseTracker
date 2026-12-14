"""Ledger and review regressions using only the isolated database from conftest."""

from __future__ import annotations

from contextlib import closing

from fastapi.testclient import TestClient

from app.db.connection import open_connection, verify_db_integrity


def _entry(client: TestClient, name: str, amount: int, **fields: object) -> int:
    result = client.post(
        "/api/transactions", json={"txn_date": "2026-05-04", "description": name, "amount_cents": amount, **fields}
    )
    assert result.is_success, result.text
    return int(result.json()["transaction_id"])


def _group(name: str) -> int:
    with closing(open_connection()) as conn:
        return int(conn.execute("SELECT id FROM groups WHERE name = ?", (name,)).fetchone()[0])


def test_edit_split_keeps_per_line_fields_and_reports_parent_amount(client: TestClient) -> None:
    txn = _entry(client, "Shared cart", 10001, tags=["shared"])
    first = {"amount_cents": -5000, "group_id": _group("Travel"), "note": "Ticket", "effective_month": "2026-04"}
    second = {
        "amount_cents": -5001,
        "group_id": _group("Shopping"),
        "note": "Bag",
        "tags": ["gear"],
        "kind": "transfer",
    }
    url = f"/api/transactions/{txn}/splits"
    response = client.put(url, json={"splits": [first, second]})
    assert response.is_success, response.text
    rows = client.get("/api/transactions?month=2026-04&kind=spending").json()
    assert len(rows) == 1 and rows[0]["amount_cents"] == -5000 and rows[0]["parent_amount_cents"] == -10001
    splits = rows[0]["splits"]
    assert [r["tags"][0]["name"] for r in splits] == ["shared", "gear"]
    first_edit = {**first, "id": splits[0]["id"], "amount_cents": -4050}
    second_edit = {**second, "id": splits[1]["id"], "amount_cents": -5951}
    second_edit.pop("tags")
    result = client.put(url, json={"splits": [first_edit, second_edit]})
    assert result.is_success, result.text
    revised = result.json()[0]["splits"]
    assert [(s["kind"], s["effective_month"], s["note"], s["tags"][0]["name"]) for s in revised] == [
        ("expense", "2026-04", "Ticket", "shared"),
        ("transfer", "2026-05", "Bag", "gear"),
    ]
    assert client.patch(f"/api/transactions/{txn}", json={"effective_month": "2026-06"}).status_code == 400
    assert (
        client.post("/api/transactions/bulk", json={"transaction_ids": [txn], "mark_reviewed": True}).status_code == 400
    )
    assert "Ticket" in client.get("/api/transactions/export.csv?kind=spending").text
    with closing(open_connection()) as conn:
        verify_db_integrity(conn)


def test_bulk_tags_are_atomic_and_review_requires_a_kind(client: TestClient) -> None:
    txn = _entry(client, "Deposit", 2300, kind="income")
    with closing(open_connection()) as conn, conn:
        conn.execute(
            "UPDATE transactions SET kind='unclassified', manual_kind_lock=0,manual_group_lock=0,needs_review=1 WHERE id=?",
            (txn,),
        )
    path = f"/api/transactions/{txn}"
    assert client.patch(path, json={"note": "Check source"}).json()["needs_review"]
    assert client.patch(path, json={"group_id": _group("Travel"), "needs_review": False}).status_code == 400
    bulk = "/api/transactions/bulk"
    assert (
        client.post(bulk, json={"transaction_ids": [txn], "mark_reviewed": True, "add_tags": ["rollback"]}).status_code
        == 400
    )
    assert not client.get("/api/tags").json()
    result = client.post(bulk, json={"transaction_ids": [txn, txn], "add_tags": ["deposit"]})
    assert result.is_success and result.json()["updated_count"] == 1
    assert len(client.get("/api/inbox").json()) == 1
    assert client.patch(path, json={"kind": "income", "needs_review": False}).is_success
    assert not client.get("/api/inbox").json()
    with closing(open_connection()) as conn:
        assert not conn.execute("SELECT manual_group_lock FROM transactions WHERE id=?", (txn,)).fetchone()[0]


def test_review_cannot_skip_pending_match(client: TestClient) -> None:
    manual = _entry(client, "Manual rent", 124500)
    incoming = _entry(client, "Checking rent", 124500)
    with closing(open_connection()) as conn, conn:
        conn.execute("UPDATE transactions SET manual_group_lock=0, needs_review=1 WHERE id=?", (incoming,))
        conn.execute(
            """INSERT INTO links(link_type,source_txn_id,target_txn_id,status,created_at)
            VALUES('manual_template_merge',?,?,'pending','2026-05-04')""",
            (incoming, manual),
        )
    row = client.get("/api/inbox").json()[0]
    assert row["links"][0]["target_description"] == "Manual rent"
    assert row["links"][0]["target_amount_cents"] == -124500
    assert client.patch(f"/api/transactions/{incoming}", json={"needs_review": False}).status_code == 400
    assert (
        client.post("/api/transactions/bulk", json={"transaction_ids": [incoming], "mark_reviewed": True}).status_code
        == 400
    )
    assert (
        client.post(f"/api/transactions/{manual}/resolve-duplicate", json={"action": "discard_incoming"}).status_code
        == 400
    )
    assert client.get("/api/transactions").json()[0]["transaction_id"] == manual
    assert len(client.get("/api/transactions").json()) == 1
    assert (
        client.post(
            "/api/rules/dry-run",
            json={"description_contains": "Checking rent", "actions": {"group_id": _group("Rent")}},
        ).json()["total_matches"]
        == 0
    )


def test_action_preview_respects_field_locks_and_skips_no_ops(client: TestClient) -> None:
    ids = [_entry(client, f"Test bus {i}", 350) for i in range(3)]
    with closing(open_connection()) as conn, conn:
        conn.execute("UPDATE transactions SET manual_group_lock=0 WHERE id=?", (ids[0],))
        conn.execute("UPDATE transactions SET manual_kind_lock=0 WHERE id=?", (ids[1],))
    conditions = {"description_contains": "Test bus"}
    actions = {"group_id": _group("Transit"), "kind": "transfer"}
    payload = {**conditions, "actions": actions}
    preview = client.post("/api/rules/dry-run", json=payload).json()
    assert preview["total_matches"] == 3
    assert preview["would_update_count"] == 2
    assert {r["transaction_id"] for r in preview["matches"] if r["would_update"]} == set(ids[:2])
    rule = client.post(
        "/api/rules", json={"name": "Transit", "conditions": conditions, "actions": actions, "apply_now": True}
    ).json()
    assert rule["hit_count"] == 2
    assert client.post("/api/rules/dry-run", json=payload).json()["would_update_count"] == 0
    assert client.post(f"/api/rules/{rule['id']}/apply").json()["updated_count"] == 0
    results = {line["transaction_id"]: line for line in client.get("/api/transactions").json()}
    assert results[ids[0]]["kind"] == "expense" and results[ids[0]]["group_name"] == "Transit"
    assert results[ids[1]]["kind"] == "transfer" and results[ids[1]]["group_name"] != "Transit"
    assert (
        client.post(
            "/api/rules/dry-run", json={"amount_min_cents": 20, "amount_max_cents": 3, "actions": actions}
        ).status_code
        == 400
    )


def test_paybacks_require_a_compatible_inflow_and_active_manual_account(client: TestClient) -> None:
    txn = _entry(client, "Shared dinner", 8000, lent_to="Friend", lent_amount_cents=2200)
    over = _entry(client, "Excess credit", 2300, kind="income")
    refund = _entry(client, "Refund", 1600, kind="refund")
    split = _entry(client, "Split inflow", 1700, kind="income")
    part = {"group_id": _group("Travel"), "amount_cents": 850, "kind": "income"}
    assert client.put(f"/api/transactions/{split}/splits", json={"splits": [part, part]}).is_success
    path = f"/api/transactions/{txn}/payback"
    for candidate in (over, refund, split):
        assert client.post(path, json={"existing_txn_id": candidate}).status_code == 400
    payment = _entry(client, "Repayment", 1000, kind="income")
    result = client.post(path, json={"existing_txn_id": payment})
    assert result.json()["lent_transaction"]["lent_remaining_cents"] == 1200
    assert client.post(path, json={"existing_txn_id": payment}).status_code == 400
    assert client.delete(f"/api/transactions/{txn}").status_code == 400
    assert client.patch(f"/api/transactions/{txn}", json={"clear_lent": True}).status_code == 400
    with closing(open_connection()) as conn, conn:
        account = conn.execute("SELECT id FROM accounts LIMIT 1").fetchone()[0]
        conn.execute("UPDATE accounts SET is_active=0 WHERE id=?", (account,))
    assert client.post(path, json={"account_id": account, "amount_cents": 500}).status_code == 400
    assert (
        client.post(
            "/api/transactions",
            json={"account_id": account, "description": "Archived", "txn_date": "2026-05-04", "amount_cents": 500},
        ).status_code
        == 400
    )


def test_posted_date_and_filtered_csv_match(client: TestClient) -> None:
    txn = _entry(client, "Later posting", 1550)
    _entry(client, "Excluded income", 1550, kind="income")
    with closing(open_connection()) as conn, conn:
        conn.execute("UPDATE transactions SET post_date='2026-05-07' WHERE id=?", (txn,))
    query = "?date_from=2026-05-07&date_to=2026-05-07&kind=spending"
    assert not client.get("/api/transactions" + query).json()
    query += "&date_basis=posted"
    assert [r["transaction_id"] for r in client.get("/api/transactions" + query).json()] == [txn]
    csv = client.get("/api/transactions/export.csv" + query).text
    assert "Later posting" in csv and "Excluded income" not in csv
