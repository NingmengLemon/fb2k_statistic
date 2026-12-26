from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import (
    CollectorService,
    _initial_backoff,
    _next_backoff,
    snapshot_from_player,
)
from fb2k_statistic.config import Settings
from fb2k_statistic.db.models import PlaySegment, PlaySession, Track
from fb2k_statistic.db.recovery import recover_open_sessions
from fb2k_statistic.domain import CompletedSegment, OpenPlaySession, PlaybackSnapshot, TrackMetadata
from fb2k_statistic.heartbeat import RUNNING, STOPPED, read_heartbeat
from fb2k_statistic.models import PlayerState

COLUMNS = ["D:/Music/song.flac", "タイムマシン", "40mP/164/初音ミク", "Album", "248.1066667"]


def test_backoff_doubles_and_caps() -> None:
    backoff = _initial_backoff(0.05)
    assert backoff == 0.1
    values = []
    for _ in range(4):
        values.append(backoff)
        backoff = _next_backoff(backoff, 1.0)
    assert values == [0.1, 0.2, 0.4, 0.8]
    assert _next_backoff(backoff, 1.0) == 1.0
    assert _next_backoff(1.0, 1.0) == 1.0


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


def make_snapshot(
    position: float,
    *,
    title: str = "Song",
    path: str = "D:/Music/song.flac",
    monotonic: float = 0.0,
    wall_time: datetime = datetime(2026, 1, 1, 12, 0, 0),
) -> PlaybackSnapshot:
    return PlaybackSnapshot(
        state="playing",
        metadata=TrackMetadata(title=title, artists=("A",), path=path),
        position=position,
        duration=200.0,
        monotonic=monotonic,
        wall_time=wall_time,
    )


class Clock:
    def __init__(self) -> None:
        self.mono = 0.0
        self.wall = datetime(2026, 1, 1, 12, 0, 0)

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.wall += timedelta(seconds=seconds)


def make_service(
    session_factory: sessionmaker[Session],
    *,
    clock: Clock | None = None,
    heartbeat_path: Path | None = None,
) -> CollectorService:
    clock = clock or Clock()
    return CollectorService(
        make_settings(),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
        monotonic_fn=lambda: clock.mono,
        now_fn=lambda: clock.wall,
        heartbeat_path=heartbeat_path,
    )


async def test_playing_segment_is_journaled(engine, session_factory: sessionmaker[Session]) -> None:
    service = make_service(session_factory)
    service._tracker.handle(make_snapshot(0.0))

    await service._sync_session()

    with Session(engine) as session:
        row = session.scalar(select(PlaySession))
        assert row is not None
        assert row.listened_seconds == 0.0


