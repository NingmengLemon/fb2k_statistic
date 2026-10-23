"""Liveness file written by the collector.

The file is a monitoring interface, not state: it is replaced atomically and
may be missing at any time. ``status`` treats a missing file as "never started"
and a stale one as "not running cleanly".
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import mkstemp

RUNNING = "running"
STOPPED = "stopped"


@dataclass(frozen=True, slots=True)
class Heartbeat:
    """One observation of the collector's liveness file."""

    pid: int
    state: str
    started_at: datetime
    updated_at: datetime
    version: str


def write_heartbeat(
    path: Path,
    *,
    state: str,
    started_at: datetime,
    version: str,
    now: datetime | None = None,
    pid: int | None = None,
) -> Heartbeat:
    """Atomically replace the heartbeat file and return what was written."""
    heartbeat = Heartbeat(
        pid=pid if pid is not None else os.getpid(),
        state=state,
        started_at=_as_utc(started_at),
        updated_at=_as_utc(now or datetime.now(UTC)),
        version=version,
    )
    payload = {
        "pid": heartbeat.pid,
        "state": heartbeat.state,
        "started_at": heartbeat.started_at.isoformat(),
        "updated_at": heartbeat.updated_at.isoformat(),
        "version": heartbeat.version,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        _replace_with_retry(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return heartbeat


def _replace_with_retry(source: str, target: Path) -> None:
    """Replace the heartbeat, tolerating a reader that briefly blocks delete.

    Windows refuses the rename while another process holds the file without
    delete sharing; a short retry is enough because readers close quickly.
    """
    for attempt in range(3):
        try:
            os.replace(source, target)
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(0.01)
        else:
            return


def read_heartbeat(path: Path | None) -> Heartbeat | None:
    """Read the heartbeat file, returning ``None`` when it is absent or broken."""
    if path is None:
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return Heartbeat(
            pid=int(payload["pid"]),
            state=str(payload["state"]),
            started_at=_parse(payload["started_at"]),
            updated_at=_parse(payload["updated_at"]),
            version=str(payload.get("version", "")),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def heartbeat_age(heartbeat: Heartbeat, *, now: datetime | None = None) -> float:
    """Seconds since the collector last refreshed the file."""
    current = _as_utc(now or datetime.now(UTC))
    return max(0.0, (current - heartbeat.updated_at).total_seconds())


def _parse(value: object) -> datetime:
    return _as_utc(datetime.fromisoformat(str(value)))


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
