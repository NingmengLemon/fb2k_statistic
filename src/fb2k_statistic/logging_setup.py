"""Logging setup shared by the CLI commands."""

from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"
_ERROR_LEVELS = frozenset({"ERROR", "CRITICAL"})
_LINE_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} (DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+.*$"
)
_MAX_ERROR_LENGTH = 400


def configure_logging(
    level: str = "INFO",
    log_file: Path | None = None,
    *,
    max_bytes: int = 5_000_000,
    backup_count: int = 3,
) -> None:
    """Configure root logging once, for either console or console plus file.

    Under pythonw ``sys.stderr`` is ``None``; adding a stream handler would make
    every log call emit a logging error, so it is only added when a console is
    actually attached.
    """
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                log_file,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
        )
    if not handlers:
        handlers.append(logging.NullHandler())

    logging.basicConfig(
        level=level.upper(),
        format=_FORMAT,
        datefmt=_DATEFMT,
        handlers=handlers,
        force=True,
    )
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


def read_last_error(log_file: Path | None, *, tail_bytes: int = 262_144) -> str | None:
    """Return the last ERROR or CRITICAL line in the current log file.

    Only the tail is read so that a large log does not end up in memory. A
    rotated ``.1`` file is not consulted: it is older than the current one.
    """
    if log_file is None:
        return None
    try:
        with log_file.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - tail_bytes))
            raw = handle.read()
    except OSError:
        return None

    text = raw.decode("utf-8", errors="replace")
    if size > tail_bytes:
        _, separator, text = text.partition("\n")
        if not separator:
            return None

    last: str | None = None
    for line in text.splitlines():
        match = _LINE_PATTERN.match(line)
        if match and match.group(1) in _ERROR_LEVELS:
            last = line.strip()[:_MAX_ERROR_LENGTH]
    return last
