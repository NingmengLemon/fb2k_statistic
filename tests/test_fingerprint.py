from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import PlaySegment, Track, TrackFingerprint, TrackIdentity
from fb2k_statistic.errors import Fb2kStatisticError
from fb2k_statistic.fingerprint import (
    FingerprintError,
    FpcalcResult,
    FpcalcRunner,
    ScanReport,
    find_duplicate_groups,
    render_groups,
    scan_library,
)


class FakeRunner:
    algorithm = "chromaprint-120"

    def __init__(self, results: dict[str, FpcalcResult | Exception]) -> None:
        self.results = results
        self.calls: list[Path] = []

    def available(self) -> bool:
        return True

    def fingerprint(self, path: Path) -> FpcalcResult:
        self.calls.append(path)
        result = self.results[str(path)]
        if isinstance(result, Exception):
            raise result
        return result


def add_track(
    session: Session, track_id: str, path: Path, *, title: str = "Song", artists: str = "A"
) -> None:
    session.add(Track(id=track_id, title=title, artists=artists))
    session.add(TrackIdentity(track_id=track_id, kind="path", value=str(path)))


def make_track_file(session_factory: sessionmaker[Session], tmp_path: Path) -> tuple[str, Path]:
    path = tmp_path / "song.flac"
    path.write_bytes(b"audio")
    track_id = "a" * 32
    with session_factory() as session:
        add_track(session, track_id, path)
        session.commit()
    return track_id, path


