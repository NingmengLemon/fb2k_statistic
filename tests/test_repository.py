from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import PlaySegment, Track, TrackIdentity
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.domain import CompletedSegment, TrackMetadata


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
        session.commit()

        stored = session.scalar(select(PlaySegment))
        assert stored is not None
        assert stored.id == row.id
        assert stored.track_id == track.id
        assert stored.listened_seconds == 42.5
        assert stored.end_reason == "pause"
        assert stored.source == "collector"
