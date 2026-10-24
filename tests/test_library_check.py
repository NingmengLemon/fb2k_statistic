from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import Track, TrackFingerprint, TrackIdentity
from fb2k_statistic.library.check import check_library
from fb2k_statistic.library.reader import FileTags


class FakeReader:
    available = True

    def __init__(self, tags: dict[str, FileTags | None], *, allowed: bool = True) -> None:
        self.tags = tags
        self._allowed = allowed

    def allowed(self, path: str | None) -> bool:
        return self._allowed

    def read(self, path: str | None) -> FileTags | None:
        return self.tags.get(path or "")

    async def read_async(self, path: str | None) -> FileTags | None:
        return self.read(path)


def add_track(
    session: Session,
    track_id: str,
    path: Path,
    *,
    title: str = "Song",
    artists: str = "A",
    album: str | None = "Album",
    length: float | None = 200.0,
) -> None:
    session.add(
        Track(
            id=track_id,
            title=title,
            artists=artists,
            album=album,
            length_seconds=length,
        )
    )
    session.add(TrackIdentity(track_id=track_id, kind="path", value=str(path)))


def test_check_reports_every_problem_kind(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    matching = tmp_path / "matching.mp3"
    differing = tmp_path / "differing.mp3"
    unreadable = tmp_path / "unreadable.mp3"
    without_tags = tmp_path / "without-tags.mp3"
    missing = tmp_path / "missing.mp3"
    for path in (matching, differing, unreadable, without_tags):
        path.write_bytes(b"")

    with session_factory() as session:
        add_track(session, "a" * 32, matching)
        add_track(session, "b" * 32, differing)
        add_track(session, "c" * 32, unreadable)
        add_track(session, "d" * 32, without_tags)
        add_track(session, "e" * 32, missing)
        session.commit()

    reader = FakeReader(
        {
            str(matching): FileTags(str(matching), "Song", ("A",), "Album", 200.0),
            str(differing): FileTags(str(differing), "Different", ("A",), "Album", 200.0),
            str(unreadable): None,
            str(without_tags): FileTags(str(without_tags), None, (), None, None),
        }
    )

    report = check_library(session_factory, reader, limit=None)

    assert report.checked == 5
    assert [check.track_id for check in report.missing] == ["e" * 32]
    assert [check.track_id for check in report.unreadable] == ["c" * 32]
    assert [check.track_id for check in report.without_tags] == ["d" * 32]
    assert [check.track_id for check in report.differing] == ["b" * 32]
    assert report.differing[0].differences[0].field == "title"
    assert report.problems == 4
    assert report.to_dict()["problems"] == 4


def test_limit_stops_after_the_requested_count(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        for index in range(3):
            path = tmp_path / f"{index}.mp3"
            path.write_bytes(b"")
            add_track(session, f"{index}" * 32, path)
        session.commit()

    report = check_library(
        session_factory,
        FakeReader({}),
        limit=2,
    )

    assert report.checked == 2


def test_paths_outside_the_roots_are_skipped(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        path = tmp_path / "song.mp3"
        path.write_bytes(b"")
        add_track(session, "a" * 32, path)
        session.commit()

    report = check_library(session_factory, FakeReader({}, allowed=False), limit=None)

    assert report.checked == 0
    assert report.skipped == 1


def test_report_renders_without_details_for_a_clean_library(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        path = tmp_path / "song.mp3"
        path.write_bytes(b"")
        add_track(session, "a" * 32, path)
        session.commit()

    report = check_library(
        session_factory,
        FakeReader({str(path): FileTags(str(path), "Song", ("A",), "Album", 200.0)}),
        limit=None,
    )

    assert report.problems == 0
    assert "checked: 1" in report.render()


def test_file_changed_since_the_fingerprint_scan_is_reported(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    path = tmp_path / "song.mp3"
    path.write_bytes(b"audio")
    with session_factory() as session:
        add_track(session, "a" * 32, path)
        session.add(
            TrackFingerprint(
                track_id="a" * 32,
                algorithm="chromaprint-120",
                fingerprint="old",
                duration_seconds=200.0,
                path=str(path),
                file_mtime_ns=1,
                file_size=1,
            )
        )
        session.commit()

    report = check_library(
        session_factory,
        FakeReader({str(path): FileTags(str(path), "Song", ("A",), "Album", 200.0)}),
        limit=None,
    )

    assert [check.track_id for check in report.file_changed] == ["a" * 32]
    assert report.problems == 1


def test_unchanged_file_with_a_matching_baseline_is_clean(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    path = tmp_path / "song.mp3"
    path.write_bytes(b"audio")
    stat = path.stat()
    with session_factory() as session:
        add_track(session, "a" * 32, path)
        session.add(
            TrackFingerprint(
                track_id="a" * 32,
                algorithm="chromaprint-120",
                fingerprint="current",
                duration_seconds=200.0,
                path=str(path),
                file_mtime_ns=stat.st_mtime_ns,
                file_size=stat.st_size,
            )
        )
        session.commit()

    report = check_library(
        session_factory,
        FakeReader({str(path): FileTags(str(path), "Song", ("A",), "Album", 200.0)}),
        limit=None,
    )

    assert report.file_changed == []
    assert report.problems == 0
