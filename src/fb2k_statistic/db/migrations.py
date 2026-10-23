"""Minimal schema versioning.

The database is a local SQLite file owned by this tool, so a numbered migration
list is enough. Each entry runs exactly once inside a single transaction.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import Connection, Engine

from fb2k_statistic.db.models import Base

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1


def _apply_v1(connection: Connection) -> None:
    Base.metadata.create_all(bind=connection)


MIGRATIONS: tuple[tuple[int, Callable[[Connection], None]], ...] = ((1, _apply_v1),)


def upgrade_schema(engine: Engine) -> int:
    """Bring the database to the latest schema version and return it."""
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"
        )
        row = connection.exec_driver_sql("SELECT version FROM schema_version").fetchone()
        current = int(row[0]) if row else 0

        for version, migration in MIGRATIONS:
            if version <= current:
                continue
            logger.info("applying schema migration %s", version)
            migration(connection)
            if row is None:
                connection.exec_driver_sql(
                    "INSERT INTO schema_version (version) VALUES (?)", (version,)
                )
                row = (version,)
            else:
                connection.exec_driver_sql("UPDATE schema_version SET version = ?", (version,))
            current = version

        return current


def current_schema_version(engine: Engine) -> int:
    with engine.connect() as connection:
        try:
            row = connection.exec_driver_sql("SELECT version FROM schema_version").fetchone()
        except Exception:
            return 0
    return int(row[0]) if row else 0
