from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.maintenance import find_conflicts, merge_tracks, relocate_paths
from fb2k_statistic.db.models import (
    PlaySegment,
    PlaySession,
    Track,
    TrackFingerprint,
    TrackIdentity,
)
from fb2k_statistic.errors import MaintenanceError

STARTED = datetime(2026, 1, 1, 12, 0, 0)


def insert_track(
    session: Session,
    track_id: str,
    title: str,
    *,
    artists: str = "A",
    album: str | None = None,
    length_seconds: float | None = None,
) -> Track:
    track = Track(
        id=track_id,
        title=title,
        artists=artists,
        album=album,
        length_seconds=length_seconds,
    )
    session.add(track)
    return track


def add_path(session: Session, track: Track, value: str, *, canonical: bool = True) -> None:
    from fb2k_statistic.utils.identity import normalize_path

    session.add(
        TrackIdentity(
            track_id=track.id,
            kind="path",
            value=normalize_path(value) if canonical else value,
        )
    )


def add_segment(session: Session, track: Track, *, session_id: str, listened: float = 10.0) -> None:
    session.add(
        PlaySegment(
            id=session_id,
            track_id=track.id,
            started_at=STARTED,
            listened_seconds=listened,
            start_position=0.0,
            end_position=listened,
            end_reason="pause",
        )
    )


def add_open_session(session: Session, track: Track, session_id: str) -> None:
    session.add(
        PlaySession(
            id=session_id,
            track_id=track.id,
            started_at=STARTED,
            start_position=0.0,
            listened_seconds=10.0,
            last_position=10.0,
            last_seen=STARTED,
        )
    )


