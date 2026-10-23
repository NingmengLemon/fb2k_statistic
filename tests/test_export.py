from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.migrations import SCHEMA_VERSION
from fb2k_statistic.db.models import PlaySegment, Track
from fb2k_statistic.export import (
    EXPORT_FIELDS,
    iter_play_records,
    parse_timestamp,
    write_json_array,
    write_jsonl,
)


def seed(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        track = Track(
            id="t" * 32,
            title="Track title",
            artists="C|D",
            album="Track album",
            length_seconds=120.0,
        )
        session.add(track)
        session.add(
            PlaySegment(
                id="s1",
                track_id=track.id,
                started_at=datetime(2026, 1, 1, 12, 0, 0),
                listened_seconds=50.123456789,
                end_reason="pause",
                source="collector",
                title_at_play="Snapshot title",
                artists_at_play=["A", "B"],
                album_at_play="Snapshot album",
                length_at_play=200.0,
                completion=0.123456789,
                seeked=True,
            )
        )
        session.add(
            PlaySegment(
                id="s2",
                track_id=track.id,
                started_at=datetime(2026, 1, 2, 12, 0, 0),
                listened_seconds=60.0,
                end_reason="legacy",
                source="legacy",
            )
        )
        session.commit()


def test_records_use_snapshots_and_fall_back_for_legacy_rows(
    session_factory: sessionmaker[Session],
) -> None:
    seed(session_factory)
    with session_factory() as session:
        records = list(iter_play_records(session))

    assert [record.segment_id for record in records] == ["s1", "s2"]
    first, second = records
    assert first.played_at == "2026-01-01T12:00:00Z"
    assert first.title == "Snapshot title"
    assert first.artists == ["A", "B"]
    assert first.album == "Snapshot album"
    assert first.listened_seconds == 50.123
    assert first.completion == 0.123457
    assert first.seeked is True
    assert first.source == "collector"
    assert first.schema_version == SCHEMA_VERSION

    assert second.played_at == "2026-01-02T12:00:00Z"
    assert second.title == "Track title"
    assert second.artists == ["C", "D"]
    assert second.album == "Track album"
    assert second.completion == pytest.approx(0.5)
    assert second.seeked is False
    assert second.source == "legacy"


def test_since_and_until_are_inclusive_and_exclusive(
    session_factory: sessionmaker[Session],
) -> None:
    seed(session_factory)
    with session_factory() as session:
        since = list(iter_play_records(session, since=datetime(2026, 1, 2, 12, 0, 0)))
        until = list(iter_play_records(session, until=datetime(2026, 1, 2, 12, 0, 0)))

    assert [record.segment_id for record in since] == ["s2"]
    assert [record.segment_id for record in until] == ["s1"]


def test_record_keys_match_the_contract(session_factory: sessionmaker[Session]) -> None:
    seed(session_factory)
    with session_factory() as session:
        record = next(iter_play_records(session))

    assert tuple(record.to_dict()) == EXPORT_FIELDS


def test_jsonl_writes_one_complete_object_per_line(
    session_factory: sessionmaker[Session],
) -> None:
    seed(session_factory)
    stream = io.StringIO()
    with session_factory() as session:
        count = write_jsonl(iter_play_records(session), stream)

    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert count == 2
    assert len(lines) == 2
    assert lines[0]["segment_id"] == "s1"


def test_json_array_is_written_incrementally(session_factory: sessionmaker[Session]) -> None:
    seed(session_factory)
    stream = io.StringIO()
    with session_factory() as session:
        count = write_json_array(iter_play_records(session), stream)

    payload = json.loads(stream.getvalue())
    assert count == 2
    assert [row["segment_id"] for row in payload] == ["s1", "s2"]


def test_empty_exports_are_valid() -> None:
    assert write_jsonl([], io.StringIO()) == 0
    stream = io.StringIO()
    assert write_json_array([], stream) == 0
    assert json.loads(stream.getvalue()) == []


def test_parse_timestamp_assumes_utc_for_dates_and_naive_values() -> None:
    assert parse_timestamp("2026-10-01") == datetime(2026, 10, 1, 0, 0, 0)
    assert parse_timestamp("2026-10-01T12:30:00") == datetime(2026, 10, 1, 12, 30, 0)
    assert parse_timestamp("2026-10-01T20:30:00+08:00") == datetime(2026, 10, 1, 12, 30, 0)

    with pytest.raises(ValueError):
        parse_timestamp("not a date")


def test_export_fields_are_stable() -> None:
    assert EXPORT_FIELDS == (
        "segment_id",
        "track_id",
        "played_at",
        "listened_seconds",
        "completion",
        "seeked",
        "title",
        "artists",
        "album",
        "source",
        "schema_version",
    )
