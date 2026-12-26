"""Backfill path identities for legacy tracks from local music library roots.

Legacy databases migrated from older versions only carry title, artists and
album. This module scans configured local library folders read-only, verifies
embedded audio tags with the same artist-splitting and normalization rules as
the live collector, and links unambiguous matches back to ``kind='path'``
identities inside a single verified transaction.
"""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import (
    PlaySegment,
    PlaySession,
    Track,
    TrackFingerprint,
    TrackIdentity,
)
from fb2k_statistic.errors import MaintenanceError
from fb2k_statistic.library.reader import LibraryReader, TagReader
from fb2k_statistic.utils.artists import split_artists
from fb2k_statistic.utils.identity import metadata_identity, normalize_path, normalize_text
from fb2k_statistic.utils.time import utcnow

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = frozenset(
    {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac", ".wma", ".ape", ".wv"}
)


@dataclass(frozen=True, slots=True)
class BackfillMatch:
    track_id: str
    title: str
    artists: str
    path: str
    album_filled: bool = False
    length_filled: bool = False


@dataclass(frozen=True, slots=True)
class AmbiguousTrack:
    track_id: str
    title: str
    artists: str
    candidates: list[str]


@dataclass(frozen=True, slots=True)
class BackfillReport:
    roots: list[str]
    dry_run: bool
    files_scanned: int = 0
    files_indexed: int = 0
    files_unreadable: int = 0
    tracks_without_path: int = 0
    matched: list[BackfillMatch] = field(default_factory=list)
    ambiguous: list[AmbiguousTrack] = field(default_factory=list)
    already_linked: int = 0
    unmatched: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "roots": self.roots,
            "dry_run": self.dry_run,
            "files_scanned": self.files_scanned,
            "files_indexed": self.files_indexed,
            "files_unreadable": self.files_unreadable,
            "tracks_without_path": self.tracks_without_path,
            "matched_count": len(self.matched),
            "ambiguous_count": len(self.ambiguous),
            "already_linked": self.already_linked,
            "unmatched": self.unmatched,
            "matched": [asdict(item) for item in self.matched],
            "ambiguous": [asdict(item) for item in self.ambiguous],
        }

    def render(self, *, sample_limit: int = 20) -> str:
        suffix = " (dry run)" if self.dry_run else ""
        lines = [
            f"identity backfill{suffix}",
            f"  roots: {', '.join(self.roots)}",
            (
                f"  library files: {self.files_scanned} scanned, "
                f"{self.files_indexed} indexed, {self.files_unreadable} unreadable/untagged"
            ),
            f"  tracks without path: {self.tracks_without_path}",
            f"  matched: {len(self.matched)}",
            f"  ambiguous (skipped): {len(self.ambiguous)}",
            f"  already linked elsewhere (skipped): {self.already_linked}",
            f"  unmatched: {self.unmatched}",
        ]
        if self.matched:
            lines.append("  sample matches:")
            for item in self.matched[:sample_limit]:
                label = f"{item.artists} - {item.title}" if item.artists else item.title
                lines.append(f"    {item.track_id}  {label} -> {item.path}")
            if len(self.matched) > sample_limit:
                lines.append(f"    ... and {len(self.matched) - sample_limit} more")
        if self.ambiguous:
            lines.append("  sample ambiguous:")
            for item in self.ambiguous[:sample_limit]:
                label = f"{item.artists} - {item.title}" if item.artists else item.title
                lines.append(f"    {item.track_id}  {label} ({len(item.candidates)} candidates)")
            if len(self.ambiguous) > sample_limit:
                lines.append(f"    ... and {len(self.ambiguous) - sample_limit} more")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class _ScannedFile:
    canonical_path: str
    album: str | None
    album_norm: str
    length_seconds: float | None


