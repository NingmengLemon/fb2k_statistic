"""Import the legacy ``fb2k_statistic`` SQLite database.

The legacy schema stores one row per track and one row per listening segment,
keyed by a SHA-256 of title, artist, album and length. This migration rebuilds
the same observations in the new schema, merging tracks that share title and
artist set, and keeps the old identifiers as legacy aliases.

The target is written in one transaction and verified row by row before the
commit, so a failed verification leaves the previous target untouched.
"""

from __future__ import annotations

import hashlib
import json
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


@dataclass(frozen=True)
class LegacyRecord:
    id: str
    music_id: str
    time: float
    duration: float


@dataclass(frozen=True)
class MigrationReport:
    source: str
    source_sha256: str
    source_items: int
    source_records: int
    source_seconds: float
    source_first: str
    source_last: str
    distinct_tracks: int
    merged_items: int
    target_tracks: int
    target_identities: int
    target_segments: int
    target_seconds: float
    duration_ms: int

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class _SegmentRow:
    id: str
    track_id: str
    started_at: datetime
    listened_seconds: float
    end_reason: str
    source: str


@dataclass(frozen=True)
class _TargetStats:
    tracks: int
    identities: int
    segments: int
    seconds: float
    first: datetime | None
    last: datetime | None


def migrate_legacy(
    source: Path,
    engine: Engine,
    *,
    force: bool = False,
    artist_join: str = "|",
) -> MigrationReport:
    """Copy a legacy database into the new schema and verify it before commit."""
    started = time.monotonic()
    source = source.resolve()
    items, records = _read_legacy(source)
    source_sha256 = _sha256(source)
    _ensure_target_empty(engine, force=force)

    groups = _group_items(items, artist_join)
    play_counts = Counter(record.music_id for record in records)
    last_played = _last_played(records)

    track_rows: list[dict[str, object]] = []
    identity_rows: list[dict[str, object]] = []
    expected_legacy: dict[str, str] = {}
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
                "artists": artist_join.join(_split_artists(representative.artists, artist_join)),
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
            expected_legacy[item.id] = track_id
            identity_rows.append(
                {
                    "track_id": track_id,
                    "kind": "legacy",
                    "value": item.id,
                    "created_at": now,
                }
            )

    segment_rows: list[dict[str, object]] = []
    expected_segments: dict[str, _SegmentRow] = {}
    used_ids: set[str] = set()
    for record in records:
        track_id = expected_legacy.get(record.music_id)
        if track_id is None:
            raise MigrationError(f"record {record.id} references unknown track {record.music_id}")
        segment_id = (
            record.id if _ID_PATTERN.match(record.id) and record.id not in used_ids else uuid4().hex
        )
        used_ids.add(segment_id)
        started_at = from_epoch(record.time)
        expected_segments[segment_id] = _SegmentRow(
            id=segment_id,
            track_id=track_id,
            started_at=started_at,
            listened_seconds=float(record.duration),
            end_reason="legacy",
            source="legacy",
        )
        segment_rows.append(
            {
                "id": segment_id,
                "track_id": track_id,
                "started_at": started_at,
                "listened_seconds": float(record.duration),
                "start_position": None,
                "end_position": None,
                "end_reason": "legacy",
                "source": "legacy",
                "seeked": False,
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
        session.flush()

        target = _target_stats(session)
        _verify(
            session,
            expected_tracks=len(groups),
            expected_identities=len(items) + len(groups),
            expected_segments=expected_segments,
            expected_legacy=expected_legacy,
            expected_metadata=set(groups),
            target=target,
        )
        session.commit()

    report = MigrationReport(
        source=str(source),
        source_sha256=source_sha256,
        source_items=len(items),
        source_records=len(records),
        source_seconds=sum(record.duration for record in records),
        source_first=_iso(min(record.time for record in records)),
        source_last=_iso(max(record.time for record in records)),
        distinct_tracks=len(groups),
        merged_items=len(items) - len(groups),
        target_tracks=target.tracks,
        target_identities=target.identities,
        target_segments=target.segments,
        target_seconds=target.seconds,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    logger.info("migrated %d records into %d tracks", report.target_segments, report.target_tracks)
    return report


def _target_stats(session: Session) -> _TargetStats:
    tracks = session.scalar(select(func.count()).select_from(Track)) or 0
    identities = session.scalar(select(func.count()).select_from(TrackIdentity)) or 0
    segments = session.scalar(select(func.count()).select_from(PlaySegment)) or 0
    seconds = (
        session.scalar(select(func.coalesce(func.sum(PlaySegment.listened_seconds), 0.0))) or 0.0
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
    uri = f"{path.as_uri()}?mode=ro"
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
            )
            for row in connection.execute("SELECT id, title, artists, album FROM musicitem")
        ]
        records = [
            LegacyRecord(
                id=row[0],
                music_id=row[1],
                time=_require_float(row[2], "time", row[0]),
                duration=_require_float(row[3], "duration", row[0]),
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


def _require_float(value: object, field: str, row_id: str) -> float:
    if value is None:
        raise MigrationError(f"record {row_id} has NULL {field}")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MigrationError(f"record {row_id} has invalid {field}: {value!r}")
    return float(value)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_target_empty(engine: Engine, *, force: bool) -> None:
    with Session(engine) as session:
        existing = session.scalar(select(func.count()).select_from(Track)) or 0
    if existing and not force:
        raise MigrationError(
            f"target database already has {existing} tracks; pass --force to replace them"
        )


def _split_artists(value: str, delimiter: str) -> list[str]:
    if not delimiter:
        return [value.strip()] if value.strip() else []
    return [part.strip() for part in value.split(delimiter) if part.strip()]


def _group_items(items: list[LegacyItem], artist_join: str) -> dict[str, list[LegacyItem]]:
    groups: dict[str, list[LegacyItem]] = defaultdict(list)
    for item in items:
        groups[metadata_identity(item.title, _split_artists(item.artists, artist_join))].append(
            item
        )
    return dict(groups)


def _last_played(records: list[LegacyRecord]) -> dict[str, float]:
    latest: dict[str, float] = {}
    for record in records:
        if record.time > latest.get(record.music_id, 0.0):
            latest[record.music_id] = record.time
    return latest


def _verify(
    session: Session,
    *,
    expected_tracks: int,
    expected_identities: int,
    expected_segments: dict[str, _SegmentRow],
    expected_legacy: dict[str, str],
    expected_metadata: set[str],
    target: _TargetStats,
) -> None:
    problems: list[str] = []

    if target.tracks != expected_tracks:
        problems.append(f"tracks: expected {expected_tracks}, got {target.tracks}")
    if target.identities != expected_identities:
        problems.append(f"identities: expected {expected_identities}, got {target.identities}")
    if target.segments != len(expected_segments):
        problems.append(f"segments: expected {len(expected_segments)}, got {target.segments}")

    expected_seconds = sum(row.listened_seconds for row in expected_segments.values())
    tolerance = max(1e-6, expected_seconds * 1e-9)
    if abs(target.seconds - expected_seconds) > tolerance:
        problems.append(
            f"listened seconds: expected {expected_seconds:.6f}, got {target.seconds:.6f}"
        )

    if expected_segments:
        expected_first = min(row.started_at for row in expected_segments.values())
        expected_last = max(row.started_at for row in expected_segments.values())
        if target.first != expected_first:
            problems.append(f"first segment: expected {expected_first}, got {target.first}")
        if target.last != expected_last:
            problems.append(f"last segment: expected {expected_last}, got {target.last}")

    actual_segments = {
        row.id: _SegmentRow(
            id=row.id,
            track_id=row.track_id,
            started_at=row.started_at,
            listened_seconds=row.listened_seconds,
            end_reason=row.end_reason,
            source=row.source,
        )
        for row in session.execute(
            select(
                PlaySegment.id,
                PlaySegment.track_id,
                PlaySegment.started_at,
                PlaySegment.listened_seconds,
                PlaySegment.end_reason,
                PlaySegment.source,
            )
        )
    }
    problems.extend(_compare_rows("segment", expected_segments, actual_segments))

    actual_legacy = {
        identity.value: identity.track_id
        for identity in session.scalars(select(TrackIdentity).where(TrackIdentity.kind == "legacy"))
    }
    problems.extend(_compare_mapping("legacy identity", expected_legacy, actual_legacy))

    actual_metadata = {
        identity.value
        for identity in session.scalars(
            select(TrackIdentity).where(TrackIdentity.kind == "metadata")
        )
    }
    if actual_metadata != expected_metadata:
        problems.append(
            "metadata identities differ: "
            f"missing={len(expected_metadata - actual_metadata)} "
            f"extra={len(actual_metadata - expected_metadata)}"
        )

    if problems:
        raise MigrationError("migration verification failed: " + "; ".join(problems[:10]))


def _compare_rows(
    label: str, expected: dict[str, _SegmentRow], actual: dict[str, _SegmentRow]
) -> list[str]:
    problems: list[str] = []
    missing = expected.keys() - actual.keys()
    extra = actual.keys() - expected.keys()
    if missing:
        problems.append(f"{label}s missing: {len(missing)} (first: {sorted(missing)[:3]})")
    if extra:
        problems.append(f"{label}s extra: {len(extra)} (first: {sorted(extra)[:3]})")
    mismatched = [key for key in expected.keys() & actual.keys() if expected[key] != actual[key]]
    if mismatched:
        problems.append(f"{label}s differ: {len(mismatched)} (first: {sorted(mismatched)[:3]})")
    return problems


def _compare_mapping(label: str, expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    problems: list[str] = []
    missing = expected.keys() - actual.keys()
    extra = actual.keys() - expected.keys()
    if missing:
        problems.append(f"{label} missing: {len(missing)} (first: {sorted(missing)[:3]})")
    if extra:
        problems.append(f"{label} extra: {len(extra)} (first: {sorted(extra)[:3]})")
    mismatched = [key for key in expected.keys() & actual.keys() if expected[key] != actual[key]]
    if mismatched:
        problems.append(f"{label} differ: {len(mismatched)} (first: {sorted(mismatched)[:3]})")
    return problems


def _iso(timestamp: float) -> str:
    return from_epoch(timestamp).isoformat(sep=" ")
