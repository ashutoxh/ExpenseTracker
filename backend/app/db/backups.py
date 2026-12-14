from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from app.config import ensure_data_dirs, get_app_paths
from app.db.connection import (
    apply_migrations,
    database_write_lock,
    needs_migration,
    open_connection,
    verify_db_integrity,
)
from app.db.seed import ensure_baseline_seed

BackupBucket = Literal["pre_import", "daily", "monthly"]

RETENTION_LIMITS: dict[BackupBucket, int] = {
    "pre_import": 20,
    "daily": 30,
    "monthly": 12,
}


def _bucket_dir(bucket: BackupBucket) -> Path:
    paths = ensure_data_dirs()
    if bucket == "pre_import":
        return paths.pre_import_backups_dir
    if bucket == "daily":
        return paths.daily_backups_dir
    return paths.monthly_backups_dir


def _prune_bucket(bucket_dir: Path, keep: int, *, preserve: Path | None = None) -> None:
    files = sorted(bucket_dir.glob("[!.]*.db"), key=lambda p: p.name, reverse=True)
    if preserve in files:
        files.remove(preserve)
        keep -= 1
    for old_file in files[keep:]:
        old_file.unlink(missing_ok=True)


def _read_backup(path: Path) -> sqlite3.Connection:
    # A missing source must fail closed, never create an empty SQLite database.
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _verify_snapshot(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("SQLite integrity check failed")
    needs_migration(conn)  # Reject empty, incomplete and newer migration histories.
    verify_db_integrity(conn)
    if not conn.execute("SELECT 1 FROM groups WHERE is_unsorted = 1").fetchone():
        raise RuntimeError("The selected database is missing the system Unsorted group")


def create_sqlite_backup(
    bucket: BackupBucket,
    *,
    label: str | None = None,
    now: datetime | None = None,
) -> Path | None:
    """Create a consistent SQLite backup using sqlite3.Connection.backup()."""
    with database_write_lock:
        return _create_backup(bucket, label=label, now=now)


def _create_backup(bucket: BackupBucket, *, label: str | None, now: datetime | None) -> Path | None:
    paths = get_app_paths()
    if not paths.db_path.exists():
        return None

    current = now or datetime.now(UTC)
    target_dir = _bucket_dir(bucket)

    if bucket == "daily":
        filename = f"daily-{current.strftime('%Y-%m-%d')}.db"
        dest = target_dir / filename
        if dest.exists():
            return dest
    elif bucket == "monthly":
        filename = f"monthly-{current.strftime('%Y-%m')}.db"
        dest = target_dir / filename
        if dest.exists():
            return dest
    else:
        stamp = current.strftime("%Y%m%dT%H%M%S_%fZ")
        suffix = f"-{label}" if label else ""
        filename = f"{stamp}{suffix}.db"
        dest = target_dir / filename

    tmp_dest = target_dir / f".tmp-{filename}"
    try:
        with (
            closing(sqlite3.connect(f"{paths.db_path.as_uri()}?mode=ro", uri=True, timeout=10.0)) as src_conn,
            closing(sqlite3.connect(tmp_dest)) as dst_conn,
        ):
            src_conn.backup(dst_conn)
        with closing(_read_backup(tmp_dest)) as snapshot:
            _verify_snapshot(snapshot)
        tmp_dest.replace(dest)
    finally:
        tmp_dest.unlink(missing_ok=True)
    _prune_bucket(
        target_dir, RETENTION_LIMITS[bucket], preserve=dest if label in ("pre-restore", "pre-migration") else None
    )
    return dest


def ensure_scheduled_backups(now: datetime | None = None) -> tuple[Path | None, Path | None]:
    """Create daily and monthly backups on launch if not yet created for the current day/month."""
    daily = create_sqlite_backup("daily", now=now)
    monthly = create_sqlite_backup("monthly", now=now)
    return daily, monthly


def list_backups() -> list[dict[str, str | int]]:
    """List all retained backups across buckets, newest first."""
    items: list[dict[str, str | int]] = []
    for bucket in ("pre_import", "daily", "monthly"):
        bdir = _bucket_dir(bucket)
        for p in sorted(bdir.glob("[!.]*.db"), key=lambda x: x.stat().st_mtime, reverse=True):
            stat = p.stat()
            items.append(
                {
                    "id": f"{bucket}/{p.name}",
                    "bucket": bucket,
                    "file_name": p.name,
                    "size_bytes": int(stat.st_size),
                    "created_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).replace(microsecond=0).isoformat(),
                }
            )
    items.sort(key=lambda r: str(r["created_at"]), reverse=True)
    return items


def resolve_backup_path(backup_id: str) -> Path:
    if "/" not in backup_id:
        raise ValueError("Invalid backup identifier")
    bucket, filename = backup_id.split("/", 1)
    if bucket not in RETENTION_LIMITS:
        raise ValueError(f"Unknown backup bucket: {bucket}")
    if (
        "/" in filename
        or "\\" in filename
        or ".." in filename
        or filename.startswith(".")
        or not filename.endswith(".db")
    ):
        raise ValueError("Invalid backup filename")
    path = _bucket_dir(bucket) / filename  # type: ignore[arg-type]
    if not path.is_file() or path.is_symlink():
        raise FileNotFoundError(f"Backup not found: {backup_id}")
    return path


def _prepare_snapshot(path: Path, staged: sqlite3.Connection) -> None:
    staged.row_factory = sqlite3.Row
    with closing(_read_backup(path)) as source:
        source.backup(staged)
    _verify_snapshot(staged)
    if needs_migration(staged):
        apply_migrations(staged)
        ensure_baseline_seed(staged)
        _verify_snapshot(staged)
    # SQLite's integrity check accepts a valid DB with a missing table. Compare
    # required tables, views and columns against a fresh copy of this version.
    with closing(sqlite3.connect(":memory:")) as reference:
        apply_migrations(reference)
        for (name,) in reference.execute(
            "SELECT name FROM sqlite_schema WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
        ):
            required = {c[0] for c in reference.execute("SELECT name FROM pragma_table_info(?)", (name,))}
            actual = {c[0] for c in staged.execute("SELECT name FROM pragma_table_info(?)", (name,))}
            if not required <= actual:
                raise RuntimeError(f"The selected backup has incomplete data for {name}. Choose another backup.")


def _install_snapshot(staged: sqlite3.Connection, live: sqlite3.Connection, recovery: Path) -> None:
    try:
        staged.backup(live)
        _verify_snapshot(live)
    except Exception as exc:
        try:
            with closing(_read_backup(recovery)) as original:
                original.backup(live)
            _verify_snapshot(live)
        except Exception as rollback_error:
            raise RuntimeError(
                f"Recovery failed. The original database is saved in {recovery.name}."
            ) from rollback_error
        raise RuntimeError("The database update failed. Your original data has been restored.") from exc


def _recovery_copy(label: str) -> Path:
    saved = create_sqlite_backup("pre_import", label=label)
    if saved is None:
        raise RuntimeError("Cannot proceed without a recovery copy")
    return saved


def upgrade_database(live: sqlite3.Connection) -> None:
    """Verify a recovery copy before running pending migrations on a separate database."""
    with database_write_lock, closing(sqlite3.connect(":memory:")) as staged:
        recovery = _recovery_copy("pre-migration")
        _prepare_snapshot(recovery, staged)
        _install_snapshot(staged, live, recovery)


def restore_sqlite_backup(backup_path: Path) -> Path:
    """Stage before retention can prune the selected backup, then swap using SQLite."""
    from app.services.imports import clear_import_previews

    try:
        with database_write_lock, closing(sqlite3.connect(":memory:")) as staged:
            _prepare_snapshot(backup_path, staged)
            recovery = _recovery_copy("pre-restore")
            with closing(open_connection()) as live:
                _install_snapshot(staged, live, recovery)
            clear_import_previews()
            return recovery
    except (sqlite3.Error, OSError) as exc:
        raise RuntimeError("Could not read or verify the database. Choose a different backup.") from exc
