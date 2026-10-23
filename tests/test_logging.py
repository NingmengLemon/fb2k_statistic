from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from fb2k_statistic.logging_setup import configure_logging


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
