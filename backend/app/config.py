from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_HOST = "127.0.0.1"
DEFAULT_APP_PORT = 8775


@dataclass(frozen=True)
class AppPaths:
    data_dir: Path
    db_path: Path
    imports_dir: Path
    backups_dir: Path
    pre_import_backups_dir: Path
    daily_backups_dir: Path
    monthly_backups_dir: Path


def get_app_port() -> int:
    raw = os.environ.get("FINANCE_PORT", str(DEFAULT_APP_PORT))
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_APP_PORT


def get_data_dir() -> Path:
    env_dir = os.environ.get("FINANCE_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / "Library" / "Application Support" / "FinanceDashboard").resolve()


def get_app_paths() -> AppPaths:
    data_dir = get_data_dir()
    backups_dir = data_dir / "backups"
    return AppPaths(
        data_dir=data_dir,
        db_path=data_dir / "finance.db",
        imports_dir=data_dir / "imports",
        backups_dir=backups_dir,
        pre_import_backups_dir=backups_dir / "pre_import",
        daily_backups_dir=backups_dir / "daily",
        monthly_backups_dir=backups_dir / "monthly",
    )


def ensure_data_dirs() -> AppPaths:
    paths = get_app_paths()
    for p in (
        paths.data_dir,
        paths.imports_dir,
        paths.backups_dir,
        paths.pre_import_backups_dir,
        paths.daily_backups_dir,
        paths.monthly_backups_dir,
    ):
        p.mkdir(parents=True, exist_ok=True)
    return paths
