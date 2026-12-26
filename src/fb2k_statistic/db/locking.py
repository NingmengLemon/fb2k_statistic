"""Exclusive access to a local database.

SQLite serializes writes, but two collectors on the same beefweb stream would
double-record and race while creating track identities. A file lock makes the
second instance fail fast instead.
"""

from __future__ import annotations

from pathlib import Path

from filelock import FileLock, Timeout

from fb2k_statistic.db.engine import DatabaseTarget, lock_path_for_url
from fb2k_statistic.errors import LockError


class DatabaseLock:
    """A non-blocking exclusive lock next to the SQLite database."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = FileLock(str(path), timeout=0)

    def acquire(self) -> DatabaseLock:
        try:
            self._lock.acquire()
        except Timeout as exc:
            raise LockError(
                f"database is already in use by another collector: {self.path}"
            ) from exc
        return self

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> DatabaseLock:
        return self.acquire()

    def __exit__(self, *_: object) -> None:
        self.release()


def acquire_database_lock(database: DatabaseTarget) -> DatabaseLock | None:
    """Lock the SQLite database, or return ``None`` for non-file databases."""
    lock_path = lock_path_for_url(database)
    if lock_path is None:
        return None
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    return DatabaseLock(lock_path).acquire()
