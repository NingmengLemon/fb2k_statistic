"""Import the legacy ``fb2k_statistic`` SQLite database.

The legacy schema stores one row per track and one row per listening segment,
keyed by a SHA-256 of title, artist, album and length. This migration rebuilds
the same observations in the new schema, merging tracks that share title and
artist set, and keeps the old identifiers as legacy aliases.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine, delete, func, insert, select
from sqlalchemy.orm import Session

from fb2k_statistic.db.models import PlaySegment, Track, TrackIdentity
from fb2k_statistic.errors import MigrationError
from fb2k_statistic.utils.identity import metadata_identity
from fb2k_statistic.utils.time import from_epoch, utcnow

logger = logging.getLogger(__name__)

_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class LegacyItem:
    id: str
    title: str
    artists: str
    album: str | None
    duration: float


@dataclass(frozen=True)
class LegacyRecord:
    id: str
    music_id: str
    time: float
    duration: float


@dataclass(frozen=True)
class MigrationReport:
    source: str
    source_items: int
    source_records: int
    source_seconds: float
    source_first: str
    source_last: str
    merged_tracks: int
    target_tracks: int
    target_identities: int
    target_segments: int
    target_seconds: float
    duration_ms: int

    def to_json(self) -> str:
        import json

        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


def migrate_legacy(
    source: Path,
    engine: Engine,
    *,
    force: bool = False,
) -> MigrationReport:
    """Copy a legacy database into the new schema and verify the result."""
    started = time.monotonic()
    source = source.resolve()
    items, records = _read_legacy(source)
    _ensure_target_empty(engine, force=force)

    groups = _group_items(items)
    play_counts = Counter(record.music_id for record in records)
    last_played = _last_played(records)

    track_rows: list[dict[str, object]] = []
    identity_rows: list[dict[str, object]] = []
    track_by_legacy_id: dict[str, str] = {}
    now = utcnow()

    for key, group in groups.items():
        representative = max(
            group,
            key=lambda item: (play_counts.get(item.id, 0), last_played.get(item.id, 0.0)),
        )
        track_id = uuid4().hex
        track_rows.append(
            {
                "id": track_id,
                "title": representative.title,
                "artists": representative.artists,
                "album": representative.album,
                "length_seconds": None,
                "created_at": now,
                "updated_at": now,
            }
        )
        identity_rows.append(
            {
                "track_id": track_id,
                "kind": "metadata",
                "value": key,
                "created_at": now,
            }
        )
        for item in group:
            track_by_legacy_id[item.id] = track_id
            identity_rows.append(
                {
                    "track_id": track_id,
                    "kind": "legacy",
                    "value": item.id,
                    "created_at": now,
                }
            )

    segment_rows: list[dict[str, object]] = []
    used_ids: set[str] = set()
    for record in records:
        track_id = track_by_legacy_id.get(record.music_id)
        if track_id is None:
            raise MigrationError(f"record {record.id} references unknown track {record.music_id}")
        segment_id = (
            record.id if _ID_PATTERN.match(record.id) and record.id not in used_ids else uuid4().hex
        )
        used_ids.add(segment_id)
        segment_rows.append(
            {
                "id": segment_id,
                "track_id": track_id,
                "started_at": from_epoch(record.time),
                "listened_seconds": float(record.duration),
                "start_position": None,
                "end_position": None,
                "end_reason": "legacy",
                "source": "legacy",
                "created_at": now,
            }
        )

    with Session(engine) as session:
        if force:
            session.execute(delete(PlaySegment))
            session.execute(delete(TrackIdentity))
            session.execute(delete(Track))
            session.flush()
        session.execute(insert(Track), track_rows)
        session.execute(insert(TrackIdentity), identity_rows)
        session.execute(insert(PlaySegment), segment_rows)
        session.commit()

    target = _target_stats(engine)
    _verify(items, records, groups, target)

    report = MigrationReport(
        source=str(source),
        source_items=len(items),
        source_records=len(records),
        source_seconds=sum(record.duration for record in records),
        source_first=_iso(min(record.time for record in records)),
        source_last=_iso(max(record.time for record in records)),
        merged_tracks=len(groups),
        target_tracks=target.tracks,
        target_identities=target.identities,
        target_segments=target.segments,
        target_seconds=target.seconds,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    logger.info("migrated %d records into %d tracks", report.target_segments, report.target_tracks)
    return report


@dataclass(frozen=True)
class _TargetStats:
    tracks: int
    identities: int
    segments: int
    seconds: float
    first: datetime | None
    last: datetime | None


def _target_stats(engine: Engine) -> _TargetStats:
    with Session(engine) as session:
        tracks = session.scalar(select(func.count()).select_from(Track)) or 0
        identities = session.scalar(select(func.count()).select_from(TrackIdentity)) or 0
        segments = session.scalar(select(func.count()).select_from(PlaySegment)) or 0
        seconds = (
            session.scalar(select(func.coalesce(func.sum(PlaySegment.listened_seconds), 0.0)))
            or 0.0
        )
        first = session.scalar(select(func.min(PlaySegment.started_at)))
        last = session.scalar(select(func.max(PlaySegment.started_at)))
    return _TargetStats(
        tracks=int(tracks),
        identities=int(identities),
        segments=int(segments),
        seconds=float(seconds),
        first=first,
        last=last,
    )


def _read_legacy(path: Path) -> tuple[list[LegacyItem], list[LegacyRecord]]:
    if not path.exists():
        raise MigrationError(f"legacy database not found: {path}")
    uri = f"file:{path.as_posix()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise MigrationError(f"cannot open legacy database: {exc}") from exc
    try:
        items = [
            LegacyItem(
                id=row[0],
                title=row[1] or "",
                artists=row[2] or "",
                album=row[3],
                duration=float(row[4] or 0.0),
            )
            for row in connection.execute(
                "SELECT id, title, artists, album, duration FROM musicitem"
            )
        ]
        records = [
            LegacyRecord(
                id=row[0],
                music_id=row[1],
                time=float(row[2]),
                duration=float(row[3]),
            )
            for row in connection.execute("SELECT id, music_id, time, duration FROM playbackrecord")
        ]
    except sqlite3.DatabaseError as exc:
        raise MigrationError(f"legacy database has an unexpected schema: {exc}") from exc
    finally:
        connection.close()

    if not items:
        raise MigrationError("legacy database contains no tracks")
    if not records:
        raise MigrationError("legacy database contains no playback records")
    return items, records


def _ensure_target_empty(engine: Engine, *, force: bool) -> None:
    with Session(engine) as session:
        existing = session.scalar(select(func.count()).select_from(Track)) or 0
    if existing and not force:
        raise MigrationError(
            f"target database already has {existing} tracks; pass --force to replace them"
        )


def _group_items(items: list[LegacyItem]) -> dict[str, list[LegacyItem]]:
    groups: dict[str, list[LegacyItem]] = defaultdict(list)
    for item in items:
        artists = [part.strip() for part in item.artists.split("|") if part.strip()]
        groups[metadata_identity(item.title, artists)].append(item)
    return dict(groups)


def _last_played(records: list[LegacyRecord]) -> dict[str, float]:
    latest: dict[str, float] = {}
    for record in records:
        if record.time > latest.get(record.music_id, 0.0):
            latest[record.music_id] = record.time
    return latest


def _verify(
    items: list[LegacyItem],
    records: list[LegacyRecord],
    groups: dict[str, list[LegacyItem]],
    target: _TargetStats,
) -> None:
    problems: list[str] = []
    if target.tracks != len(groups):
        problems.append(f"tracks: expected {len(groups)}, got {target.tracks}")
    expected_identities = len(items) + len(groups)
    if target.identities != expected_identities:
        problems.append(f"identities: expected {expected_identities}, got {target.identities}")
    if target.segments != len(records):
        problems.append(f"segments: expected {len(records)}, got {target.segments}")

    expected_seconds = sum(record.duration for record in records)
    tolerance = max(1e-6, expected_seconds * 1e-9)
    if abs(target.seconds - expected_seconds) > tolerance:
        problems.append(
            f"listened seconds: expected {expected_seconds:.6f}, got {target.seconds:.6f}"
        )

    expected_first = from_epoch(min(record.time for record in records))
    expected_last = from_epoch(max(record.time for record in records))
    if target.first != expected_first:
        problems.append(f"first segment: expected {expected_first}, got {target.first}")
    if target.last != expected_last:
        problems.append(f"last segment: expected {expected_last}, got {target.last}")

    if problems:
        raise MigrationError("migration verification failed: " + "; ".join(problems))


def _iso(timestamp: float) -> str:
    return from_epoch(timestamp).isoformat(sep=" ")
