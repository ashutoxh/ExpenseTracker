-- Versioned migration 001: Core schema, invariants, triggers, and v_lines view

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    institution TEXT NOT NULL CHECK (institution IN ('chase_card', 'chase_checking', 'discover')),
    account_type TEXT NOT NULL CHECK (account_type IN ('credit_card', 'checking')),
    last_four TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    file_name TEXT NOT NULL,
    file_format TEXT NOT NULL CHECK (file_format IN ('qfx', 'csv', 'pdf')),
    file_sha256 TEXT NOT NULL,
    stored_file_path TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    imported_count INTEGER NOT NULL CHECK (imported_count >= 0),
    duplicate_count INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
    skipped_zero_count INTEGER NOT NULL DEFAULT 0 CHECK (skipped_zero_count >= 0),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'undone')),
    created_at TEXT NOT NULL
);

-- Allow re-importing a file after its previous batch has been undone, while blocking active dupes
CREATE UNIQUE INDEX IF NOT EXISTS idx_import_batches_active_sha256
    ON import_batches(file_sha256)
    WHERE status = 'active';

CREATE TABLE IF NOT EXISTS statements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    import_batch_id INTEGER NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    statement_month TEXT NOT NULL CHECK (statement_month LIKE '____-__'),
    beginning_balance_cents INTEGER,
    ending_balance_cents INTEGER,
    payments_cents INTEGER,
    purchases_cents INTEGER,
    fees_cents INTEGER,
    interest_cents INTEGER,
    deposits_cents INTEGER,
    withdrawals_cents INTEGER,
    reconciled_status TEXT NOT NULL CHECK (reconciled_status IN ('reconciled', 'partial', 'unverified')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 100,
    is_system INTEGER NOT NULL DEFAULT 0 CHECK (is_system IN (0, 1)),
    monthly_cap_cents INTEGER CHECK (monthly_cap_cents IS NULL OR monthly_cap_cents > 0),
    archived_at TEXT
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    name TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 100,
    is_unsorted INTEGER NOT NULL DEFAULT 0 CHECK (is_unsorted IN (0, 1)),
    monthly_cap_cents INTEGER CHECK (monthly_cap_cents IS NULL OR monthly_cap_cents > 0),
    archived_at TEXT,
    UNIQUE (section_id, name)
);

