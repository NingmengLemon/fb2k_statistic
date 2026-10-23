from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from fb2k_statistic.logging_setup import configure_logging, read_last_error


@pytest.fixture(autouse=True)
def reset_logging() -> Iterator[None]:
    yield
    configure_logging("INFO")


def test_file_logging_writes_messages(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"

    configure_logging("INFO", log_file, max_bytes=1024, backup_count=1)
    logging.getLogger("fb2k_statistic.test").info("hello log")

    assert "hello log" in log_file.read_text(encoding="utf-8")


def test_rotation_keeps_backups(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"

    configure_logging("INFO", log_file, max_bytes=200, backup_count=2)
    logger = logging.getLogger("fb2k_statistic.rotation")
    for index in range(30):
        logger.info("line %d %s", index, "x" * 50)

    assert log_file.exists()
    assert (tmp_path / "app.log.1").exists()
    assert (tmp_path / "app.log.2").exists()
    assert not (tmp_path / "app.log.3").exists()


def test_read_last_error_returns_the_newest_entry(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    log_file.write_text(
        "2026-01-01 10:00:00 ERROR   fb2k_statistic.a: first failure\n"
        "2026-01-01 10:01:00 INFO    fb2k_statistic.a: still running\n"
        "2026-01-01 10:02:00 WARNING fb2k_statistic.a: careful\n"
        "2026-01-01 10:03:00 CRITICAL fb2k_statistic.a: second failure\n",
        encoding="utf-8",
    )

    assert read_last_error(log_file) == (
        "2026-01-01 10:03:00 CRITICAL fb2k_statistic.a: second failure"
    )


def test_read_last_error_returns_none_without_errors(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    log_file.write_text("2026-01-01 10:00:00 INFO    fb2k_statistic.a: fine\n", encoding="utf-8")

    assert read_last_error(log_file) is None


def test_read_last_error_falls_back_to_a_warning(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    log_file.write_text(
        "2026-01-01 10:00:00 INFO    fb2k_statistic.a: fine\n"
        "2026-01-01 10:01:00 WARNING fb2k_statistic.a: stream failed\n",
        encoding="utf-8",
    )

    assert read_last_error(log_file) == (
        "2026-01-01 10:01:00 WARNING fb2k_statistic.a: stream failed"
    )


def test_read_last_error_prefers_errors_over_newer_warnings(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    log_file.write_text(
        "2026-01-01 10:00:00 ERROR   fb2k_statistic.a: migration failed\n"
        "2026-01-01 10:01:00 WARNING fb2k_statistic.a: retrying\n",
        encoding="utf-8",
    )

    assert read_last_error(log_file) == (
        "2026-01-01 10:00:00 ERROR   fb2k_statistic.a: migration failed"
    )


def test_read_last_error_ignores_missing_files(tmp_path: Path) -> None:
    assert read_last_error(None) is None
    assert read_last_error(tmp_path / "missing.log") is None


def test_read_last_error_reads_only_the_tail(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    log_file.write_text(
        "2026-01-01 10:00:00 ERROR   fb2k_statistic.a: old failure\n"
        "2026-01-01 10:01:00 INFO    fb2k_statistic.a: " + "x" * 400 + "\n",
        encoding="utf-8",
    )

    assert read_last_error(log_file, tail_bytes=100) is None
