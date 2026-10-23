from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from fb2k_statistic.heartbeat import (
    RUNNING,
    STOPPED,
    Heartbeat,
    heartbeat_age,
    read_heartbeat,
    write_heartbeat,
)

NOW = datetime(2026, 10, 23, 12, 0, 0, tzinfo=UTC)


def test_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "db.heartbeat"
    started = NOW - timedelta(hours=1)

    written = write_heartbeat(path, state=RUNNING, started_at=started, version="1.2.3", now=NOW)
    loaded = read_heartbeat(path)

    assert loaded == written
    assert loaded is not None
    assert loaded.state == RUNNING
    assert loaded.version == "1.2.3"
    assert loaded.pid > 0
    assert loaded.started_at == started
    assert loaded.updated_at == NOW


def test_stopped_state_is_preserved(tmp_path: Path) -> None:
    path = tmp_path / "db.heartbeat"
    write_heartbeat(path, state=STOPPED, started_at=NOW, version="1.2.3", now=NOW)

    loaded = read_heartbeat(path)
    assert loaded is not None
    assert loaded.state == STOPPED


def test_write_leaves_no_temporary_files(tmp_path: Path) -> None:
    path = tmp_path / "db.heartbeat"
    write_heartbeat(path, state=RUNNING, started_at=NOW, version="1.2.3", now=NOW)

    assert [entry.name for entry in tmp_path.iterdir()] == ["db.heartbeat"]


def test_missing_and_malformed_files_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "db.heartbeat"

    assert read_heartbeat(None) is None
    assert read_heartbeat(path) is None

    path.write_text("{not json", encoding="utf-8")
    assert read_heartbeat(path) is None

    path.write_text('{"pid": "abc", "state": "running"}', encoding="utf-8")
    assert read_heartbeat(path) is None


def test_age_is_clamped_at_zero() -> None:
    heartbeat = Heartbeat(
        pid=1,
        state=RUNNING,
        started_at=NOW,
        updated_at=NOW,
        version="1.2.3",
    )

    assert heartbeat_age(heartbeat, now=NOW + timedelta(seconds=30)) == pytest.approx(30.0)
    assert heartbeat_age(heartbeat, now=NOW - timedelta(seconds=30)) == 0.0
