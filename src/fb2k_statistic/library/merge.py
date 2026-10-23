"""Merge file tags into the metadata observed through beefweb.

File tags win when a field is present, because they are what the file actually
says; an empty file field keeps the value reported by the player. A title that
is missing everywhere falls back to the file stem, matching foobar2000.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from fb2k_statistic.domain import TrackMetadata
from fb2k_statistic.library.reader import FileTags
from fb2k_statistic.utils.artists import split_artists
from fb2k_statistic.utils.identity import normalize_text

_LENGTH_TOLERANCE_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class LibraryMergeResult:
    metadata: TrackMetadata
    source: str
    mismatch: tuple[str, ...]


def merge_library_metadata(
    observed: TrackMetadata,
    tags: FileTags,
    *,
    delimiters: Sequence[str],
    preserved: Sequence[str] = (),
) -> LibraryMergeResult:
    """Combine player metadata with the tags read from the file."""
    mismatches: list[str] = []
    used_file = False

    title = observed.title
    if tags.title:
        if observed.title and normalize_text(tags.title) != normalize_text(observed.title):
            mismatches.append("title")
        title = tags.title
        used_file = True
    elif not title:
        title = Path(tags.path).stem

    artists = observed.artists
    file_artists = tuple(split_artists(tags.artists or None, delimiters, preserved))
    if file_artists:
        if observed.artists and _artists_differ(observed.artists, file_artists):
            mismatches.append("artists")
        artists = file_artists
        used_file = True

    album = observed.album
    if tags.album:
        if observed.album and normalize_text(tags.album) != normalize_text(observed.album):
            mismatches.append("album")
        album = tags.album
        used_file = True

    length = observed.length_seconds
    if tags.length_seconds is not None:
        if (
            observed.length_seconds is not None
            and abs(tags.length_seconds - observed.length_seconds) > _LENGTH_TOLERANCE_SECONDS
        ):
            mismatches.append("length")
        length = tags.length_seconds
        used_file = True

    metadata = TrackMetadata(
        title=title,
        artists=artists,
        album=album,
        length_seconds=length,
        path=observed.path,
    )
    return LibraryMergeResult(
        metadata=metadata,
        source="file" if used_file else "fb2k",
        mismatch=tuple(mismatches),
    )


def _artists_differ(observed: Sequence[str], file_artists: Sequence[str]) -> bool:
    return {normalize_text(artist) for artist in observed} != {
        normalize_text(artist) for artist in file_artists
    }
