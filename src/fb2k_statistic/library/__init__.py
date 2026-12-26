"""Read-only music library access and metadata calibration."""

from __future__ import annotations

from fb2k_statistic.library.backfill import (
    AmbiguousTrack,
    BackfillMatch,
    BackfillReport,
    backfill_path_identities,
)
from fb2k_statistic.library.merge import LibraryMergeResult, merge_library_metadata
from fb2k_statistic.library.reader import FileTags, LibraryReader, TagReader

__all__ = [
    "AmbiguousTrack",
    "BackfillMatch",
    "BackfillReport",
    "FileTags",
    "LibraryMergeResult",
    "LibraryReader",
    "TagReader",
    "backfill_path_identities",
    "merge_library_metadata",
]
