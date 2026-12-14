from __future__ import annotations

import os
import tempfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.connection import initialize_database
from app.main import create_app


def assert_temp_data_dir() -> Path:
    raw = os.environ.get("FINANCE_DATA_DIR")
    if not raw:
        raise RuntimeError("Tests refuse to run without FINANCE_DATA_DIR set to a temporary folder")
    resolved = Path(raw).expanduser().resolve()
    tmp_root = Path(tempfile.gettempdir()).resolve()
    # Allow /tmp or macOS /var/folders/... temp roots
    valid_roots = {tmp_root, Path("/tmp").resolve(), Path("/private/tmp").resolve()}
    if not any(resolved == r or r in resolved.parents for r in valid_roots):
        raise RuntimeError(f"Refusing to run tests against non-temp FINANCE_DATA_DIR={resolved}")
    return resolved


def pytest_sessionstart(session: pytest.Session) -> None:
    _ = session
    assert_temp_data_dir()


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    # Enforce guard on caller environment if FINANCE_DATA_DIR was supplied externally,
    # and always isolate each test in its own fresh temp directory under tmp_path.
    if "FINANCE_DATA_DIR" in os.environ:
        assert_temp_data_dir()
    test_dir = tmp_path / "finance_data"
    test_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("FINANCE_DATA_DIR", str(test_dir))
    assert_temp_data_dir()
    initialize_database()
    yield test_dir


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    app = create_app()
    with TestClient(
        app,
        base_url="http://127.0.0.1:8775",
        headers={"Origin": "http://127.0.0.1:8775"},
    ) as tc:
        yield tc
