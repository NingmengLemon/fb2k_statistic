from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import Engine

from fb2k_statistic.db.health import check_database


def test_healthy_database_passes(engine: Engine) -> None:
    report = check_database(engine)

    assert report.ok
    assert report.integrity == ["ok"]
    assert report.foreign_keys == []
    assert report.to_dict()["ok"] is True
    assert "integrity: ok" in report.render()


def test_foreign_key_violation_is_reported(engine: Engine, db_path: Path) -> None:
    connection = sqlite3.connect(str(db_path))
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO play_segments "
            "(id, track_id, started_at, listened_seconds, end_reason, source, seeked, "
            "created_at) "
            "VALUES ('bad', 'missing', '2026-01-01 12:00:00', 10.0, 'pause', "
            "'collector', 0, '2026-01-01 12:00:00')"
        )
        connection.commit()
    finally:
        connection.close()

    report = check_database(engine)

    assert not report.ok
    assert len(report.foreign_keys) == 1
    issue = report.foreign_keys[0]
    assert issue.table == "play_segments"
    assert issue.parent == "tracks"
    assert report.to_dict()["foreign_keys"] == [
        {
            "table": "play_segments",
            "rowid": issue.rowid,
            "parent": "tracks",
            "constraint": issue.constraint,
        }
    ]
    assert "foreign keys: 1 issue(s)" in report.render()
