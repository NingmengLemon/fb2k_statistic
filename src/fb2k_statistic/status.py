"""Read-only runtime status of the collector and its database.

Everything here is informational: the command must work while the collector is
running, when it crashed, and before the database exists for the first time.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import SQLAlchemyError

from fb2k_statistic import __version__
from fb2k_statistic.config import Settings
from fb2k_statistic.db.engine import (
    create_db_engine,
    create_session_factory,
    heartbeat_path_for_url,
    sqlite_path_from_url,
    stop_path_for_url,
)
from fb2k_statistic.db.migrations import (
    SCHEMA_VERSION,
    current_schema_version,
    legacy_schema_present,
)
from fb2k_statistic.db.models import PlaySegment, PlaySession, Track
from fb2k_statistic.heartbeat import RUNNING, STOPPED, heartbeat_age, read_heartbeat
from fb2k_statistic.logging_setup import read_last_error
from fb2k_statistic.utils.process import is_process_alive
from fb2k_statistic.utils.time import local_midnight_utc
from fb2k_statistic.utils.urls import redact_url

_STALE_FLOOR_SECONDS = 90.0

CollectorState = Literal["running", "stopped", "stale", "not running"]


@dataclass(frozen=True, slots=True)
class CollectorStatus:
    state: CollectorState
    pid: int | None
    process_alive: bool | None
    started_at: str | None
    heartbeat_age_seconds: float | None
    heartbeat_path: str | None


@dataclass(frozen=True, slots=True)
class TrackActivity:
    title: str
    artists: list[str]
    album: str | None
    started_at: str
    listened_seconds: float


@dataclass(frozen=True, slots=True)
class OpenSession(TrackActivity):
    last_seen: str


@dataclass(frozen=True, slots=True)
class LastSegment(TrackActivity):
    end_reason: str


@dataclass(frozen=True, slots=True)
class DatabaseStatus:
    url: str
    path: str | None
    exists: bool
    schema_version: int | None
    expected_schema_version: int
    note: str | None = None
    tracks: int | None = None
    segments: int | None = None
    listened_hours: float | None = None
    segments_today: int | None = None
    listened_hours_today: float | None = None
    open_sessions: list[OpenSession] = field(default_factory=list)
    last_segment: LastSegment | None = None


@dataclass(frozen=True, slots=True)
class StatusReport:
    generated_at: str
    version: str
    config_path: str | None
    collector: CollectorStatus
    database: DatabaseStatus
    pending_stop: bool
    last_problem: str | None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def collect_status(
    settings: Settings, config_path: Path | None, *, now: datetime | None = None
) -> StatusReport:
    """Gather runtime state without requiring a running collector."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)

    database_url = settings.resolve_database_url(config_path)
    errors: list[str] = []
    database = _collect_database(settings, config_path, database_url, current, errors)
    collector = collector_status(settings, database_url, now=current)

    stop_path = stop_path_for_url(database_url)
    return StatusReport(
        generated_at=_utc_iso(current),
        version=__version__,
        config_path=str(config_path) if config_path is not None else None,
        collector=collector,
        database=database,
        pending_stop=bool(stop_path is not None and stop_path.exists()),
        last_problem=read_last_error(settings.resolve_log_file(config_path)),
        errors=errors,
    )


def collector_status(
    settings: Settings, database_url: str, *, now: datetime | None = None
) -> CollectorStatus:
    """Describe the collector process behind a heartbeat file.

    Shared by ``status`` and ``doctor`` so both agree on whether an open
    journal row belongs to a live collector or to a crash.
    """
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    heartbeat_path = heartbeat_path_for_url(database_url)
    heartbeat = read_heartbeat(heartbeat_path)
    if heartbeat is None:
        return CollectorStatus(
            state="not running",
            pid=None,
            process_alive=None,
            started_at=None,
            heartbeat_age_seconds=None,
            heartbeat_path=str(heartbeat_path) if heartbeat_path is not None else None,
        )

    age = heartbeat_age(heartbeat, now=current)
    alive = is_process_alive(heartbeat.pid)
    stale_after = max(_STALE_FLOOR_SECONDS, settings.heartbeat_interval * 3)
    if heartbeat.state == STOPPED:
        state: CollectorState = "stopped"
    elif age > stale_after or alive is False:
        state = "stale"
    else:
        state = "running"

    return CollectorStatus(
        state=state,
        pid=heartbeat.pid,
        process_alive=alive,
        started_at=_utc_iso(heartbeat.started_at),
        heartbeat_age_seconds=round(age, 1),
        heartbeat_path=str(heartbeat_path) if heartbeat_path is not None else None,
    )


