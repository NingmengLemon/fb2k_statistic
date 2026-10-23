"""Artist field splitting.

foobar2000 and different taggers disagree about how multiple artists are
separated. The collector keeps the raw field on the track and derives a stable
artist list from it, without splitting names that contain a delimiter.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_PLACEHOLDER = "\x00{}\x00"


def _clean(values: Sequence[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = value.strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _split_preserving(text: str, delimiter: str, preserved: Sequence[str]) -> list[str]:
    protected = sorted(
        (name for name in preserved if name and delimiter in name), key=len, reverse=True
    )
    replacements: list[tuple[str, str]] = []
    for index, name in enumerate(protected):
        placeholder = _PLACEHOLDER.format(index)
        updated, count = re.subn(re.escape(name), placeholder, text, flags=re.IGNORECASE)
        if count:
            replacements.append((placeholder, name))
            text = updated

    parts: list[str] = []
    for part in text.split(delimiter):
        for placeholder, name in replacements:
            part = part.replace(placeholder, name)
        parts.append(part)
    return parts


def split_artists(
    raw: str | Sequence[str] | None,
    delimiters: Sequence[str],
    preserved: Sequence[str] = (),
) -> list[str]:
    """Return the artist list encoded in a tag value.

    A value that is already a multi-value field is used as is. A single string
    is split by the first delimiter that actually produces more than one part,
    which mirrors how the source players behave.
    """
    if raw is None:
        return []

    values = [raw] if isinstance(raw, str) else [str(value) for value in raw]

    if len(values) > 1:
        return _clean(values)

    text = values[0] if values else ""
    if not text.strip():
        return []

    for delimiter in delimiters:
        if not delimiter or delimiter not in text:
            continue
        parts = _clean(_split_preserving(text, delimiter, preserved))
        return parts

    return _clean([text])
