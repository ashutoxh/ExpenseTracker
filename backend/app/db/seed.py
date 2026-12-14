from __future__ import annotations

import json
import sqlite3

from app.db.connection import db_transaction, utc_now_iso

BASELINE_ACCOUNTS: list[tuple[str, str, str, str | None]] = [
    ("Chase Amazon Prime", "chase_card", "credit_card", None),
    ("Chase Checking", "chase_checking", "checking", None),
    ("Discover", "discover", "credit_card", None),
    ("Cash / Manual", "manual", "cash", None),
]

# Permanent starter sections and groups (no fake transactions, zero stubs)
BASELINE_SECTIONS_AND_GROUPS: list[tuple[str, int, int, list[tuple[str, int, int]]]] = [
    ("System", 0, 1, [("Unsorted", 0, 1)]),
    ("Housing", 10, 0, [("Rent", 10, 0), ("Household & Maintenance", 20, 0)]),
    (
        "Utilities",
        20,
        0,
        [
            ("Electricity", 10, 0),
            ("Gas", 20, 0),
            ("Water & Trash", 30, 0),
            ("Internet", 40, 0),
            ("Mobile Phone", 50, 0),
        ],
    ),
    ("Loans & Debt", 30, 0, [("Student Loan", 10, 0)]),
    (
        "Food",
        40,
        0,
        [("Groceries", 10, 0), ("Restaurants", 20, 0), ("Food Delivery", 30, 0), ("Coffee", 40, 0)],
    ),
    ("Transport", 50, 0, [("Transit", 10, 0), ("Rideshare", 20, 0), ("Travel", 30, 0)]),
    ("Subscriptions", 60, 0, [("Streaming & Cloud", 10, 0), ("Memberships", 20, 0)]),
    ("Luxury & Shopping", 70, 0, [("Shopping", 10, 0), ("Health & Pharmacy", 20, 0)]),
    (
        "Income",
        80,
        1,
        [("Payroll", 10, 0), ("Interest", 20, 0), ("Rewards", 30, 0)],
    ),
]


def ensure_baseline_seed(conn: sqlite3.Connection) -> None:
    """Install starter data once. Renames, moves and removals are permanent."""
    now = utc_now_iso()
    with db_transaction(conn):
        if conn.execute("SELECT 1 FROM groups LIMIT 1").fetchone():
            if not conn.execute("SELECT 1 FROM groups WHERE is_unsorted = 1").fetchone():
                raise RuntimeError("Missing the system Unsorted group")
            # Version 001 could not store cash accounts. Add the required
            # manual account after upgrading, without matching editable names.
            if not conn.execute("SELECT 1 FROM accounts WHERE institution = 'manual'").fetchone():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO accounts (name, institution, account_type, is_active, created_at)
                    VALUES ('Cash / Manual', 'manual', 'cash', 1, ?)
                    """,
                    (now,),
                )
            return

        for name, institution, account_type, last_four in BASELINE_ACCOUNTS:
            conn.execute(
                """
                INSERT OR IGNORE INTO accounts (name, institution, account_type, last_four, is_active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (name, institution, account_type, last_four, now),
            )

        group_ids: dict[str, int] = {}
        for sec_name, sec_order, is_system, groups_list in BASELINE_SECTIONS_AND_GROUPS:
            conn.execute(
                """
                INSERT OR IGNORE INTO sections (name, sort_order, is_system)
                VALUES (?, ?, ?)
                """,
                (sec_name, sec_order, is_system),
            )
            sec_row = conn.execute("SELECT id FROM sections WHERE name = ?", (sec_name,)).fetchone()
            assert sec_row is not None
            sec_id = int(sec_row["id"])

            for grp_name, grp_order, is_unsorted in groups_list:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO groups (section_id, name, sort_order, is_unsorted)
                    VALUES (?, ?, ?, ?)
                    """,
                    (sec_id, grp_name, grp_order, is_unsorted),
                )
                grp_row = conn.execute(
                    "SELECT id FROM groups WHERE section_id = ? AND name = ?",
                    (sec_id, grp_name),
                ).fetchone()
                assert grp_row is not None
                group_ids[grp_name] = int(grp_row["id"])

        # Core canonical merchants (Amazon always_review=1; Uber Eats vs Uber; DoorDash)
        core_merchants: list[tuple[str, str | None, int, list[str]]] = [
            ("Amazon", None, 1, ["AMAZON.COM", "AMZN MKTP", "AMAZON PRIME", "AMAZON MKTPL"]),
            ("Uber Eats", "Food Delivery", 0, ["UBER *EATS", "UBEREATS"]),
            ("Uber", "Rideshare", 0, ["UBER *TRIP", "UBER TRIP"]),
            ("DoorDash", "Food Delivery", 0, ["DOORDASH", "DD *DOORDASH"]),
        ]
        for canonical_name, default_group_name, always_review, aliases in core_merchants:
            default_group_id = group_ids[default_group_name] if default_group_name else None
            conn.execute(
                """
                INSERT OR IGNORE INTO merchants (canonical_name, default_group_id, always_review, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (canonical_name, default_group_id, always_review, now),
            )
            m_row = conn.execute(
                "SELECT id FROM merchants WHERE canonical_name = ?",
                (canonical_name,),
            ).fetchone()
            assert m_row is not None
            m_id = int(m_row["id"])
            for pattern in aliases:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO merchant_aliases (merchant_id, pattern)
                    VALUES (?, ?)
                    """,
                    (m_id, pattern),
                )

        # Seed default starter rule for card cashback / statement credits if rules table is empty
        existing_rules = conn.execute("SELECT COUNT(*) AS cnt FROM rules").fetchone()
        if existing_rules is not None and int(existing_rules["cnt"]) == 0:
            rewards_gid = group_ids["Rewards"]
            starter_rules = [
                (
                    "Card Cashback & Statement Credits",
                    10,
                    {"description_contains": "AUTOMATIC STATEMENT CREDIT", "direction": "inflow"},
                    {"kind": "income", "group_id": rewards_gid},
                ),
            ]
            for r_name, prio, conds, acts in starter_rules:
                conn.execute(
                    """
                    INSERT INTO rules (name, priority, is_enabled, conditions_json, actions_json, created_at)
                    VALUES (?, ?, 1, ?, ?, ?)
                    """,
                    (r_name, prio, json.dumps(conds), json.dumps(acts), now),
                )
