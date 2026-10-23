from __future__ import annotations

from pathlib import Path

import pytest

from fb2k_statistic.db.locking import acquire_database_lock
from fb2k_statistic.errors import LockError


def test_database_lock_is_exclusive(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"

    first = acquire_database_lock(url)
    assert first is not None
    try:
        with pytest.raises(LockError, match="already in use"):
            acquire_database_lock(url)
    finally:
        first.release()

    second = acquire_database_lock(url)
    assert second is not None
    second.release()


def test_non_sqlite_url_has_no_lock() -> None:
    assert acquire_database_lock("postgresql://localhost/example") is None