def test_conflicts_find_duplicate_metadata(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        first = insert_track(session, "a" * 32, "Song")
        second = insert_track(session, "b" * 32, "Song")
        add_path(session, first, "D:/Music/a.flac")
        add_path(session, second, "D:/Music/b.flac")
        add_segment(session, first, session_id="seg-1")
        session.commit()

    report = find_conflicts(session_factory)

    assert len(report.duplicate_tracks) == 1
    tracks = report.duplicate_tracks[0].tracks
    assert {track.id for track in tracks} == {"a" * 32, "b" * 32}
    assert sum(track.segments for track in tracks) == 1


def test_conflicts_report_non_canonical_and_colliding_paths(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        first = insert_track(session, "a" * 32, "One")
        second = insert_track(session, "b" * 32, "Two")
        lonely = insert_track(session, "c" * 32, "Three")
        add_path(session, first, "D:\\Music\\One.FLAC", canonical=False)
        add_path(session, second, "d:/music/one.flac")
        session.commit()
        lonely_id = lonely.id

    report = find_conflicts(session_factory)

    assert [alias.value for alias in report.non_canonical_paths] == ["D:\\Music\\One.FLAC"]
    assert len(report.path_collisions) == 1
    assert len(report.path_collisions[0].identities) == 2
    assert [track.id for track in report.tracks_without_identity] == [lonely_id]
    assert report.total == 3


def test_relocate_rewrites_only_the_matching_prefix(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        first = insert_track(session, "a" * 32, "One")
        second = insert_track(session, "b" * 32, "Two")
        third = insert_track(session, "c" * 32, "Three")
        add_path(session, first, "D:/Music/a.flac")
        add_path(session, second, "D:/Music2/b.flac")
        add_path(session, third, "E:/Music/c.flac")
        session.commit()

    report = relocate_paths(session_factory, old_prefix="D:/Music", new_prefix="E:/Music")

    assert len(report.changes) == 1
    assert report.changes[0].new == "e:/music/a.flac"
    with session_factory() as session:
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
        assert "e:/music/a.flac" in values
        assert "d:/music2/b.flac" in values
        assert "e:/music/c.flac" in values


def test_relocate_repairs_a_non_canonical_value(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        track = insert_track(session, "a" * 32, "One")
        add_path(session, track, "D:\\Music\\A.FLAC", canonical=False)
        session.commit()

    relocate_paths(session_factory, old_prefix="D:/Music", new_prefix="E:/Music")

    with session_factory() as session:
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
        assert values == {"e:/music/a.flac"}


def test_relocate_dry_run_does_not_write(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        track = insert_track(session, "a" * 32, "One")
        add_path(session, track, "D:/Music/a.flac")
        session.commit()

    report = relocate_paths(
        session_factory, old_prefix="D:/Music", new_prefix="E:/Music", dry_run=True
    )

    assert report.dry_run is True
    assert len(report.changes) == 1
    with session_factory() as session:
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
        assert values == {"d:/music/a.flac"}


def test_relocate_drops_a_duplicate_alias_on_the_same_track(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        track = insert_track(session, "a" * 32, "One")
        add_path(session, track, "D:/Music/a.flac")
        add_path(session, track, "E:/Music/a.flac")
        session.commit()

    report = relocate_paths(session_factory, old_prefix="D:/Music", new_prefix="E:/Music")

    assert report.changes == []
    assert len(report.removed_aliases) == 1
    with session_factory() as session:
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
        assert values == {"e:/music/a.flac"}


def test_relocate_aborts_on_a_collision_with_another_track(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        first = insert_track(session, "a" * 32, "One")
        second = insert_track(session, "b" * 32, "Two")
        add_path(session, first, "D:/Music/a.flac")
        add_path(session, second, "E:/Music/a.flac")
        session.commit()

    with pytest.raises(MaintenanceError, match="conflicting paths"):
        relocate_paths(session_factory, old_prefix="D:/Music", new_prefix="E:/Music")

    with session_factory() as session:
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
        assert values == {"d:/music/a.flac", "e:/music/a.flac"}


def test_merge_moves_segments_identities_and_sessions(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        source = insert_track(session, "a" * 32, "Song", artists="A")
        target = insert_track(
            session,
            "b" * 32,
            "Song",
            artists="A",
            album="Album",
            length_seconds=200.0,
        )
        add_path(session, source, "D:/Music/source.flac")
        add_path(session, target, "D:/Music/target.flac")
        add_segment(session, source, session_id="seg-1")
        add_segment(session, source, session_id="seg-2", listened=20.0)
        add_segment(session, target, session_id="seg-3", listened=30.0)
        add_open_session(session, source, "session-1")
        session.commit()

    report = merge_tracks(session_factory, source_selector="a" * 32, target_selector="b" * 32)

    assert report.segments == 2
    assert report.identities == 1
    assert report.sessions == 1
    with session_factory() as session:
        assert session.get(Track, "a" * 32) is None
        target = session.get(Track, "b" * 32)
        assert target is not None
        assert target.album == "Album"
        assert target.length_seconds == 200.0
        segments = session.scalars(select(PlaySegment)).all()
        assert len(segments) == 3
        assert all(segment.track_id == target.id for segment in segments)
        open_session = session.scalar(select(PlaySession))
        assert open_session is not None
        assert open_session.track_id == target.id
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
        assert values == {"d:/music/source.flac", "d:/music/target.flac"}


def test_merge_moves_fingerprints_and_drops_duplicate_algorithms(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        source = insert_track(session, "a" * 32, "Source")
        target = insert_track(session, "b" * 32, "Target")
        add_path(session, source, "D:/Music/source.flac")
        add_path(session, target, "D:/Music/target.flac")
        session.add(
            TrackFingerprint(
                track_id=source.id,
                algorithm="chromaprint-120",
                fingerprint="source-120",
                path="D:/Music/source.flac",
            )
        )
        session.add(
            TrackFingerprint(
                track_id=source.id,
                algorithm="chromaprint-90",
                fingerprint="source-90",
                path="D:/Music/source.flac",
            )
        )
        session.add(
            TrackFingerprint(
                track_id=target.id,
                algorithm="chromaprint-120",
                fingerprint="target-120",
                path="D:/Music/target.flac",
            )
        )
        session.commit()

    report = merge_tracks(session_factory, source_selector="a" * 32, target_selector="b" * 32)

    assert report.fingerprints == 2
    assert report.fingerprints_dropped == 1
    with session_factory() as session:
        rows = session.scalars(select(TrackFingerprint)).all()
        by_algorithm = {row.algorithm: row for row in rows}
        assert set(by_algorithm) == {"chromaprint-120", "chromaprint-90"}
        assert by_algorithm["chromaprint-120"].track_id == "b" * 32
        assert by_algorithm["chromaprint-120"].fingerprint == "target-120"
        assert by_algorithm["chromaprint-90"].track_id == "b" * 32
        assert by_algorithm["chromaprint-90"].fingerprint == "source-90"


def test_merge_fills_missing_metadata_from_the_source(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        source = insert_track(
            session, "a" * 32, "Source", artists="A", album="From source", length_seconds=123.0
        )
        target = insert_track(session, "b" * 32, "Target", artists="A")
        add_path(session, source, "D:/Music/source.flac")
        add_path(session, target, "D:/Music/target.flac")
        session.commit()

    merge_tracks(
        session_factory,
        source_selector="D:/Music/source.flac",
        target_selector="D:/Music/target.flac",
    )

    with session_factory() as session:
        target = session.get(Track, "b" * 32)
        assert target is not None
        assert target.title == "Target"
        assert target.album == "From source"
        assert target.length_seconds == 123.0


def test_merge_dry_run_does_not_write(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        source = insert_track(session, "a" * 32, "One")
        target = insert_track(session, "b" * 32, "Two")
        add_path(session, source, "D:/Music/source.flac")
        add_path(session, target, "D:/Music/target.flac")
        add_segment(session, source, session_id="seg-1")
        session.commit()

    report = merge_tracks(
        session_factory, source_selector="a" * 32, target_selector="b" * 32, dry_run=True
    )

    assert report.dry_run is True
    assert report.segments == 1
    with session_factory() as session:
        assert session.get(Track, "a" * 32) is not None
        segment = session.scalar(select(PlaySegment))
        assert segment is not None
        assert segment.track_id == "a" * 32


def test_merge_rejects_two_open_sessions(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        source = insert_track(session, "a" * 32, "One")
        target = insert_track(session, "b" * 32, "Two")
        add_open_session(session, source, "session-1")
        add_open_session(session, target, "session-2")
        session.commit()

    with pytest.raises(MaintenanceError, match="open sessions"):
        merge_tracks(session_factory, source_selector="a" * 32, target_selector="b" * 32)


def test_merge_rejects_the_same_track(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        track = insert_track(session, "a" * 32, "One")
        add_path(session, track, "D:/Music/one.flac")
        session.commit()

    with pytest.raises(MaintenanceError, match="same track"):
        merge_tracks(session_factory, source_selector="a" * 32, target_selector="a" * 32)
