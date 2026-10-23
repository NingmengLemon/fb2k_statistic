from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect

from fb2k_statistic.db.engine import create_db_engine
from fb2k_statistic.db.migrations import upgrade_schema
from fb2k_statistic.errors import MigrationError


def test_upgrade_refuses_legacy_schema(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE musicitem (id VARCHAR PRIMARY KEY, title VARCHAR)")

    with pytest.raises(MigrationError, match="legacy schema"):
        upgrade_schema(engine)
    engine.dispose()


def test_upgrade_refuses_newer_schema(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE schema_version SET version = 99")

    with pytest.raises(MigrationError, match="newer than supported"):
        upgrade_schema(engine)


def test_upgrade_is_idempotent(engine: Engine) -> None:
    assert upgrade_schema(engine) == 5
    assert upgrade_schema(engine) == 5


def test_upgrade_adds_play_sessions_to_a_v1_database(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE play_sessions")
        connection.exec_driver_sql("UPDATE schema_version SET version = 1")

    assert upgrade_schema(engine) == 5
    assert "play_sessions" in inspect(engine).get_table_names()


def test_upgrade_adds_snapshot_columns_to_a_v2_database(engine: Engine) -> None:
    snapshot_columns = {
        "title_at_play",
        "artists_at_play",
        "album_at_play",
        "length_at_play",
        "path_at_play",
        "seeked",
    }
    with engine.begin() as connection:
        for table, columns in (
            ("play_segments", snapshot_columns | {"completion"}),
            ("play_sessions", snapshot_columns),
        ):
            for column in columns:
                connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {column}")
        connection.exec_driver_sql("UPDATE schema_version SET version = 2")

    assert upgrade_schema(engine) == 5

    inspector = inspect(engine)
    assert snapshot_columns <= {column["name"] for column in inspector.get_columns("play_segments")}
    assert snapshot_columns <= {column["name"] for column in inspector.get_columns("play_sessions")}
    assert "completion" in {column["name"] for column in inspector.get_columns("play_segments")}


def test_upgrade_adds_metadata_trace_columns_to_a_v3_database(engine: Engine) -> None:
    with engine.begin() as connection:
        for table in ("play_segments", "play_sessions"):
            for column in ("metadata_source", "metadata_mismatch"):
                connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {column}")
        connection.exec_driver_sql("UPDATE schema_version SET version = 3")

    assert upgrade_schema(engine) == 5

    inspector = inspect(engine)
    for table in ("play_segments", "play_sessions"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert {"metadata_source", "metadata_mismatch"} <= columns


def test_upgrade_adds_the_fingerprint_table_to_a_v4_database(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE track_fingerprints")
        connection.exec_driver_sql("UPDATE schema_version SET version = 4")

    assert upgrade_schema(engine) == 5
    assert "track_fingerprints" in inspect(engine).get_table_names()