CREATE TABLE IF NOT EXISTS merchants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL UNIQUE,
    default_group_id INTEGER REFERENCES groups(id),
    always_review INTEGER NOT NULL DEFAULT 0 CHECK (always_review IN (0, 1)),
    created_by_batch_id INTEGER REFERENCES import_batches(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merchant_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    merchant_id INTEGER NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    pattern TEXT NOT NULL UNIQUE,
    created_by_batch_id INTEGER REFERENCES import_batches(id)
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    import_batch_id INTEGER REFERENCES import_batches(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('import', 'manual')),
    source_format TEXT NOT NULL CHECK (source_format IN ('qfx', 'csv', 'pdf', 'manual')),

    -- Immutable raw provenance fields (protected by trg_txn_raw_immutable)
    raw_txn_date TEXT,
    raw_post_date TEXT NOT NULL,
    raw_description TEXT NOT NULL,
    raw_amount_cents INTEGER NOT NULL CHECK (raw_amount_cents != 0 AND typeof(raw_amount_cents) = 'integer'),
    raw_category TEXT,
    raw_type TEXT,
    fitid TEXT,
    fingerprint TEXT,
    fingerprint_version INTEGER NOT NULL DEFAULT 1,

    -- Active classification & accounting fields
    txn_date TEXT NOT NULL,
    post_date TEXT NOT NULL,
    effective_month TEXT NOT NULL CHECK (effective_month LIKE '____-__' AND length(effective_month) = 7),
    amount_cents INTEGER NOT NULL CHECK (amount_cents != 0 AND typeof(amount_cents) = 'integer'),
    kind TEXT NOT NULL CHECK (kind IN ('expense', 'income', 'transfer', 'refund', 'reimbursement', 'unclassified')),
    group_id INTEGER NOT NULL REFERENCES groups(id),
    merchant_id INTEGER REFERENCES merchants(id),
    is_split INTEGER NOT NULL DEFAULT 0 CHECK (is_split IN (0, 1)),
    split_version INTEGER NOT NULL DEFAULT 0,
    needs_review INTEGER NOT NULL DEFAULT 1 CHECK (needs_review IN (0, 1)),
    review_reason TEXT,
    suggested_group_id INTEGER REFERENCES groups(id),
    manual_group_lock INTEGER NOT NULL DEFAULT 0 CHECK (manual_group_lock IN (0, 1)),
    manual_kind_lock INTEGER NOT NULL DEFAULT 0 CHECK (manual_kind_lock IN (0, 1)),
    resolution_status TEXT NOT NULL DEFAULT 'active' CHECK (resolution_status IN ('active', 'pending_duplicate', 'superseded')),
    superseded_by_txn_id INTEGER REFERENCES transactions(id),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_txn_account_fitid
    ON transactions(account_id, fitid)
    WHERE fitid IS NOT NULL AND resolution_status != 'superseded';

CREATE UNIQUE INDEX IF NOT EXISTS idx_txn_account_fingerprint
    ON transactions(account_id, fingerprint)
    WHERE fingerprint IS NOT NULL AND resolution_status != 'superseded';

CREATE INDEX IF NOT EXISTS idx_txn_effective_month ON transactions(effective_month);
CREATE INDEX IF NOT EXISTS idx_txn_account_post_date ON transactions(account_id, post_date);
CREATE INDEX IF NOT EXISTS idx_txn_needs_review ON transactions(needs_review, resolution_status);
CREATE INDEX IF NOT EXISTS idx_txn_merchant ON transactions(merchant_id);

-- Enforce immutability of raw fields on transactions
CREATE TRIGGER IF NOT EXISTS trg_txn_raw_immutable
BEFORE UPDATE ON transactions
FOR EACH ROW
WHEN (
    OLD.raw_txn_date IS NOT NEW.raw_txn_date
    OR OLD.raw_post_date IS NOT NEW.raw_post_date
    OR OLD.raw_description IS NOT NEW.raw_description
    OR OLD.raw_amount_cents IS NOT NEW.raw_amount_cents
    OR OLD.raw_category IS NOT NEW.raw_category
    OR OLD.raw_type IS NOT NEW.raw_type
    OR OLD.fitid IS NOT NEW.fitid
    OR OLD.fingerprint IS NOT NEW.fingerprint
    OR OLD.fingerprint_version IS NOT NEW.fingerprint_version
)
BEGIN
    SELECT RAISE(ABORT, 'raw transaction fields, fitid, and fingerprint are immutable');
END;

CREATE TABLE IF NOT EXISTS splits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    amount_cents INTEGER NOT NULL CHECK (amount_cents != 0 AND typeof(amount_cents) = 'integer'),
    group_id INTEGER NOT NULL REFERENCES groups(id),
    kind TEXT NOT NULL CHECK (kind IN ('expense', 'income', 'transfer', 'refund', 'reimbursement', 'unclassified')),
    effective_month TEXT NOT NULL CHECK (effective_month LIKE '____-__' AND length(effective_month) = 7),
    note TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_splits_txn ON splits(transaction_id);

-- Enforce split count >= 2 and exact sum equality whenever a parent marks is_split=1 or bumps split_version
CREATE TRIGGER IF NOT EXISTS trg_splits_sum_check
AFTER UPDATE OF is_split, split_version ON transactions
FOR EACH ROW
WHEN NEW.is_split = 1
BEGIN
    SELECT CASE
        WHEN (SELECT COUNT(*) FROM splits WHERE transaction_id = NEW.id) < 2
        THEN RAISE(ABORT, 'split transaction must have at least 2 split lines')
        WHEN (SELECT COALESCE(SUM(amount_cents), 0) FROM splits WHERE transaction_id = NEW.id) != NEW.amount_cents
        THEN RAISE(ABORT, 'sum of splits.amount_cents must equal transactions.amount_cents')
    END;
END;

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS line_tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE,
    split_id INTEGER REFERENCES splits(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    CHECK ((transaction_id IS NOT NULL) != (split_id IS NOT NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_line_tags_txn
    ON line_tags(transaction_id, tag_id)
    WHERE transaction_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_line_tags_split
    ON line_tags(split_id, tag_id)
    WHERE split_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    conditions_json TEXT NOT NULL,
    actions_json TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 0 CHECK (hit_count >= 0),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS template_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    group_id INTEGER NOT NULL REFERENCES groups(id),
    expected_amount_cents INTEGER NOT NULL CHECK (expected_amount_cents > 0 AND typeof(expected_amount_cents) = 'integer'),
    due_day INTEGER NOT NULL CHECK (due_day BETWEEN 1 AND 31),
    recurrence TEXT NOT NULL CHECK (recurrence IN ('monthly', 'one_time')),
    target_month TEXT CHECK (target_month IS NULL OR (target_month LIKE '____-__' AND length(target_month) = 7)),
    match_merchant_id INTEGER REFERENCES merchants(id),
    match_description_contains TEXT,
    amount_tolerance_cents INTEGER NOT NULL DEFAULT 500 CHECK (amount_tolerance_cents >= 0),
    date_window_days INTEGER NOT NULL DEFAULT 5 CHECK (date_window_days >= 0),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS template_month_skips (
    template_item_id INTEGER NOT NULL REFERENCES template_items(id) ON DELETE CASCADE,
    month TEXT NOT NULL CHECK (month LIKE '____-__' AND length(month) = 7),
    PRIMARY KEY (template_item_id, month)
);

CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link_type TEXT NOT NULL CHECK (
        link_type IN ('transfer_pair', 'refund_of', 'template_match', 'possible_duplicate', 'manual_template_merge')
    ),
    source_txn_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    target_txn_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE,
    template_item_id INTEGER REFERENCES template_items(id) ON DELETE CASCADE,
    target_month TEXT CHECK (target_month IS NULL OR (target_month LIKE '____-__' AND length(target_month) = 7)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'pending', 'dismissed')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_links_source ON links(source_txn_id, link_type);
CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_txn_id, link_type);
CREATE INDEX IF NOT EXISTS idx_links_template ON links(template_item_id, target_month);

CREATE TABLE IF NOT EXISTS month_goals (
    month TEXT PRIMARY KEY CHECK (month = 'default' OR (month LIKE '____-__' AND length(month) = 7)),
    spending_goal_cents INTEGER CHECK (spending_goal_cents IS NULL OR spending_goal_cents > 0),
    savings_target_cents INTEGER CHECK (savings_target_cents IS NULL OR savings_target_cents >= 0),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS radar_dismissals (
    merchant_id INTEGER NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    cadence TEXT NOT NULL CHECK (cadence IN ('weekly', 'monthly', 'yearly')),
    dismissed_at TEXT NOT NULL,
    PRIMARY KEY (merchant_id, cadence)
);

-- Single source of truth for every spending/income/refund/reimbursement calculation
CREATE VIEW IF NOT EXISTS v_lines AS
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
    t.note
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
    CASE WHEN s.note != '' THEN s.note ELSE t.note END AS note
FROM splits s
JOIN transactions t ON t.id = s.transaction_id
JOIN groups g ON g.id = s.group_id
WHERE t.is_split = 1
  AND t.resolution_status = 'active';
