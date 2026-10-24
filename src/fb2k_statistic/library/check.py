"""Compare recorded track metadata with the tags stored in the files."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import Track, TrackFingerprint, TrackIdentity
from fb2k_statistic.domain import TrackMetadata
from fb2k_statistic.library.merge import merge_library_metadata
from fb2k_statistic.library.reader import FileTags, TagReader
from fb2k_statistic.utils.artists import split_artists
from fb2k_statistic.utils.identity import normalize_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FieldDifference:
    field: str
    observed: str | None
    file: str | None


@dataclass(frozen=True, slots=True)
class TrackCheck:
    track_id: str
    path: str
    title: str
    differences: list[FieldDifference] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class LibraryCheckReport:
    checked: int = 0
    skipped: int = 0
    missing: list[TrackCheck] = field(default_factory=list)
    unreadable: list[TrackCheck] = field(default_factory=list)
    without_tags: list[TrackCheck] = field(default_factory=list)
    differing: list[TrackCheck] = field(default_factory=list)
    file_changed: list[TrackCheck] = field(default_factory=list)

    @property
    def problems(self) -> int:
        return (
            len(self.missing)
            + len(self.unreadable)
            + len(self.without_tags)
            + len(self.differing)
            + len(self.file_changed)
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "checked": self.checked,
            "skipped": self.skipped,
            "problems": self.problems,
            "missing": [asdict(item) for item in self.missing],
            "unreadable": [asdict(item) for item in self.unreadable],
            "without_tags": [asdict(item) for item in self.without_tags],
            "differing": [asdict(item) for item in self.differing],
            "file_changed": [asdict(item) for item in self.file_changed],
        }

    def render(self) -> str:
        lines = [
            f"checked: {self.checked} path(s), skipped: {self.skipped}",
            f"missing files: {len(self.missing)}",
            f"unreadable files: {len(self.unreadable)}",
            f"files without tags: {len(self.without_tags)}",
            f"metadata differences: {len(self.differing)}",
            f"files changed since the fingerprint scan: {len(self.file_changed)}",
        ]
        for check in self.missing:
            lines.append(f"  missing: {check.path} (track {check.track_id})")
        for check in self.unreadable:
            lines.append(f"  unreadable: {check.path} (track {check.track_id})")
        for check in self.without_tags:
            lines.append(f"  no tags: {check.path} (track {check.track_id})")
        for check in self.file_changed:
            lines.append(f"  changed: {check.path} (track {check.track_id})")
        for check in self.differing:
            lines.append(f"  differs: {check.path} (track {check.track_id})")
            for difference in check.differences:
                lines.append(
                    f"    {difference.field}: recorded={difference.observed!r} "
                    f"file={difference.file!r}"
                )
        return "\n".join(lines)


def check_library(
    session_factory: sessionmaker[Session],
    reader: TagReader,
    *,
    artist_join: str = "|",
    delimiters: Sequence[str] = ("/", ","),
    preserved: Sequence[str] = (),
    limit: int | None = 200,
) -> LibraryCheckReport:
    """Read known local paths and compare them with recorded metadata."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    missing: list[TrackCheck] = []
    unreadable: list[TrackCheck] = []
    without_tags: list[TrackCheck] = []
    differing: list[TrackCheck] = []
    file_changed: list[TrackCheck] = []
    checked = 0
    skipped = 0

    with session_factory() as session:
        rows = session.execute(
            select(TrackIdentity, Track)
            .join(Track, TrackIdentity.track_id == Track.id)
            .where(TrackIdentity.kind == "path")
            .order_by(TrackIdentity.track_id, TrackIdentity.id)
        ).all()
        baselines: dict[str, TrackFingerprint] = {}
        if inspect(session.get_bind()).has_table("track_fingerprints"):
            for row in session.scalars(
                select(TrackFingerprint).order_by(TrackFingerprint.track_id, TrackFingerprint.id)
            ):
                baselines.setdefault(row.track_id, row)

    seen: set[str] = set()
    for identity, track in rows:
        if track.id in seen:
            continue
        seen.add(track.id)
        if limit is not None and checked >= limit:
            break
        if not reader.allowed(identity.value):
            skipped += 1
            continue
        checked += 1
        check = TrackCheck(track_id=track.id, path=identity.value, title=track.title)
        try:
            stat = Path(identity.value).stat()
        except OSError:
            stat = None
        tags = reader.read(identity.value)
        if tags is None:
            if stat is None:
                missing.append(check)
            else:
                unreadable.append(check)
            continue

        baseline = baselines.get(track.id)
        if (
            baseline is not None
            and stat is not None
            and (
                baseline.file_mtime_ns != stat.st_mtime_ns
                or baseline.file_size != stat.st_size
                or normalize_path(baseline.path) != normalize_path(identity.value)
            )
        ):
            file_changed.append(check)
            continue

        observed = TrackMetadata(
            title=track.title,
            artists=tuple(split_artists(track.artists, (artist_join,))),
            album=track.album,
            length_seconds=track.length_seconds,
            path=identity.value,
        )
        merged = merge_library_metadata(observed, tags, delimiters=delimiters, preserved=preserved)
        if merged.source == "fb2k":
            without_tags.append(check)
        elif merged.mismatch:
            differing.append(
                TrackCheck(
                    track_id=check.track_id,
                    path=check.path,
                    title=check.title,
                    differences=[
                        difference
                        for field in merged.mismatch
                        if (difference := _difference(field, observed, tags, artist_join))
                        is not None
                    ],
                )
            )

    return LibraryCheckReport(
        checked=checked,
        skipped=skipped,
        missing=missing,
        unreadable=unreadable,
        without_tags=without_tags,
        differing=differing,
        file_changed=file_changed,
    )


def _difference(
    field: str, observed: TrackMetadata, tags: FileTags, artist_join: str
) -> FieldDifference | None:
    if field == "title":
        return FieldDifference("title", observed.title, tags.title)
    if field == "artists":
        return FieldDifference(
            "artists",
            artist_join.join(observed.artists) or None,
            artist_join.join(tags.artists) or None,
        )
    if field == "album":
        return FieldDifference("album", observed.album, tags.album)
    if field == "length":
        observed_length = (
            f"{observed.length_seconds:.3f}" if observed.length_seconds is not None else None
        )
        file_length = f"{tags.length_seconds:.3f}" if tags.length_seconds is not None else None
        return FieldDifference("length", observed_length, file_length)
    return None
