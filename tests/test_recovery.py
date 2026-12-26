from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import PlaySegment, PlaySession, Track
from fb2k_statistic.db.recovery import recover_open_sessions
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.domain import OpenPlaySession, TrackMetadata


def open_session(*, listened_seconds: float = 42.0) -> OpenPlaySession:
    return OpenPlaySession(
        id="session-1",
        metadata=TrackMetadata(
            title="Song",
            artists=("A",),
            album="Album",
            length_seconds=100.0,
            path="D:/Music/song.flac",
        ),
        started_at=datetime(2026, 1, 1, 12, 0, 0),
        start_position=10.0,
        listened_seconds=listened_seconds,
        last_position=52.0,
        last_seen=datetime(2026, 1, 1, 12, 0, 42),
        seeked=True,
        metadata_source="file",
        metadata_mismatch=("title",),
    )


def journal_a_session(
    session_factory: sessionmaker[Session], *, listened_seconds: float = 42.0
) -> None:
    with session_factory() as session:
        TrackRepository(session).save_session(open_session(listened_seconds=listened_seconds))
        session.commit()


def test_journal_row_becomes_a_recovered_segment(
    session_factory: sessionmaker[Session],
) -> None:
    journal_a_session(session_factory)

    report = recover_open_sessions(session_factory)

    assert report.recovered == 1
    assert report.skipped == 0
    assert report.listened_seconds == 42.0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0
        segment = session.scalar(select(PlaySegment))
        assert segment is not None
        assert segment.id == "session-1"
        assert segment.started_at == datetime(2026, 1, 1, 12, 0, 0)
        assert segment.listened_seconds == 42.0
        assert segment.start_position == 10.0
        assert segment.end_position == 52.0
        assert segment.end_reason == "recovered"
        assert segment.title_at_play == "Song"
        assert segment.artists_at_play == ["A"]
        assert segment.album_at_play == "Album"
        assert segment.length_at_play == 100.0
        assert segment.path_at_play == "D:/Music/song.flac"
        assert segment.completion == pytest.approx(0.42)
        assert segment.seeked is True
        assert segment.metadata_source == "file"
        assert segment.metadata_mismatch == ["title"]


def test_recovery_is_idempotent(session_factory: sessionmaker[Session]) -> None:
    journal_a_session(session_factory)

    assert recover_open_sessions(session_factory).recovered == 1
    assert recover_open_sessions(session_factory).recovered == 0
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 1


def test_session_below_threshold_is_discarded(
    session_factory: sessionmaker[Session],
) -> None:
    journal_a_session(session_factory, listened_seconds=2.0)

    report = recover_open_sessions(session_factory, record_threshold=5.0)

    assert report.recovered == 0
    assert report.skipped == 1
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 0
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0


def test_recovery_preserves_playlist_context_and_playback_mode(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        track = Track(id="c" * 32, title="Song", artists="A")
        session.add(track)
        session.flush()
        session.add(
            PlaySession(
                id="d" * 32,
                track_id=track.id,
                started_at=datetime(2026, 6, 1, 10, 0, 0),
                start_position=0.0,
                listened_seconds=45.0,
                last_position=45.0,
                last_seen=datetime(2026, 6, 1, 10, 0, 45),
                title_at_play="Song",
                artists_at_play=["A"],
                playlist_id="p7",
                playlist_index=1,
                playlist_item_index=12,
                playback_mode="Shuffle (tracks)",
            )
        )
        session.commit()

    report = recover_open_sessions(session_factory)
    assert report.recovered == 1

    with session_factory() as session:
        seg = session.get(PlaySegment, "d" * 32)
        assert seg is not None
        assert seg.playlist_id == "p7"
        assert seg.playlist_index == 1
        assert seg.playlist_item_index == 12
        assert seg.playback_mode == "Shuffle (tracks)"