def backfill_path_identities(
    session_factory: sessionmaker[Session],
    *,
    roots: Sequence[Path | str],
    delimiters: Sequence[str] = ("/", ","),
    preserved: Sequence[str] = (),
    artist_join: str = "|",
    dry_run: bool = False,
    reader: TagReader | None = None,
) -> BackfillReport:
    """Link legacy tracks without path identities to verified local audio files."""
    resolved_roots = _validate_roots(roots)
    tag_reader = reader or LibraryReader(cache_size=64)
    if not tag_reader.available:
        raise MaintenanceError(
            "tinytag is required for identity backfill; install the library extra"
        )

    files_scanned, files_unreadable, by_meta_key = _scan_roots(
        resolved_roots,
        tag_reader=tag_reader,
        delimiters=delimiters,
        preserved=preserved,
    )
    files_indexed = sum(len(items) for items in by_meta_key.values())

    with session_factory() as session:
        existing_path_rows = session.execute(
            select(TrackIdentity.track_id, TrackIdentity.value).where(TrackIdentity.kind == "path")
        ).all()
        tracks_with_path = {row[0] for row in existing_path_rows}
        existing_paths = {normalize_path(row[1]): row[0] for row in existing_path_rows}

        all_tracks = session.scalars(select(Track).order_by(Track.id)).all()
        candidates_tracks = [track for track in all_tracks if track.id not in tracks_with_path]

        matched: list[BackfillMatch] = []
        ambiguous: list[AmbiguousTrack] = []
        already_linked = 0
        unmatched = 0
        proposed_by_path: dict[str, list[tuple[Track, _ScannedFile]]] = defaultdict(list)

        for track in candidates_tracks:
            track_artists = split_artists(track.artists or None, (artist_join,), preserved)
            meta_key = metadata_identity(track.title, track_artists)
            file_hits = by_meta_key.get(meta_key)
            if not file_hits:
                unmatched += 1
                continue

            chosen = _disambiguate(track, file_hits)
            if chosen is None:
                ambiguous.append(
                    AmbiguousTrack(
                        track_id=track.id,
                        title=track.title,
                        artists=track.artists,
                        candidates=[item.canonical_path for item in file_hits],
                    )
                )
                continue

            owner = existing_paths.get(chosen.canonical_path)
            if owner is not None and owner != track.id:
                already_linked += 1
                continue

            proposed_by_path[chosen.canonical_path].append((track, chosen))

        updates: list[tuple[Track, _ScannedFile, BackfillMatch]] = []
        for canonical_path, claimants in proposed_by_path.items():
            if len(claimants) > 1:
                # Multiple unlinked legacy tracks compete for the same file;
                # skip all of them so the user can merge duplicates explicitly.
                for track, _ in claimants:
                    ambiguous.append(
                        AmbiguousTrack(
                            track_id=track.id,
                            title=track.title,
                            artists=track.artists,
                            candidates=[canonical_path],
                        )
                    )
                continue
            track, chosen = claimants[0]
            album_filled = track.album is None and chosen.album is not None
            length_filled = track.length_seconds is None and chosen.length_seconds is not None
            match = BackfillMatch(
                track_id=track.id,
                title=track.title,
                artists=track.artists,
                path=chosen.canonical_path,
                album_filled=album_filled,
                length_filled=length_filled,
            )
            matched.append(match)
            updates.append((track, chosen, match))

        if not dry_run and updates:
            before_counts = _table_counts(session)
            now = utcnow()
            for track, scanned, match in updates:
                session.add(
                    TrackIdentity(
                        track_id=track.id,
                        kind="path",
                        value=scanned.canonical_path,
                    )
                )
                changed = False
                if match.album_filled:
                    track.album = scanned.album
                    changed = True
                if match.length_filled:
                    track.length_seconds = scanned.length_seconds
                    changed = True
                if changed:
                    track.updated_at = now
            session.flush()
            after_counts = _table_counts(session)
            expected_counts = {
                **before_counts,
                "track_identities": before_counts["track_identities"] + len(updates),
            }
            if after_counts != expected_counts:
                session.rollback()
                raise MaintenanceError(
                    "identity backfill verification failed: "
                    f"expected {expected_counts}, got {after_counts}"
                )
            session.commit()

    return BackfillReport(
        roots=[str(root) for root in resolved_roots],
        dry_run=dry_run,
        files_scanned=files_scanned,
        files_indexed=files_indexed,
        files_unreadable=files_unreadable,
        tracks_without_path=len(candidates_tracks),
        matched=matched,
        ambiguous=ambiguous,
        already_linked=already_linked,
        unmatched=unmatched,
    )


def _validate_roots(roots: Sequence[Path | str]) -> list[Path]:
    if not roots:
        raise MaintenanceError(
            "at least one library root is required; pass --library-root or set library_roots"
        )
    resolved: list[Path] = []
    seen: set[Path] = set()
    for raw in roots:
        path = Path(raw).expanduser()
        if not path.is_dir():
            raise MaintenanceError(f"library root is not a directory: {path}")
        full = path.resolve()
        if full not in seen:
            seen.add(full)
            resolved.append(full)
    return resolved


def _scan_roots(
    roots: Sequence[Path],
    *,
    tag_reader: TagReader,
    delimiters: Sequence[str],
    preserved: Sequence[str],
) -> tuple[int, int, dict[str, list[_ScannedFile]]]:
    files_scanned = 0
    files_unreadable = 0
    seen_paths: set[str] = set()
    by_meta_key: dict[str, list[_ScannedFile]] = defaultdict(list)

    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
            for filename in sorted(filenames):
                ext = os.path.splitext(filename)[1].lower()
                if ext not in AUDIO_EXTENSIONS:
                    continue
                full_path = Path(dirpath) / filename
                canonical = normalize_path(str(full_path))
                if canonical in seen_paths:
                    continue
                seen_paths.add(canonical)
                files_scanned += 1
                tags = tag_reader.read(str(full_path))
                if tags is None or not tags.title:
                    files_unreadable += 1
                    continue
                artists = split_artists(tags.artists or None, delimiters, preserved)
                key = metadata_identity(tags.title, artists)
                by_meta_key[key].append(
                    _ScannedFile(
                        canonical_path=canonical,
                        album=tags.album,
                        album_norm=normalize_text(tags.album or ""),
                        length_seconds=tags.length_seconds,
                    )
                )

    return files_scanned, files_unreadable, by_meta_key


def _disambiguate(track: Track, candidates: list[_ScannedFile]) -> _ScannedFile | None:
    if len(candidates) == 1:
        return candidates[0]
    track_album_norm = normalize_text(track.album or "")
    if track_album_norm:
        album_matches = [item for item in candidates if item.album_norm == track_album_norm]
        if len(album_matches) == 1:
            return album_matches[0]
    return None


def _table_counts(session: Session) -> dict[str, int]:
    return {
        "tracks": int(session.scalar(select(func.count(Track.id))) or 0),
        "track_identities": int(session.scalar(select(func.count(TrackIdentity.id))) or 0),
        "play_segments": int(session.scalar(select(func.count(PlaySegment.id))) or 0),
        "play_sessions": int(session.scalar(select(func.count(PlaySession.id))) or 0),
        "track_fingerprints": int(session.scalar(select(func.count(TrackFingerprint.id))) or 0),
    }
