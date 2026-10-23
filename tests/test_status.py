from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from fb2k_statistic.config import Settings
from fb2k_statistic.db.engine import create_db_engine
from fb2k_statistic.db.migrations import SCHEMA_VERSION, upgrade_schema
from fb2k_statistic.db.models import PlaySegment
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.domain import OpenPlaySession, TrackMetadata
from fb2k_statistic.heartbeat import RUNNING, STOPPED, write_heartbeat
from fb2k_statistic.status import collect_status, render_status
from fb2k_statistic.utils.time import local_midnight_utc

NOW = datetime(2026, 10, 23, 12, 0, 0, tzinfo=UTC)


def make_settings(
    db_path: Path,
    *,
    log_file: str | None = None,
    heartbeat_interval: float = 30.0,
) -> Settings:
    return Settings(
        api_root="http://127.0.0.1:1/api",
        database_url=f"sqlite:///{db_path}",
        log_file=log_file,
        heartbeat_interval=heartbeat_interval,
    )


def test_missing_database_and_heartbeat(tmp_path: Path) -> None:
    report = collect_status(make_settings(tmp_path / "status.db"), None, now=NOW)

    assert report.collector.state == "not running"
    assert report.database.exists is False
    assert report.database.schema_version == 0
    assert report.errors == []
    rendered = render_status(report)
    assert "collector: not running" in rendered
    assert "config: built-in defaults" in rendered
    assert "database does not exist yet" in rendered


def test_running_collector_is_detected(tmp_path: Path) -> None:
    db_path = tmp_path / "status.db"
    write_heartbeat(
        db_path.with_name("status.db.heartbeat"),
        state=RUNNING,
        started_at=NOW - timedelta(minutes=5),
        version="0.3.0",
        now=NOW,
    )

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.collector.state == "running"
    assert report.collector.pid == os.getpid()
    assert report.collector.process_alive is True
    assert report.collector.heartbeat_age_seconds == 0.0
    assert "collector: running" in render_status(report)


def test_stale_heartbeat_is_reported(tmp_path: Path) -> None:
    db_path = tmp_path / "status.db"
    write_heartbeat(
        db_path.with_name("status.db.heartbeat"),
        state=RUNNING,
        started_at=NOW - timedelta(minutes=5),
        version="0.3.0",
        now=NOW,
    )

    report = collect_status(make_settings(db_path), None, now=NOW + timedelta(minutes=10))

    assert report.collector.state == "stale"


def test_stopped_heartbeat_is_reported(tmp_path: Path) -> None:
    db_path = tmp_path / "status.db"
    write_heartbeat(
        db_path.with_name("status.db.heartbeat"),
        state=STOPPED,
        started_at=NOW - timedelta(minutes=5),
        version="0.3.0",
        now=NOW,
    )

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.collector.state == "stopped"


def test_dead_process_with_a_fresh_heartbeat_is_stale(tmp_path: Path) -> None:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    pid = process.pid
    process.wait()
    db_path = tmp_path / "status.db"
    write_heartbeat(
        db_path.with_name("status.db.heartbeat"),
        state=RUNNING,
        started_at=NOW - timedelta(minutes=5),
        version="0.3.0",
        now=NOW,
        pid=pid,
    )

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.collector.process_alive is False
    assert report.collector.state == "stale"


def test_database_summary_uses_the_local_day_boundary(db_path: Path, session_factory) -> None:
    midnight = local_midnight_utc(NOW)
    with session_factory() as session:
        repository = TrackRepository(session)
        track = repository.get_or_create(
            TrackMetadata(
                title="Song",
                artists=("A", "B"),
                album="Album",
                path="D:/Music/song.flac",
            )
        )
        session.add(
            PlaySegment(
                id="seg-1",
                track_id=track.id,
                started_at=midnight + timedelta(hours=1),
                listened_seconds=120.0,
                start_position=0.0,
                end_position=120.0,
                end_reason="pause",
            )
        )
        session.add(
            PlaySegment(
                id="seg-2",
                track_id=track.id,
                started_at=midnight - timedelta(hours=1),
                listened_seconds=60.0,
                start_position=0.0,
                end_position=60.0,
                end_reason="stop",
            )
        )
        session.commit()

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.database.schema_version == SCHEMA_VERSION
    assert report.database.tracks == 1
    assert report.database.segments == 2
    assert report.database.segments_today == 1
    assert report.database.listened_hours == pytest.approx(0.05)
    assert report.database.listened_hours_today == pytest.approx(0.03)
    assert report.database.last_segment is not None
    assert report.database.last_segment.title == "Song"
    assert report.database.last_segment.artists == ["A", "B"]


def test_interrupted_session_is_reported(db_path: Path, session_factory) -> None:
    with session_factory() as session:
        TrackRepository(session).save_session(
            OpenPlaySession(
                id="session-1",
                metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
                started_at=NOW.replace(tzinfo=None) - timedelta(minutes=1),
                start_position=0.0,
                listened_seconds=60.0,
                last_position=60.0,
                last_seen=NOW.replace(tzinfo=None),
            )
        )
        session.commit()

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert len(report.database.open_sessions) == 1
    assert report.database.open_sessions[0].title == "Song"
    assert "interrupted: A - Song" in render_status(report)


def test_running_collector_session_is_current(db_path: Path, session_factory) -> None:
    with session_factory() as session:
        TrackRepository(session).save_session(
            OpenPlaySession(
                id="session-1",
                metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
                started_at=NOW.replace(tzinfo=None) - timedelta(minutes=1),
                start_position=0.0,
                listened_seconds=60.0,
                last_position=60.0,
                last_seen=NOW.replace(tzinfo=None),
            )
        )
        session.commit()
    write_heartbeat(
        db_path.with_name("test.db.heartbeat"),
        state=RUNNING,
        started_at=NOW - timedelta(minutes=5),
        version="0.3.0",
        now=NOW,
    )

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.collector.state == "running"
    assert "current: A - Song" in render_status(report)


def test_pending_stop_and_last_problem_are_reported(tmp_path: Path, db_path: Path) -> None:
    db_path.with_name("test.db.stop").touch()
    log_file = tmp_path / "status.log"
    log_file.write_text(
        "2026-10-23 20:00:00 WARNING fb2k_statistic.collector: stream failed\n",
        encoding="utf-8",
    )

    report = collect_status(make_settings(db_path, log_file=str(log_file)), None, now=NOW)

    assert report.pending_stop is True
    assert report.last_problem is not None
    assert "stream failed" in report.last_problem


def test_older_schema_is_reported_as_an_error(db_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{db_path}")
    upgrade_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE schema_version SET version = 1")
    engine.dispose()

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.database.schema_version == 1
    assert report.errors
    assert "db upgrade" in report.errors[0]


def test_legacy_schema_is_reported_as_legacy(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE musicitem (id VARCHAR PRIMARY KEY, title VARCHAR)")
    engine.dispose()

    report = collect_status(make_settings(db_path), None, now=NOW)

    assert report.errors
    assert "migrate-legacy" in report.errors[0]
