from __future__ import annotations

from sqlalchemy import Engine


def test_sqlite_pragmas_back_durability_and_integrity(engine: Engine) -> None:
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        # 2 = FULL: a committed checkpoint survives power loss, not only a kill.
        assert connection.exec_driver_sql("PRAGMA synchronous").scalar() == 2
