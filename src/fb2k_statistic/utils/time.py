"""Time helpers."""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    """Naive UTC timestamp; SQLite does not preserve time zone information."""
    return datetime.now(UTC).replace(tzinfo=None)


def from_epoch(seconds: float) -> datetime:
    """Convert a Unix timestamp to a naive UTC datetime."""
    return datetime.fromtimestamp(seconds, UTC).replace(tzinfo=None)


def local_midnight_utc(now: datetime) -> datetime:
    """Return the most recent local midnight as a naive UTC datetime.

    Statistics are grouped by the local day, while segments are stored in UTC.
    ``now`` must be timezone-aware.
    """
    local = now.astimezone()
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(UTC).replace(tzinfo=None)
