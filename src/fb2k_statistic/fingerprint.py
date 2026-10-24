"""Local Chromaprint fingerprints through the fpcalc executable.

Only exact fingerprints are compared. The scan is a batch job, never part of
the playback path, and writes one row per track and algorithm so an
interrupted run can resume where it stopped.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import PlaySegment, Track, TrackFingerprint, TrackIdentity
from fb2k_statistic.errors import Fb2kStatisticError
from fb2k_statistic.utils.artists import split_artists
from fb2k_statistic.utils.time import utcnow

logger = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class FingerprintError(Fb2kStatisticError):
    """A file could not be fingerprinted."""


@dataclass(frozen=True, slots=True)
class FpcalcResult:
    fingerprint: str
    duration_seconds: float | None


class FingerprintRunner(Protocol):
    """The subset of the fpcalc runner used by the scan."""

    algorithm: str

    def available(self) -> bool: ...

    def fingerprint(self, path: Path) -> FpcalcResult: ...


class FpcalcRunner:
    """Invoke fpcalc with a bounded duration and a timeout."""

    def __init__(
        self, executable: str = "fpcalc", *, length: int = 120, timeout: float = 30.0
    ) -> None:
        self.executable = executable
        self.length = length
        self.timeout = timeout
        self.algorithm = f"chromaprint-{length}"

    def available(self) -> bool:
        candidate = Path(self.executable)
        if candidate.is_file():
            return True
        return shutil.which(self.executable) is not None

    def resolve(self) -> str:
        candidate = Path(self.executable)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(self.executable)
        if found is None:
            raise FingerprintError(f"fpcalc was not found: {self.executable}")
        return found

    def fingerprint(self, path: Path) -> FpcalcResult:
        command = [
            self.resolve(),
            "-json",
            "-length",
            str(self.length),
            str(path),
        ]
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise FingerprintError(f"fpcalc timed out after {self.timeout:.0f}s") from exc
        except OSError as exc:
            raise FingerprintError(f"cannot run fpcalc: {exc}") from exc

        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            message = detail[-1] if detail else f"exit code {completed.returncode}"
            raise FingerprintError(message)
        return self._parse(completed.stdout)

    def _parse(self, output: str) -> FpcalcResult:
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise FingerprintError("fpcalc returned invalid JSON") from exc
        fingerprint = payload.get("fingerprint")
        if not isinstance(fingerprint, str) or not fingerprint:
            raise FingerprintError("fpcalc returned an empty fingerprint")
        duration = payload.get("duration")
        duration_seconds = float(duration) if isinstance(duration, (int, float)) else None
        return FpcalcResult(fingerprint=fingerprint, duration_seconds=duration_seconds)


@dataclass(frozen=True, slots=True)
class ScanFailure:
    track_id: str
    path: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class ScanReport:
    algorithm: str
    pending: int = 0
    scanned: int = 0
    skipped: int = 0
    failed: list[ScanFailure] = field(default_factory=list)
    dry_run: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "algorithm": self.algorithm,
            "dry_run": self.dry_run,
            "pending": self.pending,
            "scanned": self.scanned,
            "skipped": self.skipped,
            "failed": [
                {"track_id": item.track_id, "path": item.path, "reason": item.reason}
                for item in self.failed
            ],
        }

    def render(self) -> str:
        if self.dry_run:
            return (
                f"would scan {self.pending} track(s) with {self.algorithm}; "
                f"{self.skipped} up to date"
            )
        lines = [f"scanned: {self.scanned}, up to date: {self.skipped}, failed: {len(self.failed)}"]
        for failure in self.failed:
            lines.append(f"  failed: {failure.path or '(no path)'} ({failure.track_id})")
            lines.append(f"    {failure.reason}")
        return "\n".join(lines)


def scan_library(
    session_factory: sessionmaker[Session],
    runner: FingerprintRunner,
    *,
    since: datetime | None = None,
    limit: int | None = None,
    force: bool = False,
    dry_run: bool = False,
    commit_every: int = 20,
) -> ScanReport:
    """Fingerprint known local files, skipping ones that are already current."""
    scanned = 0
    skipped = 0
    failures: list[ScanFailure] = []
    pending = 0

    with session_factory() as session:
        current = {
            row.track_id: row
            for row in session.scalars(
                select(TrackFingerprint).where(TrackFingerprint.algorithm == runner.algorithm)
            )
        }
        last_played = _last_played(session)
        candidates = _candidates(session, since=since, last_played=last_played)

        for track, path in candidates:
            if limit is not None and pending >= limit:
                break
            candidate = Path(path)
            try:
                stat = candidate.stat()
            except OSError as exc:
                pending += 1
                failures.append(ScanFailure(track.id, path, f"file not found: {exc.strerror}"))
                continue
            if not candidate.is_file():
                pending += 1
                failures.append(ScanFailure(track.id, path, "not a regular file"))
                continue

            existing = current.get(track.id)
            if (
                not force
                and existing is not None
                and existing.file_mtime_ns == stat.st_mtime_ns
                and existing.file_size == stat.st_size
            ):
                skipped += 1
                continue

            pending += 1
            if dry_run:
                continue

            try:
                result = runner.fingerprint(candidate)
            except FingerprintError as exc:
                failures.append(ScanFailure(track.id, path, str(exc)))
                continue

            row = existing
            if row is None:
                row = TrackFingerprint(track_id=track.id, algorithm=runner.algorithm)
                session.add(row)
                current[track.id] = row
            row.fingerprint = result.fingerprint
            row.duration_seconds = result.duration_seconds
            row.path = path
            row.file_mtime_ns = stat.st_mtime_ns
            row.file_size = stat.st_size
            row.created_at = utcnow()
            scanned += 1
            if scanned % commit_every == 0:
                session.commit()

        if not dry_run:
            session.commit()

    return ScanReport(
        algorithm=runner.algorithm,
        pending=pending,
        scanned=scanned,
        skipped=skipped,
        failed=failures,
        dry_run=dry_run,
    )


def _last_played(session: Session) -> dict[str, datetime]:
    rows = session.execute(
        select(PlaySegment.track_id, func.max(PlaySegment.started_at)).group_by(
            PlaySegment.track_id
        )
    ).all()
    return {track_id: started_at for track_id, started_at in rows}


def _candidates(
    session: Session, *, since: datetime | None, last_played: dict[str, datetime]
) -> list[tuple[Track, str]]:
    rows = session.execute(
        select(Track, TrackIdentity.value)
        .join(TrackIdentity, TrackIdentity.track_id == Track.id)
        .where(TrackIdentity.kind == "path")
        .order_by(TrackIdentity.track_id, TrackIdentity.id)
    ).all()
    candidates: list[tuple[Track, str]] = []
    seen: set[str] = set()
    for track, path in rows:
        if track.id in seen:
            continue
        if since is not None:
            played = last_played.get(track.id)
            if played is None or played < since:
                continue
        seen.add(track.id)
        candidates.append((track, path))
    return candidates


@dataclass(frozen=True, slots=True)
class GroupMember:
    track_id: str
    title: str
    artists: list[str]
    path: str
    duration_seconds: float | None


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    fingerprint: str
    algorithm: str
    members: list[GroupMember]

    def to_dict(self) -> dict[str, object]:
        return {
            "fingerprint": self.fingerprint,
            "algorithm": self.algorithm,
            "members": [
                {
                    "track_id": member.track_id,
                    "title": member.title,
                    "artists": member.artists,
                    "path": member.path,
                    "duration_seconds": member.duration_seconds,
                }
                for member in self.members
            ],
        }


def find_duplicate_groups(
    session_factory: sessionmaker[Session],
    *,
    algorithm: str | None = None,
    duration_tolerance: float = 2.0,
    min_group: int = 2,
    artist_join: str = "|",
) -> list[DuplicateGroup]:
    """Group tracks whose fingerprints are identical and durations are close."""
    statement = (
        select(TrackFingerprint, Track)
        .join(Track, TrackFingerprint.track_id == Track.id)
        .order_by(TrackFingerprint.fingerprint, TrackFingerprint.track_id)
    )
    if algorithm is not None:
        statement = statement.where(TrackFingerprint.algorithm == algorithm)

    with session_factory() as session:
        rows = session.execute(statement).all()

    grouped: dict[tuple[str, str], list[GroupMember]] = {}
    for fingerprint, track in rows:
        member = GroupMember(
            track_id=track.id,
            title=track.title,
            artists=split_artists(track.artists, (artist_join,)),
            path=fingerprint.path,
            duration_seconds=fingerprint.duration_seconds,
        )
        grouped.setdefault((fingerprint.algorithm, fingerprint.fingerprint), []).append(member)

    groups: list[DuplicateGroup] = []
    for (group_algorithm, value), members in grouped.items():
        if len(members) < min_group:
            continue
        durations = [
            member.duration_seconds for member in members if member.duration_seconds is not None
        ]
        if durations and max(durations) - min(durations) > duration_tolerance:
            continue
        groups.append(
            DuplicateGroup(
                fingerprint=value,
                algorithm=group_algorithm,
                members=sorted(members, key=lambda member: member.track_id),
            )
        )
    groups.sort(key=lambda group: (-len(group.members), group.algorithm, group.fingerprint))
    return groups


def _split_artists(value: str | None, artist_join: str) -> list[str]:
    return split_artists(value, (artist_join,))


def render_groups(groups: Sequence[DuplicateGroup]) -> str:
    if not groups:
        return "no duplicate groups"
    lines = [f"duplicate groups: {len(groups)}"]
    for group in groups:
        lines.append(f"{group.algorithm} ({len(group.members)} tracks)")
        for member in group.members:
            duration = (
                f"{member.duration_seconds:.1f}s"
                if member.duration_seconds is not None
                else "unknown"
            )
            lines.append(
                f"  {member.track_id}  {member.title} / {', '.join(member.artists)}  {duration}"
            )
            lines.append(f"    {member.path}")
    return "\n".join(lines)
