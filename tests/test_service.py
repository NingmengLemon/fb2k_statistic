from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import CollectorService, snapshot_from_player
from fb2k_statistic.config import Settings
from fb2k_statistic.db.models import PlaySegment, Track
from fb2k_statistic.domain import CompletedSegment, PlaybackSnapshot, TrackMetadata
from fb2k_statistic.models import PlayerState

COLUMNS = ["D:/Music/song.flac", "タイムマシン", "40mP/164/初音ミク", "Album", "248.1066667"]


def make_settings(*, record_threshold: float = 0.0) -> Settings:
    return Settings(
        api_root="http://127.0.0.1:1/api",
        database_url="sqlite:///unused.db",
        record_threshold=record_threshold,
    )


def make_player(
    columns: list[str],
    *,
    state: str = "playing",
    position: float = 12.5,
    duration: float = 200.0,
) -> PlayerState:
    return PlayerState.model_validate(
        {
            "playbackState": state,
            "activeItem": {
                "position": position,
                "duration": duration,
                "columns": columns,
            },
        }
    )


def test_snapshot_parses_columns() -> None:
    snapshot = snapshot_from_player(
        make_player(COLUMNS),
        make_settings(),
        monotonic_fn=lambda: 42.0,
        now_fn=lambda: datetime(2026, 1, 1),
    )

    assert snapshot.state == "playing"
    assert snapshot.position == 12.5
    assert snapshot.monotonic == 42.0
    metadata = snapshot.metadata
    assert metadata is not None
    assert metadata.title == "タイムマシン"
    assert metadata.artists == ("40mP", "164", "初音ミク")
    assert metadata.album == "Album"
    assert metadata.length_seconds == pytest.approx(248.1066667)
    assert metadata.path == "D:/Music/song.flac"


def test_missing_columns_yields_no_metadata() -> None:
    snapshot = snapshot_from_player(make_player([]), make_settings())
    assert snapshot.metadata is None


def test_placeholder_fields_are_treated_as_missing() -> None:
    snapshot = snapshot_from_player(
        make_player(["?", "Song", "?", "?", "?"], duration=100.0),
        make_settings(),
    )

    metadata = snapshot.metadata
    assert metadata is not None
    assert metadata.path is None
    assert metadata.album is None
    assert metadata.artists == ()
    assert metadata.length_seconds == 100.0


def test_persist_sync_writes_track_and_segment(
    engine, session_factory: sessionmaker[Session]
) -> None:
    service = CollectorService(
        make_settings(),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
    )
    segment = CompletedSegment(
        metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
        started_at=datetime(2026, 1, 1, 12, 0, 0),
        listened_seconds=30.0,
        start_position=0.0,
        end_position=30.0,
        end_reason="pause",
    )

    service._persist_sync([segment])

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Track)) == 1
        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.listened_seconds == 30.0
        assert stored.end_reason == "pause"


def test_persist_sync_respects_threshold(engine, session_factory: sessionmaker[Session]) -> None:
    service = CollectorService(
        make_settings(record_threshold=5.0),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
    )
    segment = CompletedSegment(
        metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
        started_at=datetime(2026, 1, 1, 12, 0, 0),
        listened_seconds=2.0,
        start_position=0.0,
        end_position=2.0,
        end_reason="switch",
    )

    service._persist_sync([segment])
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Track)) == 0
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 0


async def test_shutdown_refreshes_position_before_flushing(
    engine, session_factory: sessionmaker[Session]
) -> None:
    client = AsyncMock(spec=BeefwebClient)
    client.get_player.return_value = make_player(COLUMNS, position=130.0)
    service = CollectorService(
        make_settings(),
        session_factory,
        client,
        monotonic_fn=lambda: 0.0,
        now_fn=lambda: datetime(2026, 1, 1),
    )
    service._tracker.handle(make_snapshot(10.0))

    await service._shutdown()

    client.close.assert_awaited_once()
    with Session(engine) as session:
        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.start_position == 10.0
        assert stored.end_position == 130.0
        assert stored.listened_seconds == pytest.approx(0.0)


async def test_persist_retries_and_keeps_pending(
    engine, session_factory: sessionmaker[Session], monkeypatch
) -> None:
    async def no_sleep(_seconds: float) -> None:
        return None

    service = CollectorService(
        make_settings(),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
        sleep_fn=no_sleep,
    )
    real_persist = service._persist_sync
    calls: list[int] = []

    def flaky(segments: list[CompletedSegment]) -> int:
        calls.append(len(segments))
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real_persist(segments)

    monkeypatch.setattr(service, "_persist_sync", flaky)
    segment = CompletedSegment(
        metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
        started_at=datetime(2026, 1, 1, 12, 0, 0),
        listened_seconds=30.0,
        start_position=0.0,
        end_position=30.0,
        end_reason="pause",
    )

    await service._persist([segment])

    assert len(calls) == 2
    assert service._pending == []
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 1


async def test_stop_file_triggers_stop(tmp_path, session_factory: sessionmaker[Session]) -> None:
    stop_file = tmp_path / "db.stop"
    service = CollectorService(
        make_settings(),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
        stop_file=stop_file,
        stop_poll_interval=0.01,
    )
    stop = asyncio.Event()
    watcher = asyncio.create_task(service._watch_stop_file(stop))

    await asyncio.sleep(0.02)
    stop_file.touch()
    await asyncio.wait_for(stop.wait(), timeout=1)
    await watcher

    assert not stop_file.exists()


def make_snapshot(position: float) -> PlaybackSnapshot:
    return PlaybackSnapshot(
        state="playing",
        metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
        position=position,
        duration=200.0,
        monotonic=0.0,
        wall_time=datetime(2026, 1, 1, 12, 0, 0),
    )
