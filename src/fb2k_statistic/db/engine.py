"""Engine, session and filesystem path helpers."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.utils.urls import redact_url

logger = logging.getLogger(__name__)

DatabaseTarget = Path | str | URL


def sqlite_url_for_path(path: Path | str) -> URL:
    """Build a SQLAlchemy SQLite URL safely from a filesystem path.

    Using :meth:`sqlalchemy.engine.URL.create` preserves characters such as
    ``#``, ``?`` and ``%`` in Windows paths that string concatenation with
    ``sqlite:///`` would misinterpret as URL fragments or query strings.
    """
    return URL.create(drivername="sqlite", database=str(path))


def to_database_url(database: DatabaseTarget) -> URL:
    """Normalize a filesystem path, URL string or SQLAlchemy URL into a URL."""
    if isinstance(database, URL):
        return database
    if isinstance(database, Path):
        return sqlite_url_for_path(database)
    if "://" in database:
        return make_url(database)
    return sqlite_url_for_path(database)


def redact_database_url(database: DatabaseTarget) -> str:
    """Render a database URL with any credentials removed."""
    return redact_url(to_database_url(database).render_as_string(hide_password=True))


def display_database_target(database: DatabaseTarget) -> str:
    """Return a clean display string: filesystem path for SQLite files, else redacted URL."""
    db_path = sqlite_path_from_url(database)
    return str(db_path) if db_path is not None else redact_database_url(database)


def create_db_engine(database: DatabaseTarget) -> Engine:
    engine = create_engine(to_database_url(database))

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


def sqlite_path_from_url(database: DatabaseTarget) -> Path | None:
    """Return the file behind a SQLite target, or ``None`` for non-file databases."""
    url = to_database_url(database)
    if url.get_backend_name() != "sqlite":
        return None
    if not url.database or url.database == ":memory:":
        return None
    return Path(url.database)


def lock_path_for_url(database: DatabaseTarget) -> Path | None:
    database_path = sqlite_path_from_url(database)
    if database_path is None:
        return None
    return database_path.with_name(f"{database_path.name}.lock")


def stop_path_for_url(database: DatabaseTarget) -> Path | None:
    database_path = sqlite_path_from_url(database)
    if database_path is None:
        return None
    return database_path.with_name(f"{database_path.name}.stop")


def heartbeat_path_for_url(database: DatabaseTarget) -> Path | None:
    database_path = sqlite_path_from_url(database)
    if database_path is None:
        return None
    return database_path.with_name(f"{database_path.name}.heartbeat")
