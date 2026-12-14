from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

from app.config import ensure_data_dirs, get_app_paths

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# The app runs in a single process. Keep a restore or import and its recovery
# copy together even when two local tabs make requests on different threads.
database_write_lock = RLock()


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def open_connection(db_path: Path | None = None) -> sqlite3.Connection:
    if db_path is None:
        paths = ensure_data_dirs()
        db_path = paths.db_path
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def get_db() -> Generator[sqlite3.Connection, None, None]:
    conn = open_connection()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def db_transaction(conn: sqlite3.Connection) -> Generator[sqlite3.Connection, None, None]:
    """Execute statements inside an explicit IMMEDIATE SQLite transaction."""
    with database_write_lock:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def needs_migration(conn: sqlite3.Connection) -> bool:
    """Accept only a known, contiguous history when opening a saved ledger."""
    versions = [p.stem for p in sorted(MIGRATIONS_DIR.glob("*.sql"))]
    applied = [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    if not applied or applied != versions[: len(applied)]:
        raise RuntimeError("Unrecognized Expense Tracker database version. Check the selected backup and app version.")
    return len(applied) != len(versions)


def apply_migrations(conn: sqlite3.Connection) -> list[str]:
    """Apply pending *.sql migrations in lexical version order."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )
    conn.commit()

    applied_rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    already_applied = {str(r["version"]) for r in applied_rows}

    applied_now: list[str] = []
    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for sql_file in migration_files:
        version = sql_file.stem
        if version in already_applied:
            continue
        sql = sql_file.read_text(encoding="utf-8")
        conn.executescript(sql)
        # Re-assert pragmas because executescript resets some connection states
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (version, utc_now_iso()),
        )
        conn.commit()
        applied_now.append(version)
    return applied_now


def verify_db_integrity(conn: sqlite3.Connection) -> None:
    """Verify split sums and structural invariants on startup and in tests."""
    fk_issues = conn.execute("PRAGMA foreign_key_check;").fetchall()
    if fk_issues:
        raise RuntimeError(f"SQLite foreign key integrity violation: {len(fk_issues)} rows")

    bad_splits = conn.execute(
        """
        SELECT
            t.id,
            t.amount_cents AS parent_cents,
            COALESCE(SUM(s.amount_cents), 0) AS split_sum_cents,
            COUNT(s.id) AS split_count
        FROM transactions t
        LEFT JOIN splits s ON s.transaction_id = t.id
        WHERE t.is_split = 1
        GROUP BY t.id
        HAVING split_count < 2 OR split_sum_cents != parent_cents
        """
    ).fetchall()
    if bad_splits:
        details = ", ".join(
            f"txn={r['id']} parent={r['parent_cents']} sum={r['split_sum_cents']} count={r['split_count']}"
            for r in bad_splits
        )
        raise RuntimeError(f"Split sum integrity check failed: {details}")

    orphan_splits = conn.execute(
        """
        SELECT s.id, s.transaction_id
        FROM splits s
        JOIN transactions t ON t.id = s.transaction_id
        WHERE t.is_split = 0
        """
    ).fetchall()
    if orphan_splits:
        raise RuntimeError(f"Orphan split rows found on non-split transactions: {len(orphan_splits)} rows")


def initialize_database() -> None:
    """Initialize directories, run migrations, seed baseline data, and verify integrity."""
    from app.db.backups import upgrade_database
    from app.db.seed import ensure_baseline_seed

    ensure_data_dirs()
    paths = get_app_paths()
    existing = paths.db_path.is_file() and paths.db_path.stat().st_size > 0
    conn = open_connection(paths.db_path)
    try:
        if existing:
            if needs_migration(conn):
                upgrade_database(conn)
        else:
            apply_migrations(conn)
        ensure_baseline_seed(conn)
        verify_db_integrity(conn)
    finally:
        conn.close()
