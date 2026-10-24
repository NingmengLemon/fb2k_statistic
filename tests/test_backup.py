from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.backup import backup_database
from fb2k_statistic.db.models import Track
from fb2k_statistic.errors import BackupError


def test_backup_copies_rows_and_verifies(
    db_path: Path, database_url: str, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        session.add(Track(id="a" * 32, title="Song", artists="A"))
        session.commit()

    result = backup_database(database_url, now=datetime(2026, 1, 1, 12, 0, 0))

    assert result.path.is_file()
    assert result.path.parent.name == "backups"
    assert result.retained == 1
    with sqlite3.connect(str(result.path)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("select count(*) from tracks").fetchone()[0] == 1
        assert connection.execute("select version from schema_version").fetchone()[0] == 5


def test_retention_keeps_the_newest_backups(
    database_url: str, session_factory: sessionmaker[Session]
) -> None:
    for hour in (10, 11, 12):
        backup_database(database_url, keep=2, now=datetime(2026, 1, 1, hour, 0, 0))

    directory = Path(database_url.removeprefix("sqlite:///")).parent / "backups"
    backups = sorted(directory.glob("*.db"))
    assert len(backups) == 2
    assert backups[0].name.endswith("T110000.db")
    assert backups[1].name.endswith("T120000.db")


def test_backup_refuses_a_missing_database(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="does not exist"):
        backup_database(f"sqlite:///{tmp_path / 'missing.db'}")


def test_backup_refuses_a_non_file_database() -> None:
    with pytest.raises(BackupError, match="file-backed"):
        backup_database("sqlite:///:memory:")


def test_backup_requires_retention_of_at_least_one(database_url: str, engine: Engine) -> None:
    with pytest.raises(BackupError, match="at least 1"):
        backup_database(database_url, keep=0)


def test_failed_copy_removes_the_partial_backup(
    database_url: str,
    db_path: Path,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fb2k_statistic.db import backup as backup_module

    def fail(source: Path, target: Path) -> None:
        target.write_bytes(b"partial")
        raise sqlite3.Error("disk full")

    monkeypatch.setattr(backup_module, "_copy_database", fail)

    with pytest.raises(BackupError, match="backup failed"):
        backup_database(database_url, now=datetime(2026, 1, 1, 12, 0, 0))

    assert list((db_path.parent / "backups").glob("*.db")) == []
