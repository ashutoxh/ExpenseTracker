-- Keep category defaults on the original records. A row with a null cap
-- explicitly removes the default for just this month.
PRAGMA foreign_keys = OFF;
BEGIN TRANSACTION;

CREATE TABLE month_group_caps (
    month TEXT NOT NULL,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    cap_cents INTEGER CHECK (cap_cents IS NULL OR cap_cents > 0),
    PRIMARY KEY (month, group_id)
);

CREATE TABLE month_section_caps (
    month TEXT NOT NULL,
    section_id INTEGER NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
    cap_cents INTEGER CHECK (cap_cents IS NULL OR cap_cents > 0),
    PRIMARY KEY (month, section_id)
);

-- anchor_date retains the weekday / anniversary of the original schedule
-- across changes of amount, skipped months and resumptions.
CREATE TABLE template_items_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    group_id INTEGER NOT NULL REFERENCES groups(id),
    expected_amount_cents INTEGER NOT NULL CHECK (expected_amount_cents > 0 AND typeof(expected_amount_cents) = 'integer'),
    due_day INTEGER NOT NULL CHECK (due_day BETWEEN 1 AND 31),
    recurrence TEXT NOT NULL CHECK (recurrence IN ('monthly', 'weekly', 'yearly', 'one_time')),
    target_month TEXT CHECK (target_month IS NULL OR (target_month LIKE '____-__' AND length(target_month) = 7)),
    match_merchant_id INTEGER REFERENCES merchants(id),
    match_description_contains TEXT,
    amount_tolerance_cents INTEGER NOT NULL DEFAULT 500 CHECK (amount_tolerance_cents >= 0),
    date_window_days INTEGER NOT NULL DEFAULT 5 CHECK (date_window_days >= 0),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    effective_from_month TEXT NOT NULL DEFAULT '0000-00',
    effective_to_month TEXT,
    anchor_date TEXT
);
INSERT INTO template_items_new SELECT *, NULL FROM template_items;
DROP TABLE template_items;
ALTER TABLE template_items_new RENAME TO template_items;

ALTER TABLE links ADD COLUMN occurrence_date TEXT;
UPDATE links
SET occurrence_date = target_month || '-' || printf('%02d', min(
    (SELECT due_day FROM template_items WHERE id = links.template_item_id),
    CAST(strftime('%d', date(target_month || '-01', '+1 month', '-1 day')) AS INTEGER)
))
WHERE link_type IN ('template_match', 'manual_template_merge') AND target_month IS NOT NULL;
CREATE INDEX idx_links_occurrence ON links(template_item_id, occurrence_date, status);

CREATE TABLE template_skips (
    template_item_id INTEGER NOT NULL REFERENCES template_items(id) ON DELETE CASCADE,
    occurrence_date TEXT NOT NULL,
    PRIMARY KEY (template_item_id, occurrence_date)
);
INSERT INTO template_skips
SELECT s.template_item_id, s.month || '-' || printf('%02d', min(
    t.due_day,
    CAST(strftime('%d', date(s.month || '-01', '+1 month', '-1 day')) AS INTEGER)
))
FROM template_month_skips s JOIN template_items t ON t.id = s.template_item_id;
DROP TABLE template_month_skips;

-- A manual payment already counts. Leave the incoming row visible to
-- review but out of all ledgers until the user resolves the pending link.
UPDATE transactions SET needs_review = 1
WHERE id IN (
    SELECT source_txn_id FROM links WHERE link_type = 'manual_template_merge' AND status = 'pending'
);
DROP VIEW v_lines;
CREATE VIEW v_lines AS
WITH visible_transactions AS (
    SELECT * FROM transactions t
    WHERE resolution_status = 'active'
      AND NOT EXISTS (
          SELECT 1 FROM links l
          WHERE l.source_txn_id = t.id AND l.link_type = 'manual_template_merge' AND l.status = 'pending'
      )
)
SELECT 't:' || t.id AS line_id, t.id AS transaction_id, NULL AS split_id,
       t.account_id, t.import_batch_id, t.source, t.source_format, t.raw_description,
       t.txn_date, t.post_date, t.effective_month, t.amount_cents, t.kind, t.group_id,
       g.section_id, t.merchant_id, t.needs_review, t.manual_group_lock, t.manual_kind_lock,
       t.note, t.lent_to, t.lent_amount_cents, t.lent_settled_cents
FROM visible_transactions t JOIN groups g ON g.id = t.group_id
WHERE t.is_split = 0
UNION ALL
SELECT 's:' || s.id, s.transaction_id, s.id, t.account_id, t.import_batch_id,
       t.source, t.source_format, t.raw_description, t.txn_date, t.post_date,
       s.effective_month, s.amount_cents, s.kind, s.group_id, g.section_id,
       t.merchant_id, t.needs_review, 1, 1,
       CASE WHEN s.note != '' THEN s.note ELSE t.note END,
       t.lent_to, t.lent_amount_cents, t.lent_settled_cents
FROM splits s JOIN visible_transactions t ON t.id = s.transaction_id
JOIN groups g ON g.id = s.group_id
WHERE t.is_split = 1;

COMMIT;
PRAGMA foreign_keys = ON;