async def test_checkpoint_refreshes_the_journal(
    engine, session_factory: sessionmaker[Session]
) -> None:
    clock = Clock()
    service = make_service(session_factory, clock=clock)
    service._tracker.handle(make_snapshot(0.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()

    clock.advance(31)
    service._tracker.handle(make_snapshot(31.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()

    with Session(engine) as session:
        row = session.scalar(select(PlaySession))
        assert row is not None
        assert row.listened_seconds == pytest.approx(31.0)
        assert row.last_position == 31.0


async def test_switch_replaces_the_journal_row(
    engine, session_factory: sessionmaker[Session]
) -> None:
    clock = Clock()
    service = make_service(session_factory, clock=clock)
    service._tracker.handle(
        make_snapshot(0.0, title="A", monotonic=clock.mono, wall_time=clock.wall)
    )
    await service._sync_session()

    clock.advance(31)
    segments = service._tracker.handle(
        make_snapshot(
            0.0,
            title="B",
            path="D:/Music/other.flac",
            monotonic=clock.mono,
            wall_time=clock.wall,
        )
    )
    await service._persist(segments)
    await service._sync_session()

    with Session(engine) as session:
        rows = session.scalars(select(PlaySession)).all()
        assert len(rows) == 1
        assert rows[0].track.title == "B"
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 1


async def test_finished_segment_removes_its_journal_row(
    engine, session_factory: sessionmaker[Session]
) -> None:
    service = make_service(session_factory)
    service._tracker.handle(make_snapshot(0.0))
    await service._sync_session()

    await service._persist(service._tracker.flush("pause"))

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 1


async def test_checkpoint_failure_is_survivable(
    engine, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service(session_factory)

    def boom(_checkpoint: OpenPlaySession, _create: bool) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(service, "_save_session_sync", boom)
    service._tracker.handle(make_snapshot(0.0))

    await service._sync_session()

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0


async def test_failed_checkpoint_is_retried_after_a_short_delay(
    engine, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    service = make_service(session_factory, clock=clock)
    real_save = service._save_session_sync
    calls: list[int] = []

    def flaky(checkpoint: OpenPlaySession, create: bool) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        real_save(checkpoint, create)

    monkeypatch.setattr(service, "_save_session_sync", flaky)
    service._tracker.handle(make_snapshot(0.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0

    clock.advance(5)
    await service._sync_session(force=True)

    assert len(calls) == 2
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 1


async def test_refresh_does_not_resurrect_a_finished_session(
    engine, session_factory: sessionmaker[Session]
) -> None:
    service = make_service(session_factory)
    service._tracker.handle(make_snapshot(0.0))
    await service._sync_session()
    with Session(engine) as session:
        session.execute(delete(PlaySession))
        session.commit()

    await service._sync_session(force=True)

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0


async def test_checkpoint_task_writes_without_snapshots(
    engine, session_factory: sessionmaker[Session]
) -> None:
    clock = Clock()
    service = make_service(session_factory, clock=clock)
    service._tracker.handle(make_snapshot(0.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()
    sleeps = 0

    async def fake_sleep(seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps > 2:
            raise asyncio.CancelledError
        clock.advance(seconds)

    service._sleep = fake_sleep
    with pytest.raises(asyncio.CancelledError):
        await service._checkpoint_forever()

    with Session(engine) as session:
        row = session.scalar(select(PlaySession))
        assert row is not None
        assert row.listened_seconds == pytest.approx(60.0)


async def test_unclean_stop_is_recovered_on_the_next_start(
    engine, session_factory: sessionmaker[Session]
) -> None:
    clock = Clock()
    service = make_service(session_factory, clock=clock)
    service._tracker.handle(make_snapshot(0.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()

    clock.advance(31)
    service._tracker.handle(make_snapshot(31.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()

    report = recover_open_sessions(session_factory)

    assert report.recovered == 1
    assert report.listened_seconds == pytest.approx(31.0)
    with Session(engine) as session:
        segment = session.scalar(select(PlaySegment))
        assert segment is not None
        assert segment.end_reason == "recovered"
        assert segment.listened_seconds == pytest.approx(31.0)


async def test_below_threshold_segment_closes_its_journal_row(
    engine, session_factory: sessionmaker[Session]
) -> None:
    clock = Clock()
    service = CollectorService(
        make_settings(record_threshold=5.0),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
        monotonic_fn=lambda: clock.mono,
        now_fn=lambda: clock.wall,
    )
    service._tracker.handle(make_snapshot(0.0, monotonic=clock.mono, wall_time=clock.wall))
    await service._sync_session()

    clock.advance(2)
    await service._persist(service._tracker.flush("pause"))

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 0


async def test_heartbeat_marks_running_then_stopped(
    tmp_path, session_factory: sessionmaker[Session]
) -> None:
    heartbeat_path = tmp_path / "db.heartbeat"
    client = AsyncMock(spec=BeefwebClient)
    client.get_player.side_effect = RuntimeError("offline")
    service = CollectorService(
        make_settings(),
        session_factory,
        client,
        heartbeat_path=heartbeat_path,
    )

    await service._write_heartbeat(RUNNING)
    running = read_heartbeat(heartbeat_path)
    assert running is not None
    assert running.state == RUNNING

    await service._shutdown()
    stopped = read_heartbeat(heartbeat_path)
    assert stopped is not None
    assert stopped.state == STOPPED


def test_player_state_playback_mode_and_sentinel_normalization() -> None:
    # Handles enum playbackOrder, arbitrary string/float options, and null enumNames without failing
    state = PlayerState.model_validate(
        {
            "playbackState": "playing",
            "activeItem": {
                "playlistId": "",
                "playlistIndex": -1,
                "index": -1,
                "position": 12.0,
                "duration": 180.0,
                "columns": COLUMNS,
            },
            "options": [
                {"id": "customText", "type": "string", "value": "abc", "enumNames": None},
                {
                    "id": "playbackOrder",
                    "name": "Playback order",
                    "type": "enum",
                    "value": 2,
                    "enumNames": ["Default", "Repeat (playlist)", "Repeat (track)"],
                },
            ],
        }
    )
    assert state.resolved_playback_mode == "Repeat (track)"
    snap = snapshot_from_player(state, make_settings())
    assert snap.context.playlist_id is None
    assert snap.context.playlist_index is None
    assert snap.context.playlist_item_index is None
    assert snap.context.playback_mode == "Repeat (track)"

    legacy_state = PlayerState.model_validate(
        {
            "playbackState": "playing",
            "playbackMode": 1,
            "playbackModes": ["Default", "Shuffle (tracks)"],
        }
    )
    assert legacy_state.resolved_playback_mode == "Shuffle (tracks)"
