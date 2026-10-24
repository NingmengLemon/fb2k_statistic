"""Identity maintenance: conflicts, path relocation and track merging.

These operations edit track identities in bulk. The CLI runs the write paths
under the database lock so the collector cannot be writing at the same time.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import (
    PlaySegment,
    PlaySession,
    Track,
    TrackFingerprint,
    TrackIdentity,
)
from fb2k_statistic.errors import MaintenanceError
from fb2k_statistic.utils.artists import split_artists
from fb2k_statistic.utils.identity import metadata_identity, normalize_path
from fb2k_statistic.utils.time import utcnow

logger = logging.getLogger(__name__)

_TRACK_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True, slots=True)
class TrackRef:
    id: str
    title: str
    artists: str
    album: str | None
    segments: int = 0

    @property
    def label(self) -> str:
        return f"{self.artists} - {self.title}" if self.artists else self.title


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    key: str
    tracks: list[TrackRef]

    @property
    def label(self) -> str:
        return self.tracks[0].label if self.tracks else self.key


@dataclass(frozen=True, slots=True)
class PathAlias:
    identity_id: int
    track_id: str
    value: str
    canonical: str


@dataclass(frozen=True, slots=True)
class PathCollision:
    canonical: str
    identities: list[PathAlias]


@dataclass(frozen=True, slots=True)
class ConflictReport:
    duplicate_tracks: list[DuplicateGroup] = field(default_factory=list)
    non_canonical_paths: list[PathAlias] = field(default_factory=list)
    path_collisions: list[PathCollision] = field(default_factory=list)
    tracks_without_identity: list[TrackRef] = field(default_factory=list)

    @property
    def total(self) -> int:
        return (
            len(self.duplicate_tracks)
            + len(self.non_canonical_paths)
            + len(self.path_collisions)
            + len(self.tracks_without_identity)
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "total": self.total,
            "duplicate_tracks": [asdict(group) for group in self.duplicate_tracks],
            "non_canonical_paths": [asdict(item) for item in self.non_canonical_paths],
            "path_collisions": [asdict(item) for item in self.path_collisions],
            "tracks_without_identity": [asdict(track) for track in self.tracks_without_identity],
        }

    def render(self) -> str:
        lines = [f"duplicate tracks: {len(self.duplicate_tracks)} group(s)"]
        for group in self.duplicate_tracks:
            lines.append(f"  {group.label}")
            for track in group.tracks:
                lines.append(f"    {track.id}  {track.label}  ({track.segments} segment(s))")
        lines.append(f"non-canonical paths: {len(self.non_canonical_paths)}")
        for alias in self.non_canonical_paths:
            lines.append(f"  track {alias.track_id}: {alias.value} -> {alias.canonical}")
        lines.append(f"path collisions: {len(self.path_collisions)}")
        for collision in self.path_collisions:
            lines.append(f"  {collision.canonical}")
            for alias in collision.identities:
                lines.append(f"    track {alias.track_id}: {alias.value}")
        lines.append(f"tracks without identity: {len(self.tracks_without_identity)}")
        for track in self.tracks_without_identity:
            lines.append(f"  {track.id}  {track.label}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class RelocateChange:
    identity_id: int
    track_id: str
    old: str
    new: str


@dataclass(frozen=True, slots=True)
class RelocateReport:
    old_prefix: str
    new_prefix: str
    dry_run: bool
    changes: list[RelocateChange] = field(default_factory=list)
    removed_aliases: list[RelocateChange] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    def render(self) -> str:
        suffix = " (dry run)" if self.dry_run else ""
        lines = [f"relocate {self.old_prefix} -> {self.new_prefix}{suffix}"]
        for change in self.changes:
            lines.append(f"  track {change.track_id}: {change.old} -> {change.new}")
        for change in self.removed_aliases:
            lines.append(f"  drop duplicate alias on track {change.track_id}: {change.old}")
        if not self.changes and not self.removed_aliases:
            lines.append("  nothing to do")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class MergeReport:
    source: TrackRef
    target: TrackRef
    dry_run: bool
    segments: int
    identities: int
    sessions: int
    fingerprints: int = 0
    fingerprints_dropped: int = 0

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    def render(self) -> str:
        suffix = " (dry run)" if self.dry_run else ""
        return "\n".join(
            [
                f"merge {self.source.id} into {self.target.id}{suffix}",
                f"  source: {self.source.label}",
                f"  target: {self.target.label}",
                f"  segments: {self.segments}",
                f"  identities: {self.identities}",
                f"  open sessions: {self.sessions}",
                f"  fingerprints: {self.fingerprints} (dropped {self.fingerprints_dropped})",
            ]
        )


def find_conflicts(
    session_factory: sessionmaker[Session], *, artist_join: str = "|"
) -> ConflictReport:
    """Report duplicate tracks and path identities that need attention."""
    with session_factory() as session:
        tracks = session.scalars(select(Track)).all()
        segment_counts: dict[str, int] = {}
        for track_id, count in session.execute(
            select(PlaySegment.track_id, func.count()).group_by(PlaySegment.track_id)
        ):
            segment_counts[track_id] = int(count)
        identities = session.scalars(select(TrackIdentity)).all()

    refs = {track.id: _track_ref(track, segment_counts.get(track.id, 0)) for track in tracks}

    groups: dict[str, list[TrackRef]] = defaultdict(list)
    for track in tracks:
        artists = split_artists(track.artists, (artist_join,))
        groups[metadata_identity(track.title, artists)].append(refs[track.id])
    duplicates = [
        DuplicateGroup(key=key, tracks=members)
        for key, members in groups.items()
        if len(members) > 1
    ]
    duplicates.sort(key=lambda group: group.label)

    path_identities = [identity for identity in identities if identity.kind == "path"]
    non_canonical: list[PathAlias] = []
    by_canonical: dict[str, list[PathAlias]] = defaultdict(list)
    for identity in path_identities:
        canonical = normalize_path(identity.value)
        alias = PathAlias(
            identity_id=identity.id,
            track_id=identity.track_id,
            value=identity.value,
            canonical=canonical,
        )
        if identity.value != canonical:
            non_canonical.append(alias)
        by_canonical[canonical].append(alias)

    collisions = [
        PathCollision(canonical=canonical, identities=members)
        for canonical, members in by_canonical.items()
        if len(members) > 1
    ]
    collisions.sort(key=lambda collision: collision.canonical)

    with_identity = {identity.track_id for identity in identities}
    missing = [refs[track.id] for track in tracks if track.id not in with_identity]

    return ConflictReport(
        duplicate_tracks=duplicates,
        non_canonical_paths=non_canonical,
        path_collisions=collisions,
        tracks_without_identity=missing,
    )


def relocate_paths(
    session_factory: sessionmaker[Session],
    *,
    old_prefix: str,
    new_prefix: str,
    dry_run: bool = False,
) -> RelocateReport:
    """Rewrite path identities under one prefix.

    Identities are matched on their canonical form, so a stored value with
    backslashes or uppercase letters is repaired as well. A target path that
    already belongs to another track aborts the whole operation.
    """
    old = normalize_path(old_prefix).rstrip("/")
    new = normalize_path(new_prefix).rstrip("/")
    if not old or not new:
        raise MaintenanceError("--old and --new must not be empty")
    if old == new:
        raise MaintenanceError("--old and --new are the same prefix")

    with session_factory() as session:
        identities = session.scalars(
            select(TrackIdentity).where(TrackIdentity.kind == "path")
        ).all()
        changes: list[RelocateChange] = []
        removed: list[RelocateChange] = []
        conflicts: list[str] = []
        claimed: dict[str, str] = {}

        for identity in identities:
            canonical = normalize_path(identity.value)
            if not _under_prefix(canonical, old):
                continue
            new_value = new + canonical[len(old) :]
            if new_value == identity.value:
                continue
            existing = session.scalar(
                select(TrackIdentity).where(
                    TrackIdentity.kind == "path",
                    TrackIdentity.value == new_value,
                )
            )
            if existing is not None:
                if existing.track_id == identity.track_id:
                    removed.append(
                        RelocateChange(
                            identity_id=identity.id,
                            track_id=identity.track_id,
                            old=identity.value,
                            new=new_value,
                        )
                    )
                else:
                    conflicts.append(
                        f"{identity.value} -> {new_value} is already used by track "
                        f"{existing.track_id}"
                    )
                continue
            owner = claimed.get(new_value)
            if owner is not None and owner != identity.track_id:
                conflicts.append(f"{identity.value} -> {new_value} collides within this batch")
                continue
            claimed[new_value] = identity.track_id
            changes.append(
                RelocateChange(
                    identity_id=identity.id,
                    track_id=identity.track_id,
                    old=identity.value,
                    new=new_value,
                )
            )

        if conflicts:
            raise MaintenanceError(
                "relocation would create conflicting paths: " + "; ".join(conflicts[:5])
            )

        report = RelocateReport(
            old_prefix=old,
            new_prefix=new,
            dry_run=dry_run,
            changes=changes,
            removed_aliases=removed,
        )
        if dry_run:
            return report

        for change in changes:
            identity = session.get(TrackIdentity, change.identity_id)
            if identity is None:
                session.rollback()
                raise MaintenanceError(f"identity {change.identity_id} disappeared")
            identity.value = change.new
        for change in removed:
            identity = session.get(TrackIdentity, change.identity_id)
            if identity is not None:
                session.delete(identity)
        session.flush()

        leftover = [
            identity.value
            for identity in session.scalars(
                select(TrackIdentity).where(TrackIdentity.kind == "path")
            )
            if _under_prefix(normalize_path(identity.value), old)
        ]
        if leftover:
            session.rollback()
            raise MaintenanceError(
                f"relocation verification failed, {len(leftover)} path(s) still under {old}"
            )
        session.commit()
        logger.info("relocated %d path(s) from %s to %s", len(changes), old, new)
        return report


def merge_tracks(
    session_factory: sessionmaker[Session],
    *,
    source_selector: str,
    target_selector: str,
    dry_run: bool = False,
) -> MergeReport:
    """Move every play and identity from one track into another."""
    with session_factory() as session:
        source = _resolve_track(session, source_selector)
        target = _resolve_track(session, target_selector)
        if source.id == target.id:
            raise MaintenanceError("source and target resolve to the same track")

        source_sessions = session.scalars(
            select(PlaySession).where(PlaySession.track_id == source.id)
        ).all()
        target_sessions = session.scalars(
            select(PlaySession).where(PlaySession.track_id == target.id)
        ).all()
        if source_sessions and target_sessions:
            raise MaintenanceError(
                "both tracks have open sessions; let the collector finish before merging"
            )

        segment_counts: dict[str, int] = {}
        for track_id, count in session.execute(
            select(PlaySegment.track_id, func.count()).group_by(PlaySegment.track_id)
        ):
            segment_counts[track_id] = int(count)
        source_identities = list(source.identities)
        source_fingerprints = list(
            session.scalars(select(TrackFingerprint).where(TrackFingerprint.track_id == source.id))
        )
        target_algorithms = set(
            session.scalars(
                select(TrackFingerprint.algorithm).where(TrackFingerprint.track_id == target.id)
            )
        )
        dropped_fingerprints = sum(
            1 for row in source_fingerprints if row.algorithm in target_algorithms
        )
        report = MergeReport(
            source=_track_ref(source, segment_counts.get(source.id, 0)),
            target=_track_ref(target, segment_counts.get(target.id, 0)),
            dry_run=dry_run,
            segments=segment_counts.get(source.id, 0),
            identities=len(source_identities),
            sessions=len(source_sessions),
            fingerprints=len(source_fingerprints),
            fingerprints_dropped=dropped_fingerprints,
        )
        if dry_run:
            return report

        target_values = {(identity.kind, identity.value) for identity in target.identities}
        totals_before = _totals(session)
        dropped = 0
        for identity in source_identities:
            if (identity.kind, identity.value) in target_values:
                session.delete(identity)
                dropped += 1
            else:
                identity.track_id = target.id

        session.execute(
            update(PlaySegment).where(PlaySegment.track_id == source.id).values(track_id=target.id)
        )
        for row in source_sessions:
            row.track_id = target.id
        for row in source_fingerprints:
            if row.algorithm in target_algorithms:
                session.delete(row)
            else:
                row.track_id = target.id
                target_algorithms.add(row.algorithm)

        _merge_metadata(target, source)
        session.flush()
        source_id = source.id
        session.execute(delete(Track).where(Track.id == source_id))
        session.expunge(source)

        problems = _verify_merge(
            session,
            source_id=source_id,
            target_id=target.id,
            totals_before=totals_before,
            dropped=dropped,
            dropped_fingerprints=dropped_fingerprints,
        )
        if problems:
            session.rollback()
            raise MaintenanceError("merge verification failed: " + "; ".join(problems))
        session.commit()
        logger.info(
            "merged track %s into %s, moved %d segment(s)",
            source.id,
            target.id,
            report.segments,
        )
        return report


def _resolve_track(session: Session, selector: str) -> Track:
    value = selector.strip()
    track: Track | None = None
    if _TRACK_ID.match(value):
        track = session.get(Track, value)
    if track is None:
        normalized = normalize_path(value)
        identity = session.scalar(
            select(TrackIdentity).where(
                TrackIdentity.kind == "path",
                TrackIdentity.value.in_((normalized, value)),
            )
        )
        track = identity.track if identity is not None else None
    if track is None:
        raise MaintenanceError(f"track not found: {selector}")
    return track


def _merge_metadata(target: Track, source: Track) -> None:
    if not target.title and source.title:
        target.title = source.title
    if not target.artists and source.artists:
        target.artists = source.artists
    if target.album is None and source.album is not None:
        target.album = source.album
    if target.length_seconds is None and source.length_seconds is not None:
        target.length_seconds = source.length_seconds
    target.updated_at = utcnow()


def _verify_merge(
    session: Session,
    *,
    source_id: str,
    target_id: str,
    totals_before: tuple[int, int, int, int, int],
    dropped: int,
    dropped_fingerprints: int,
) -> list[str]:
    problems: list[str] = []
    if session.scalar(select(func.count()).select_from(Track).where(Track.id == source_id)):
        problems.append("source track still exists")
    for model, label in (
        (TrackIdentity, "identities"),
        (PlaySegment, "segments"),
        (PlaySession, "sessions"),
        (TrackFingerprint, "fingerprints"),
    ):
        remaining = session.scalar(
            select(func.count()).select_from(model).where(model.track_id == source_id)
        )
        if remaining:
            problems.append(f"{remaining} {label} still point at the source")
    if session.scalar(select(func.count()).select_from(Track).where(Track.id == target_id)) != 1:
        problems.append("target track is missing")

    expected = (
        totals_before[0] - 1,
        totals_before[1] - dropped,
        totals_before[2],
        totals_before[3],
        totals_before[4] - dropped_fingerprints,
    )
    actual = _totals(session)
    if actual != expected:
        problems.append(f"row counts changed: expected {expected}, got {actual}")
    return problems


def _totals(session: Session) -> tuple[int, int, int, int, int]:
    return (
        int(session.scalar(select(func.count()).select_from(Track)) or 0),
        int(session.scalar(select(func.count()).select_from(TrackIdentity)) or 0),
        int(session.scalar(select(func.count()).select_from(PlaySegment)) or 0),
        int(session.scalar(select(func.count()).select_from(PlaySession)) or 0),
        int(session.scalar(select(func.count()).select_from(TrackFingerprint)) or 0),
    )


def _under_prefix(value: str, prefix: str) -> bool:
    return value == prefix or value.startswith(prefix + "/")


def _track_ref(track: Track, segments: int) -> TrackRef:
    return TrackRef(
        id=track.id,
        title=track.title,
        artists=track.artists,
        album=track.album,
        segments=int(segments),
    )
