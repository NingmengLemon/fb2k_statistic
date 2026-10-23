"""Read-only music library access and metadata calibration."""

from __future__ import annotations

from fb2k_statistic.library.merge import LibraryMergeResult, merge_library_metadata
from fb2k_statistic.library.reader import FileTags, LibraryReader, TagReader

__all__ = [
    "FileTags",
    "LibraryMergeResult",
    "LibraryReader",
    "TagReader",
    "merge_library_metadata",
]