def _collect_database(
    settings: Settings,
    config_path: Path | None,
    database_url: str,
    now: datetime,
    errors: list[str],
) -> DatabaseStatus:
    database_path = sqlite_path_from_url(database_url)
    exists = database_path is None or database_path.exists()
    status = DatabaseStatus(
        url=redact_url(database_url),
        path=str(database_path) if database_path is not None else None,
        exists=exists,
        schema_version=None,
        expected_schema_version=SCHEMA_VERSION,
    )
    if not exists:
        return replace(status, schema_version=0, note="database does not exist yet")

    try:
        engine = create_db_engine(database_url)
    except SQLAlchemyError as exc:
        errors.append(f"cannot open database: {exc}")
        return status

    try:
        version = current_schema_version(engine)
        status = replace(status, schema_version=version)
        if version == SCHEMA_VERSION:
            return _with_summary(status, engine, local_midnight_utc(now), settings.artist_join)
        if version == 0:
            if legacy_schema_present(engine):
                errors.append(
                    "database contains the legacy schema; run `fb2k-statistic migrate-legacy`"
                )
            else:
                errors.append("database has no schema; start the collector or run `db upgrade`")
        elif version < SCHEMA_VERSION:
            errors.append(
                f"database schema {version} is older than {SCHEMA_VERSION}; run `db upgrade`"
            )
        else:
            errors.append(
                f"database schema {version} is newer than supported version {SCHEMA_VERSION}"
            )
        return status
    except SQLAlchemyError as exc:
        errors.append(f"cannot read database: {exc}")
        return status
    finally:
        engine.dispose()


def _with_summary(
    status: DatabaseStatus, engine: Engine, since: datetime, artist_join: str
) -> DatabaseStatus:
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        tracks = int(session.scalar(select(func.count()).select_from(Track)) or 0)
        segments = int(session.scalar(select(func.count()).select_from(PlaySegment)) or 0)
        total = session.scalar(select(func.coalesce(func.sum(PlaySegment.listened_seconds), 0.0)))
        total_seconds = float(total or 0.0)
        today_segments = int(
            session.scalar(
                select(func.count()).select_from(PlaySegment).where(PlaySegment.started_at >= since)
            )
            or 0
        )
        today_seconds = float(
            session.scalar(
                select(func.coalesce(func.sum(PlaySegment.listened_seconds), 0.0)).where(
                    PlaySegment.started_at >= since
                )
            )
            or 0.0
        )
        open_sessions = [
            _open_session(row, track, artist_join)
            for row, track in session.execute(
                select(PlaySession, Track).join(Track, PlaySession.track_id == Track.id)
            )
        ]
        last_row = session.execute(
            select(PlaySegment, Track)
            .join(Track, PlaySegment.track_id == Track.id)
            .order_by(PlaySegment.started_at.desc())
            .limit(1)
        ).first()

    return replace(
        status,
        tracks=tracks,
        segments=segments,
        listened_hours=round(total_seconds / 3600.0, 2),
        segments_today=today_segments,
        listened_hours_today=round(today_seconds / 3600.0, 2),
        open_sessions=open_sessions,
        last_segment=_last_segment(*last_row, artist_join) if last_row is not None else None,
    )


def _open_session(row: PlaySession, track: Track, artist_join: str) -> OpenSession:
    return OpenSession(
        title=track.title,
        artists=_split_artists(track.artists, artist_join),
        album=track.album,
        started_at=_utc_iso(row.started_at),
        listened_seconds=round(float(row.listened_seconds), 1),
        last_seen=_utc_iso(row.last_seen),
    )


def _last_segment(row: PlaySegment, track: Track, artist_join: str) -> LastSegment:
    return LastSegment(
        title=track.title,
        artists=_split_artists(track.artists, artist_join),
        album=track.album,
        started_at=_utc_iso(row.started_at),
        listened_seconds=round(float(row.listened_seconds), 1),
        end_reason=row.end_reason,
    )


def render_status(report: StatusReport) -> str:
    """Render the report for a terminal."""
    collector = report.collector
    details: list[str] = []
    if collector.pid is not None:
        details.append(f"pid {collector.pid}")
    if collector.heartbeat_age_seconds is not None:
        details.append(f"heartbeat {collector.heartbeat_age_seconds:.0f}s ago")
    if collector.process_alive is False:
        details.append("process gone")
    heading = f"collector: {collector.state}"
    if details:
        heading += f" ({', '.join(details)})"

    database = report.database
    if database.path is not None:
        schema = database.schema_version if database.schema_version is not None else "?"
        location = f"{database.path} (schema {schema})"
    else:
        location = database.url
    if database.note:
        location += f", {database.note}"

    lines = [
        heading,
        f"version: {report.version}",
        f"config: {report.config_path or 'built-in defaults'}",
        f"database: {location}",
    ]
    if database.tracks is not None and database.segments is not None:
        lines.append(
            f"library: {database.tracks:,} tracks, {database.segments:,} segments, "
            f"{database.listened_hours} hours"
        )
        lines.append(
            f"today: {database.segments_today:,} segments, {database.listened_hours_today} hours"
        )
    live = collector.state == RUNNING
    for session in database.open_sessions:
        label = "current" if live else "interrupted"
        lines.append(
            f"{label}: {_activity(session)} "
            f"(since {_local_time(session.started_at)}, {session.listened_seconds:.0f}s)"
        )
    if database.last_segment is not None:
        last = database.last_segment
        lines.append(
            f"last: {_activity(last)} "
            f"(at {_local_time(last.started_at)}, {last.end_reason}, "
            f"{last.listened_seconds:.0f}s)"
        )
    lines.append(f"pending stop: {'yes' if report.pending_stop else 'no'}")
    lines.append(f"last problem: {report.last_problem or 'none'}")
    lines.extend(f"warning: {error}" for error in report.errors)
    return "\n".join(lines)


def _activity(activity: TrackActivity) -> str:
    artists = ", ".join(activity.artists)
    return f"{artists} - {activity.title}" if artists else activity.title


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds")


def _local_time(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _split_artists(value: str, artist_join: str) -> list[str]:
    if not value:
        return []
    return [part for part in value.split(artist_join) if part]
