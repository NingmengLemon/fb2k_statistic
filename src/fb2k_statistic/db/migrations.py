"""Minimal schema versioning.

The database is a local SQLite file owned by this tool, so a numbered migration
list is enough. Each entry runs exactly once inside a single transaction.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import cast

from sqlalchemy import Connection, Engine, Table, inspect

from fb2k_statistic.db.models import Base, PlaySession, TrackFingerprint
from fb2k_statistic.errors import MigrationError

logger = logging.getLogger(__name__)


def _apply_v1(connection: Connection) -> None:
    Base.metadata.create_all(bind=connection)


def _apply_v2(connection: Connection) -> None:
    table = cast(Table, PlaySession.__table__)
    table.create(bind=connection, checkfirst=True)


_SNAPSHOT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("title_at_play", "VARCHAR(512)"),
    ("artists_at_play", "JSON"),
    ("album_at_play", "VARCHAR(512)"),
    ("length_at_play", "FLOAT"),
    ("path_at_play", "VARCHAR(2048)"),
    ("seeked", "BOOLEAN NOT NULL DEFAULT 0"),
)
_SEGMENT_SNAPSHOT_COLUMNS: tuple[tuple[str, str], ...] = (
    *_SNAPSHOT_COLUMNS,
    ("completion", "FLOAT"),
)


def _apply_v3(connection: Connection) -> None:
    _add_missing_columns(connection, "play_segments", _SEGMENT_SNAPSHOT_COLUMNS)
    _add_missing_columns(connection, "play_sessions", _SNAPSHOT_COLUMNS)


def _add_missing_columns(
    connection: Connection, table: str, columns: tuple[tuple[str, str], ...]
) -> None:
    existing = {column["name"] for column in inspect(connection).get_columns(table)}
    for name, ddl in columns:
        if name not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _apply_v4(connection: Connection) -> None:
    columns = (
        ("metadata_source", "VARCHAR(16)"),
        ("metadata_mismatch", "JSON"),
    )
    _add_missing_columns(connection, "play_segments", columns)
    _add_missing_columns(connection, "play_sessions", columns)


def _apply_v5(connection: Connection) -> None:
    table = cast(Table, TrackFingerprint.__table__)
    table.create(bind=connection, checkfirst=True)


_CONTEXT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("playlist_id", "VARCHAR(128)"),
    ("playlist_index", "INTEGER"),
    ("playlist_item_index", "INTEGER"),
    ("playback_mode", "VARCHAR(64)"),
)


def _apply_v6(connection: Connection) -> None:
    _add_missing_columns(connection, "play_segments", _CONTEXT_COLUMNS)
    _add_missing_columns(connection, "play_sessions", _CONTEXT_COLUMNS)
    # Normalize legacy SQLAlchemy JSON literal 'null' strings into real SQL NULLs.
    for table in ("play_segments", "play_sessions"):
        for col in ("artists_at_play", "metadata_mismatch"):
            connection.exec_driver_sql(f"UPDATE {table} SET {col} = NULL WHERE {col} = 'null'")


MIGRATIONS: tuple[tuple[int, Callable[[Connection], None]], ...] = (
    (1, _apply_v1),
    (2, _apply_v2),
    (3, _apply_v3),
    (4, _apply_v4),
    (5, _apply_v5),
    (6, _apply_v6),
)
SCHEMA_VERSION = MIGRATIONS[-1][0]


def legacy_schema_present(engine: Engine, *, tables: set[str] | None = None) -> bool:
    """Whether the database still uses the pre-refactor schema."""
    known = tables if tables is not None else set(inspect(engine).get_table_names())
    return "schema_version" not in known and "musicitem" in known


def upgrade_schema(engine: Engine) -> int:
    """Bring the database to the latest schema version and return it."""
    tables = set(inspect(engine).get_table_names())
    if legacy_schema_present(engine, tables=tables):
        raise MigrationError(
            "database contains the legacy schema; run `fb2k-statistic migrate-legacy` instead"
        )
    if "schema_version" in tables:
        current_version = current_schema_version(engine)
        if current_version > SCHEMA_VERSION:
            raise MigrationError(
                f"database schema version {current_version} is newer than supported "
                f"version {SCHEMA_VERSION}"
            )

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL PRIMARY KEY)"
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
