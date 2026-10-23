from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import PlaySegment, PlaySession, Track, TrackIdentity
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.domain import CompletedSegment, OpenPlaySession, TrackMetadata


def make_metadata(
    title: str = "Song",
    *,
    artists: tuple[str, ...] = ("A",),
    album: str | None = None,
    path: str | None = "D:/Music/song.flac",
) -> TrackMetadata:
    return TrackMetadata(title=title, artists=artists, album=album, path=path)


def test_path_and_metadata_identities_resolve_to_same_track(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        first = repository.get_or_create(make_metadata())
        session.commit()
        second = repository.get_or_create(make_metadata())
        third = repository.get_or_create(make_metadata(path=None))

        assert first.id == second.id == third.id
        assert session.scalar(select(func.count()).select_from(Track)) == 1
        assert session.scalar(select(func.count()).select_from(TrackIdentity)) == 2


def test_metadata_change_updates_existing_track(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        track = repository.get_or_create(make_metadata("Old", album="A"))
        session.commit()

        updated = repository.get_or_create(make_metadata("New", album="B"))
        session.commit()

        assert updated.id == track.id
        assert updated.title == "New"
        assert updated.album == "B"


def test_empty_metadata_does_not_erase_values(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        track = repository.get_or_create(make_metadata("Song", artists=("A",), album="Album"))
        session.commit()

        repository.get_or_create(make_metadata("Song", artists=(), album=None))
        session.commit()

        assert track.artists == "A"
        assert track.album == "Album"


def test_artist_join_is_configurable(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session, artist_join="|")
        track = repository.get_or_create(make_metadata(artists=("A", "B")))
        session.commit()
        assert track.artists == "A|B"


def test_known_path_wins_over_conflicting_metadata(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        alpha = repository.get_or_create(
            make_metadata("Alpha", artists=("A",), path="D:/Music/a.flac")
        )
        beta = repository.get_or_create(
            make_metadata("Beta", artists=("B",), path="D:/Music/b.flac")
        )
        session.commit()

        # b.flac is retagged to look like a.flac; its path must still win.
        resolved = repository.get_or_create(
            make_metadata("Alpha", artists=("A",), path="D:/Music/b.flac")
        )
        session.commit()

        assert resolved.id == beta.id
        assert resolved.id != alpha.id
        assert session.scalar(select(func.count()).select_from(Track)) == 2


def test_unknown_path_falls_back_to_metadata(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        original = repository.get_or_create(
            make_metadata("Alpha", artists=("A",), path="D:/Music/a.flac")
        )
        session.commit()

        copy = repository.get_or_create(
            make_metadata("Alpha", artists=("A",), path="D:/Music/copy.flac")
        )
        session.commit()

        assert copy.id == original.id
        assert session.scalar(select(func.count()).select_from(Track)) == 1


def test_segment_is_persisted_with_foreign_key(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        track = repository.get_or_create(make_metadata())
        segment = CompletedSegment(
            metadata=make_metadata(),
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=42.5,
            start_position=0.0,
            end_position=42.5,
            end_reason="pause",
        )
        row = repository.add_segment(track, segment)
        assert row is not None
        session.commit()

        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.id == row.id
        assert stored.track_id == track.id
        assert stored.listened_seconds == 42.5
        assert stored.end_reason == "pause"
        assert stored.source == "collector"
        assert stored.title_at_play == "Song"
        assert stored.artists_at_play == ["A"]
        assert stored.path_at_play == "D:/Music/song.flac"
        assert stored.completion is None
        assert stored.seeked is False
        assert stored.metadata_source == "fb2k"
        assert stored.metadata_mismatch is None


def test_segment_records_the_metadata_trace(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        track = repository.get_or_create(make_metadata())
        segment = CompletedSegment(
            metadata=make_metadata(),
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=10.0,
            start_position=0.0,
            end_position=10.0,
            end_reason="pause",
            metadata_source="file",
            metadata_mismatch=("title", "album"),
        )
        repository.add_segment(track, segment)
        session.commit()

        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.metadata_source == "file"
        assert stored.metadata_mismatch == ["title", "album"]


def test_segment_snapshot_survives_a_later_retag(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        track = repository.get_or_create(make_metadata("Old title"))
        segment = CompletedSegment(
            metadata=make_metadata("Old title"),
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=10.0,
            start_position=0.0,
            end_position=10.0,
            end_reason="pause",
        )
        repository.add_segment(track, segment)
        session.commit()

        repository.get_or_create(make_metadata("New title"))
        session.commit()

        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.title_at_play == "Old title"
        assert track.title == "New title"


def test_segment_records_completion_and_seek(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        metadata = TrackMetadata(title="Song", artists=("A",), length_seconds=200.0)
        track = repository.get_or_create(metadata)
        segment = CompletedSegment(
            metadata=metadata,
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=50.0,
            start_position=20.0,
            end_position=70.0,
            end_reason="pause",
            seeked=True,
        )
        repository.add_segment(track, segment)
        session.commit()

        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.completion == 0.25
        assert stored.seeked is True


def make_open_session(
    session_id: str = "session-1",
    *,
    title: str = "Song",
    listened_seconds: float = 30.0,
) -> OpenPlaySession:
    return OpenPlaySession(
        id=session_id,
        metadata=make_metadata(title),
        started_at=datetime(2026, 1, 1, 12, 0, 0),
        start_position=0.0,
        listened_seconds=listened_seconds,
        last_position=listened_seconds,
        last_seen=datetime(2026, 1, 1, 12, 0, 30),
    )


def test_save_session_creates_track_and_journal_row(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        repository.save_session(make_open_session())
        session.commit()

        assert session.scalar(select(func.count()).select_from(Track)) == 1
        row = session.scalar(select(PlaySession))
        assert row is not None
        assert row.listened_seconds == 30.0
        assert row.last_position == 30.0


def test_save_session_refreshes_the_existing_row(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        repository.save_session(make_open_session(listened_seconds=10.0))
        session.commit()
        repository.save_session(make_open_session(listened_seconds=40.0))
        session.commit()

        rows = session.scalars(select(PlaySession)).all()
        assert len(rows) == 1
        assert rows[0].listened_seconds == 40.0


def test_finished_segment_removes_the_journal_row(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        journal = repository.save_session(make_open_session())
        session.commit()
        track = session.get(Track, journal.track_id)
        assert track is not None
        segment = CompletedSegment(
            metadata=make_metadata(),
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=30.0,
            start_position=0.0,
            end_position=30.0,
            end_reason="switch",
            session_id=journal.id,
        )

        repository.add_segment(track, segment)
        session.commit()

        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0
        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 1


def test_finished_segment_uses_the_session_id(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        journal = repository.save_session(make_open_session())
        session.commit()
        track = session.get(Track, journal.track_id)
        assert track is not None
        segment = CompletedSegment(
            metadata=make_metadata(),
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=30.0,
            start_position=0.0,
            end_position=30.0,
            end_reason="switch",
            session_id=journal.id,
        )

        added = repository.add_segment(track, segment)
        session.commit()

        assert added is not None
        assert added.id == journal.id


def test_duplicate_segment_id_is_ignored(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        journal = repository.save_session(make_open_session())
        session.commit()
        track = session.get(Track, journal.track_id)
        assert track is not None
        segment = CompletedSegment(
            metadata=make_metadata(),
            started_at=datetime(2026, 1, 1, 12, 0, 0),
            listened_seconds=30.0,
            start_position=0.0,
            end_position=30.0,
            end_reason="switch",
            session_id=journal.id,
        )

        assert repository.add_segment(track, segment) is not None
        session.commit()
        assert repository.add_segment(track, segment) is None
        session.commit()

        assert session.scalar(select(func.count()).select_from(PlaySegment)) == 1


def test_refresh_session_does_not_recreate_a_missing_row(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        repository.save_session(make_open_session())
        session.commit()
        repository.close_session("session-1")
        session.commit()

        refreshed = repository.refresh_session(make_open_session(listened_seconds=60.0))
        session.commit()

        assert refreshed is False
        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0


def test_close_session_is_idempotent(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        repository = TrackRepository(session)
        repository.save_session(make_open_session())
        session.commit()

        repository.close_session("session-1")
        session.commit()
        repository.close_session("session-1")
        repository.close_session(None)
        session.commit()

        assert session.scalar(select(func.count()).select_from(PlaySession)) == 0
