"""Engine, session and filesystem path helpers."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

_SQLITE_PREFIX = "sqlite:///"


def create_db_engine(database_url: str) -> Engine:
    engine = create_engine(database_url)

    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _configure_sqlite(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            # Full fsync makes a committed checkpoint survive power loss, not
            # just a process kill. Writes happen at most every check point
            # interval, so the extra sync is cheap.
            cursor.execute("PRAGMA synchronous=FULL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def sqlite_path_from_url(database_url: str) -> Path | None:
    """Return the file behind a SQLite URL, or ``None`` for other databases."""
    if not database_url.startswith(_SQLITE_PREFIX):
        return None
    raw_path = database_url[len(_SQLITE_PREFIX) :]
    if not raw_path or raw_path == ":memory:":
        return None
    return Path(raw_path)


def lock_path_for_url(database_url: str) -> Path | None:
    database_path = sqlite_path_from_url(database_url)
    if database_path is None:
        return None
    return database_path.with_name(f"{database_path.name}.lock")


def stop_path_for_url(database_url: str) -> Path | None:
    database_path = sqlite_path_from_url(database_url)
    if database_path is None:
        return None
    return database_path.with_name(f"{database_path.name}.stop")


def heartbeat_path_for_url(database_url: str) -> Path | None:
    database_path = sqlite_path_from_url(database_url)
    if database_path is None:
        return None
    return database_path.with_name(f"{database_path.name}.heartbeat")
