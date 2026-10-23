from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from fb2k_statistic.db.migrate_legacy import migrate_legacy
from fb2k_statistic.db.models import PlaySegment, Track, TrackIdentity
from fb2k_statistic.errors import MigrationError

ITEM_A = "a" * 32
ITEM_B = "b" * 32
ITEM_C = "c" * 32
RECORD_1 = "1" * 32
RECORD_2 = "2" * 32
RECORD_3 = "3" * 32

SCHEMA = """
CREATE TABLE musicitem (
    id VARCHAR NOT NULL PRIMARY KEY,
    title VARCHAR NOT NULL,
    artists VARCHAR NOT NULL,
    album VARCHAR,
    duration FLOAT NOT NULL
);
CREATE TABLE playbackrecord (
    id CHAR(32) NOT NULL PRIMARY KEY,
    music_id VARCHAR NOT NULL,
    time FLOAT NOT NULL,
    duration FLOAT NOT NULL
);
"""


def make_legacy(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    connection.executemany(
        "INSERT INTO musicitem (id, title, artists, album, duration) VALUES (?, ?, ?, ?, ?)",
        [
            (ITEM_A, "Song", "A|B", "First", 5.0),
            (ITEM_B, "Song", "B|A", "Second", 6.0),
            (ITEM_C, "Other", "C", None, 7.0),
        ],
    )
    connection.executemany(
        "INSERT INTO playbackrecord (id, music_id, time, duration) VALUES (?, ?, ?, ?)",
        [
            (RECORD_1, ITEM_A, 1_000.0, 30.0),
            (RECORD_2, ITEM_B, 2_000.0, 40.0),
            (RECORD_3, ITEM_C, 3_000.0, 50.0),
        ],
    )
    connection.commit()
    connection.close()
    return path


def test_migrates_and_merges_duplicate_tracks(engine: Engine, tmp_path: Path) -> None:
    source = make_legacy(tmp_path / "legacy.db")
    report = migrate_legacy(source, engine)

    assert report.source_items == 3
    assert report.source_records == 3
    assert report.merged_tracks == 2
    assert report.target_tracks == 2
    assert report.target_identities == 5
    assert report.target_segments == 3
    assert report.target_seconds == pytest.approx(120.0)

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Track)) == 2
        assert session.scalar(select(func.count()).select_from(TrackIdentity)) == 5
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 3

        legacy = {
            identity.value: identity.track_id
            for identity in session.scalars(
                select(TrackIdentity).where(TrackIdentity.kind == "legacy")
            )
        }
        assert legacy[ITEM_A] == legacy[ITEM_B]
        assert legacy[ITEM_A] != legacy[ITEM_C]

        segment = session.scalar(select(PlaySegment).where(PlaySegment.id == RECORD_1))
        assert segment is not None
        assert segment.source == "legacy"
        assert segment.end_reason == "legacy"
        assert segment.listened_seconds == 30.0
        assert segment.track_id == legacy[ITEM_A]


def test_refuses_to_overwrite_without_force(engine: Engine, tmp_path: Path) -> None:
    source = make_legacy(tmp_path / "legacy.db")
    migrate_legacy(source, engine)

    with pytest.raises(MigrationError, match="already has"):
        migrate_legacy(source, engine)

    report = migrate_legacy(source, engine, force=True)
    assert report.target_segments == 3

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Track)) == 2
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 3


def test_missing_source_is_reported(engine: Engine, tmp_path: Path) -> None:
    with pytest.raises(MigrationError, match="not found"):
        migrate_legacy(tmp_path / "missing.db", engine)


def test_unexpected_schema_is_reported(engine: Engine, tmp_path: Path) -> None:
    broken = tmp_path / "broken.db"
    sqlite3.connect(broken).close()

    with pytest.raises(MigrationError):
        migrate_legacy(broken, engine)
