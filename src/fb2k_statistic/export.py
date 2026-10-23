"""Stable export contract for downstream consumers.

Each play is one record with a fixed field set. The export is streamed so a
multi-year database can be written without loading every row into memory.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TextIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from fb2k_statistic.db.migrations import SCHEMA_VERSION
from fb2k_statistic.db.models import PlaySegment, Track

EXPORT_FIELDS = (
    "segment_id",
    "track_id",
    "played_at",
    "listened_seconds",
    "completion",
    "seeked",
    "title",
    "artists",
    "album",
    "source",
    "schema_version",
)


@dataclass(frozen=True, slots=True)
class PlayRecord:
    """One exported play, independent of the database layout."""

    segment_id: str
    track_id: str
    played_at: str
    listened_seconds: float
    completion: float | None
    seeked: bool
    title: str
    artists: list[str]
    album: str | None
    source: str
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, object]:
        return {
            "segment_id": self.segment_id,
            "track_id": self.track_id,
            "played_at": self.played_at,
            "listened_seconds": self.listened_seconds,
            "completion": self.completion,
            "seeked": self.seeked,
            "title": self.title,
            "artists": self.artists,
            "album": self.album,
            "source": self.source,
            "schema_version": self.schema_version,
        }


def iter_play_records(
    session: Session,
    *,
    artist_join: str = "|",
    since: datetime | None = None,
    until: datetime | None = None,
    chunk_size: int = 1000,
) -> Iterator[PlayRecord]:
    """Yield plays in chronological order, optionally bounded by UTC times."""
    statement = (
        select(PlaySegment, Track)
        .join(Track, PlaySegment.track_id == Track.id)
        .order_by(PlaySegment.started_at, PlaySegment.id)
    )
    if since is not None:
        statement = statement.where(PlaySegment.started_at >= since)
    if until is not None:
        statement = statement.where(PlaySegment.started_at < until)

    result = session.execute(statement).yield_per(chunk_size)
    for segment, track in result:
        yield _record(segment, track, artist_join=artist_join)


def write_jsonl(records: Iterable[PlayRecord], stream: TextIO) -> int:
    count = 0
    for record in records:
        stream.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
        count += 1
    return count


def write_json_array(records: Iterable[PlayRecord], stream: TextIO) -> int:
    count = 0
    stream.write("[")
    for record in records:
        if count:
            stream.write(",")
        stream.write("\n  " + json.dumps(record.to_dict(), ensure_ascii=False))
        count += 1
    stream.write("\n]\n" if count else "]\n")
    return count


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO date or datetime into a naive UTC datetime.

    A bare date (``2026-10-01``) means UTC midnight, and an offset datetime is
    converted to UTC. Ambiguous input is rejected instead of guessed.
    """
    parsed = datetime.fromisoformat(value.strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _record(segment: PlaySegment, track: Track, *, artist_join: str) -> PlayRecord:
    artists = list(segment.artists_at_play or [])
    if not artists and track.artists:
        artists = [part for part in track.artists.split(artist_join) if part]

    length = segment.length_at_play
    if length is None:
        length = track.length_seconds
    completion = (
        float(segment.completion)
        if segment.completion is not None
        else _completion(segment.listened_seconds, length)
    )

    return PlayRecord(
        segment_id=segment.id,
        track_id=segment.track_id,
        played_at=_iso(segment.started_at),
        listened_seconds=round(float(segment.listened_seconds), 3),
        completion=round(completion, 6) if completion is not None else None,
        seeked=bool(segment.seeked),
        title=segment.title_at_play or track.title,
        artists=artists,
        album=segment.album_at_play if segment.album_at_play is not None else track.album,
        source=segment.source,
    )


def _completion(listened_seconds: float, length_seconds: float | None) -> float | None:
    if length_seconds is None or length_seconds <= 0:
        return None
    return max(0.0, min(1.0, listened_seconds / length_seconds))


def _iso(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
