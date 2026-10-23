"""Text and identity normalization.

Identities are what let the collector recognize the same track across plays,
tag edits and file moves. A path identity is preferred because it survives
retagging; a metadata identity is the fallback for streams and for tracks that
have no path.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable


def normalize_text(value: str) -> str:
    """Normalize human text for comparison, not for display."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


def normalize_path(value: str) -> str:
    """Normalize a local path so Windows case and separator differences do not matter."""
    path = value.strip().replace("\\", "/")
    path = re.sub(r"/+", "/", path)
    return path.casefold()


def metadata_identity(title: str, artists: Iterable[str]) -> str:
    """Build an order-insensitive canonical key for a track's metadata."""
    payload = {
        "title": normalize_text(title),
        "artists": sorted({normalize_text(artist) for artist in artists if artist.strip()}),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
