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
    assert upgrade_schema(engine) == 2
    assert upgrade_schema(engine) == 2


def test_upgrade_adds_play_sessions_to_a_v1_database(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE play_sessions")
        connection.exec_driver_sql("UPDATE schema_version SET version = 1")

    assert upgrade_schema(engine) == 2
    assert "play_sessions" in inspect(engine).get_table_names()
