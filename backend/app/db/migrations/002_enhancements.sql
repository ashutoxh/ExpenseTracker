-- Versioned migration 002: Manual/Cash accounts, history-safe template ranges,
-- lent/expecting-back tracking, and reimbursement links.

PRAGMA foreign_keys = OFF;

BEGIN TRANSACTION;

-- 1. Rebuild accounts to allow ('manual', 'cash') alongside existing bank accounts
CREATE TABLE accounts_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    institution TEXT NOT NULL CHECK (institution IN ('chase_card', 'chase_checking', 'discover', 'manual')),
    account_type TEXT NOT NULL CHECK (account_type IN ('credit_card', 'checking', 'cash')),
    last_four TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL
);

INSERT INTO accounts_new (id, name, institution, account_type, last_four, is_active, created_at)
SELECT id, name, institution, account_type, last_four, is_active, created_at FROM accounts;

DROP TABLE accounts;
ALTER TABLE accounts_new RENAME TO accounts;

-- 2. Rebuild links to include 'reimbursement_of' link type
CREATE TABLE links_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link_type TEXT NOT NULL CHECK (
        link_type IN (
            'transfer_pair',
            'refund_of',
            'template_match',
            'possible_duplicate',
            'manual_template_merge',
            'reimbursement_of'
        )
    ),
    source_txn_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    target_txn_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE,
    template_item_id INTEGER REFERENCES template_items(id) ON DELETE CASCADE,
    target_month TEXT CHECK (target_month IS NULL OR (target_month LIKE '____-__' AND length(target_month) = 7)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'pending', 'dismissed')),
    created_at TEXT NOT NULL
);

INSERT INTO links_new (id, link_type, source_txn_id, target_txn_id, template_item_id, target_month, status, created_at)
SELECT id, link_type, source_txn_id, target_txn_id, template_item_id, target_month, status, created_at FROM links;

DROP TABLE links;
ALTER TABLE links_new RENAME TO links;

CREATE INDEX IF NOT EXISTS idx_links_source ON links(source_txn_id, link_type);
CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_txn_id, link_type);
CREATE INDEX IF NOT EXISTS idx_links_template ON links(template_item_id, target_month);

-- 3. Add temporal effective range columns to template_items
ALTER TABLE template_items ADD COLUMN effective_from_month TEXT NOT NULL DEFAULT '0000-00';
ALTER TABLE template_items ADD COLUMN effective_to_month TEXT;

-- 4. Add lent / expecting-back tracking columns to transactions
ALTER TABLE transactions ADD COLUMN lent_to TEXT;
ALTER TABLE transactions ADD COLUMN lent_amount_cents INTEGER CHECK (lent_amount_cents IS NULL OR lent_amount_cents > 0);
ALTER TABLE transactions ADD COLUMN lent_settled_cents INTEGER NOT NULL DEFAULT 0 CHECK (lent_settled_cents >= 0);

CREATE INDEX IF NOT EXISTS idx_txn_lent ON transactions(lent_to) WHERE lent_amount_cents IS NOT NULL;

-- 5. Recreate v_lines view with lent tracking fields
DROP VIEW IF EXISTS v_lines;

CREATE VIEW v_lines AS
SELECT
    't:' || t.id AS line_id,
    t.id AS transaction_id,
    NULL AS split_id,
    t.account_id,
    t.import_batch_id,
    t.source,
    t.source_format,
    t.raw_description,
    t.txn_date,
    t.post_date,
    t.effective_month,
    t.amount_cents,
    t.kind,
    t.group_id,
    g.section_id,
    t.merchant_id,
    t.needs_review,
    t.manual_group_lock,
    t.manual_kind_lock,
    t.note,
    t.lent_to,
    t.lent_amount_cents,
    t.lent_settled_cents
FROM transactions t
JOIN groups g ON g.id = t.group_id
WHERE t.is_split = 0
  AND t.resolution_status = 'active'

UNION ALL

SELECT
    's:' || s.id AS line_id,
    s.transaction_id,
    s.id AS split_id,
    t.account_id,
    t.import_batch_id,
    t.source,
    t.source_format,
    t.raw_description,
    t.txn_date,
    t.post_date,
    s.effective_month,
    s.amount_cents,
    s.kind,
    s.group_id,
    g.section_id,
    t.merchant_id,
    t.needs_review,
    1 AS manual_group_lock,
    1 AS manual_kind_lock,
    CASE WHEN s.note != '' THEN s.note ELSE t.note END AS note,
    t.lent_to,
    t.lent_amount_cents,
    t.lent_settled_cents
FROM splits s
JOIN transactions t ON t.id = s.transaction_id
JOIN groups g ON g.id = s.group_id
WHERE t.is_split = 1
  AND t.resolution_status = 'active';

COMMIT;

PRAGMA foreign_keys = ON;
