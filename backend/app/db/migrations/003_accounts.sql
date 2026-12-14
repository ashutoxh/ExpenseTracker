-- Opening balances are end-of-day snapshots. A missing baseline is unknown, never zero.
PRAGMA foreign_keys = OFF;
BEGIN TRANSACTION;
CREATE TABLE accounts_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    institution TEXT NOT NULL CHECK (institution IN ('chase_card', 'chase_checking', 'discover', 'manual')),
    account_type TEXT NOT NULL CHECK (account_type IN ('credit_card', 'checking', 'cash', 'savings')),
    last_four TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    opening_date TEXT,
    opening_cents INTEGER,
    archived_on TEXT,
    CHECK ((opening_date IS NULL) = (opening_cents IS NULL))
);
INSERT INTO accounts_new (id, name, institution, account_type, last_four, is_active, created_at, archived_on)
SELECT id, name, institution, account_type, last_four, is_active, created_at,
       CASE WHEN is_active = 0 THEN date('now', 'localtime') END FROM accounts;
DROP TABLE accounts;
ALTER TABLE accounts_new RENAME TO accounts;

CREATE TABLE holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL CHECK (kind IN ('investment', 'property', 'vehicle', 'asset', 'loan', 'debt'))
);
CREATE TABLE valuations (
    holding_id INTEGER NOT NULL REFERENCES holdings(id),
    as_of TEXT NOT NULL,
    value_cents INTEGER NOT NULL CHECK (value_cents >= 0 AND typeof(value_cents) = 'integer'),
    PRIMARY KEY (holding_id, as_of)
);
COMMIT;
PRAGMA foreign_keys = ON;
