"""Consistent SQLite backups through the online backup API."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from fb2k_statistic.db.engine import DatabaseTarget, sqlite_path_from_url
from fb2k_statistic.errors import BackupError
from fb2k_statistic.utils.time import utcnow

logger = logging.getLogger(__name__)

_BACKUP_SUFFIX = ".db"


@dataclass(frozen=True, slots=True)
class BackupResult:
    path: Path
    size_bytes: int
    retained: int

    def to_dict(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "retained": self.retained,
        }


def backup_database(
    database: DatabaseTarget,
    *,
    keep: int = 7,
    now: datetime | None = None,
) -> BackupResult:
    """Copy the database with SQLite's backup API and verify the copy."""
    source = sqlite_path_from_url(database)
    if source is None:
        raise BackupError("backups require a file-backed SQLite database")
    if not source.is_file():
        raise BackupError(f"database does not exist: {source}")
    if keep < 1:
        raise BackupError("keep must be at least 1")

    directory = source.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    target = _target_path(directory, source.stem, now or utcnow())

    try:
        _copy_database(source, target)
    except (sqlite3.Error, OSError) as exc:
        target.unlink(missing_ok=True)
        raise BackupError(f"backup failed: {exc}") from exc

    _verify(target)
    retained = _prune(directory, source.stem, keep)
    return BackupResult(path=target, size_bytes=target.stat().st_size, retained=retained)


def _copy_database(source: Path, target: Path) -> None:
    source_connection = None
    target_connection = None
    try:
        source_connection = sqlite3.connect(str(source), timeout=5.0)
        target_connection = sqlite3.connect(str(target))
        source_connection.backup(target_connection)
    finally:
        if target_connection is not None:
            target_connection.close()
        if source_connection is not None:
            source_connection.close()


def _target_path(directory: Path, stem: str, now: datetime) -> Path:
    stamp = now.strftime("%Y%m%dT%H%M%S")
    candidate = directory / f"{stem}-{stamp}{_BACKUP_SUFFIX}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}-{stamp}-{counter}{_BACKUP_SUFFIX}"
        counter += 1
    return candidate


def _verify(path: Path) -> None:
    connection = sqlite3.connect(str(path))
    try:
        row = connection.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error as exc:
        raise BackupError(f"backup verification failed: {exc}") from exc
    finally:
        connection.close()
    if row is None or row[0] != "ok":
        path.unlink(missing_ok=True)
        raise BackupError(f"backup verification failed: {row[0] if row else 'no result'}")
    check = sqlite3.connect(str(path))
    try:
        tables = {
            name for (name,) in check.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        check.close()
    if "tracks" not in tables:
        path.unlink(missing_ok=True)
        raise BackupError("backup does not contain the tracks table")


def _prune(directory: Path, stem: str, keep: int) -> int:
    candidates = sorted(directory.glob(f"{stem}-*{_BACKUP_SUFFIX}"))
    for stale in candidates[:-keep]:
        try:
            stale.unlink()
        except OSError:
            logger.warning("could not remove old backup %s", stale)
    return min(len(candidates), keep)