def test_scan_writes_and_then_skips_an_unchanged_file(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    track_id, path = make_track_file(session_factory, tmp_path)
    runner = FakeRunner({str(path): FpcalcResult("fingerprint-1", 200.0)})

    report = scan_library(session_factory, runner, limit=None)

    assert report.scanned == 1
    assert report.skipped == 0
    assert report.failed == []
    with session_factory() as session:
        row = session.scalar(select(TrackFingerprint))
        assert row is not None
        assert row.track_id == track_id
        assert row.fingerprint == "fingerprint-1"
        assert row.duration_seconds == 200.0
        assert row.path == str(path)
        assert row.file_size == 5

    second = FakeRunner({})
    report = scan_library(session_factory, second, limit=None)

    assert report.scanned == 0
    assert report.skipped == 1
    assert second.calls == []


def test_changed_file_is_rescanned_and_updated(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    _, path = make_track_file(session_factory, tmp_path)
    scan_library(session_factory, FakeRunner({str(path): FpcalcResult("old", 200.0)}), limit=None)

    path.write_bytes(b"audio with new content")
    runner = FakeRunner({str(path): FpcalcResult("new", 200.0)})
    report = scan_library(session_factory, runner, limit=None)

    assert report.scanned == 1
    with session_factory() as session:
        rows = session.scalars(select(TrackFingerprint)).all()
        assert len(rows) == 1
        assert rows[0].fingerprint == "new"


def test_force_rescans_even_when_the_file_is_unchanged(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    _, path = make_track_file(session_factory, tmp_path)
    scan_library(session_factory, FakeRunner({str(path): FpcalcResult("one", 200.0)}), limit=None)

    runner = FakeRunner({str(path): FpcalcResult("two", 200.0)})
    report = scan_library(session_factory, runner, limit=None, force=True)

    assert report.scanned == 1
    assert len(runner.calls) == 1


def test_failures_do_not_stop_the_batch(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    good = tmp_path / "good.flac"
    bad = tmp_path / "bad.flac"
    missing = tmp_path / "missing.flac"
    good.write_bytes(b"good")
    bad.write_bytes(b"bad")
    with session_factory() as session:
        add_track(session, "a" * 32, good)
        add_track(session, "b" * 32, bad)
        add_track(session, "c" * 32, missing)
        session.commit()

    runner = FakeRunner(
        {
            str(good): FpcalcResult("good-print", 100.0),
            str(bad): FingerprintError("decoder failed"),
        }
    )

    report = scan_library(session_factory, runner, limit=None)

    assert report.scanned == 1
    assert report.pending == 3
    assert {failure.track_id for failure in report.failed} == {"b" * 32, "c" * 32}
    reasons = {failure.track_id: failure.reason for failure in report.failed}
    assert "decoder failed" in reasons["b" * 32]
    assert "file not found" in reasons["c" * 32]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(TrackFingerprint)) == 1


def test_dry_run_reads_nothing(session_factory: sessionmaker[Session], tmp_path: Path) -> None:
    track_id, path = make_track_file(session_factory, tmp_path)
    runner = FakeRunner({str(path): FpcalcResult("print", 200.0)})

    report = scan_library(session_factory, runner, limit=None, dry_run=True)

    assert report.dry_run is True
    assert report.pending == 1
    assert report.scanned == 0
    assert runner.calls == []
    with session_factory() as session:
        assert session.scalar(select(TrackFingerprint)) is None
        assert session.get(Track, track_id) is not None


def test_limit_stops_after_the_requested_count(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    paths = []
    with session_factory() as session:
        for index in range(3):
            path = tmp_path / f"{index}.flac"
            path.write_bytes(b"audio")
            paths.append(path)
            add_track(session, f"{index}" * 32, path)
        session.commit()

    runner = FakeRunner(
        {str(path): FpcalcResult(f"print-{index}", 100.0) for index, path in enumerate(paths)}
    )
    report = scan_library(session_factory, runner, limit=2)

    assert report.scanned == 2
    assert len(runner.calls) == 2


def test_since_filters_by_the_last_play(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    recent = tmp_path / "recent.flac"
    old = tmp_path / "old.flac"
    recent.write_bytes(b"recent")
    old.write_bytes(b"old")
    with session_factory() as session:
        add_track(session, "a" * 32, recent)
        add_track(session, "b" * 32, old)
        session.add(
            PlaySegment(
                id="s1",
                track_id="a" * 32,
                started_at=datetime(2026, 1, 2, 12, 0, 0),
                listened_seconds=10.0,
                end_reason="pause",
            )
        )
        session.add(
            PlaySegment(
                id="s2",
                track_id="b" * 32,
                started_at=datetime(2025, 12, 1, 12, 0, 0),
                listened_seconds=10.0,
                end_reason="pause",
            )
        )
        session.commit()

    runner = FakeRunner({str(recent): FpcalcResult("recent-print", 100.0)})
    report = scan_library(session_factory, runner, since=datetime(2026, 1, 1), limit=None)

    assert report.scanned == 1
    assert [path.name for path in runner.calls] == ["recent.flac"]


def test_duplicate_groups_require_equal_fingerprints_and_close_durations(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    durations = {
        "a" * 32: (200.0, "same"),
        "b" * 32: (201.0, "same"),
        "c" * 32: (200.0, "other"),
        "d" * 32: (100.0, "far"),
        "e" * 32: (110.0, "far"),
    }
    with session_factory() as session:
        for track_id, (duration, fingerprint) in durations.items():
            path = tmp_path / f"{track_id[0]}.flac"
            add_track(session, track_id, path, title=f"Song {track_id[0]}", artists="A|B")
            session.add(
                TrackFingerprint(
                    track_id=track_id,
                    algorithm="chromaprint-120",
                    fingerprint=fingerprint,
                    duration_seconds=duration,
                    path=str(path),
                )
            )
        session.commit()

    groups = find_duplicate_groups(
        session_factory, algorithm="chromaprint-120", duration_tolerance=2.0
    )

    assert len(groups) == 1
    assert len(groups[0].members) == 2
    assert groups[0].members[0].artists == ["A", "B"]
    assert "duplicate groups: 1" in render_groups(groups)


def test_singletons_are_not_groups(session_factory: sessionmaker[Session], tmp_path: Path) -> None:
    with session_factory() as session:
        add_track(session, "a" * 32, tmp_path / "a.flac")
        session.add(
            TrackFingerprint(
                track_id="a" * 32,
                algorithm="chromaprint-120",
                fingerprint="only",
                duration_seconds=100.0,
                path=str(tmp_path / "a.flac"),
            )
        )
        session.commit()

    assert find_duplicate_groups(session_factory, algorithm="chromaprint-120") == []
    assert render_groups([]) == "no duplicate groups"


def test_fpcalc_parses_json(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runner = FpcalcRunner("fpcalc")
    monkeypatch.setattr(runner, "resolve", lambda: "fpcalc")
    calls: list[list[str]] = []

    class Completed:
        returncode = 0
        stdout = '{"duration": 201.5, "fingerprint": "ABC-123"}'
        stderr = ""

    def fake_run(command, **kwargs):
        calls.append(command)
        return Completed()

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = runner.fingerprint(tmp_path / "song.flac")

    assert result.fingerprint == "ABC-123"
    assert result.duration_seconds == 201.5
    assert calls[0][1:5] == ["-json", "-length", "120", str(tmp_path / "song.flac")]


def test_fpcalc_reports_failures(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runner = FpcalcRunner("fpcalc")
    monkeypatch.setattr(runner, "resolve", lambda: "fpcalc")

    class Failed:
        returncode = 1
        stdout = ""
        stderr = "ERROR: could not open the input file"

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: Failed())
    with pytest.raises(FingerprintError, match="could not open"):
        runner.fingerprint(tmp_path / "song.flac")

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 1, "", "ERROR: broken"),
    )
    with pytest.raises(FingerprintError, match="broken"):
        runner.fingerprint(tmp_path / "song.flac")


def test_fpcalc_reports_timeout_and_bad_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runner = FpcalcRunner("fpcalc", timeout=0.01)
    monkeypatch.setattr(runner, "resolve", lambda: "fpcalc")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("fpcalc", 0.01)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(FingerprintError, match="timed out"):
        runner.fingerprint(tmp_path / "song.flac")

    class Bad:
        returncode = 0
        stdout = "not json"
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: Bad())
    with pytest.raises(FingerprintError, match="invalid JSON"):
        runner.fingerprint(tmp_path / "song.flac")


def test_missing_fpcalc_is_reported() -> None:
    runner = FpcalcRunner("fb2k-statistic-no-such-fpcalc")

    assert runner.available() is False
    with pytest.raises(FingerprintError, match="not found"):
        runner.fingerprint(Path("song.flac"))


def test_scan_report_serializes_the_pending_count() -> None:
    report = ScanReport(algorithm="chromaprint-120", pending=3, scanned=2, dry_run=True)

    assert report.to_dict()["pending"] == 3


def test_fingerprint_error_is_an_application_error() -> None:
    assert issubclass(FingerprintError, Fb2kStatisticError)
