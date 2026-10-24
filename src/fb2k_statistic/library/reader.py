"""Read tags from local audio files with tinytag.

The dependency is optional: without the ``library`` extra every read returns
``None`` and the collector keeps using beefweb metadata. Reads happen in a
worker thread with a timeout, and success is cached by ``(path, mtime, size)``
so a playing track is not reread on every update.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

try:
    from tinytag import TinyTag
except ImportError:  # pragma: no cover - exercised by patching TinyTag to None
    TinyTag = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_OTHER_ARTIST_KEYS = ("artist", "artists")


@dataclass(frozen=True, slots=True)
class FileTags:
    """What a local file reports about itself."""

    path: str
    title: str | None
    artists: tuple[str, ...]
    album: str | None
    length_seconds: float | None


class TagReader(Protocol):
    """The subset of :class:`LibraryReader` used by the collector and checks."""

    @property
    def available(self) -> bool: ...

    def allowed(self, path: str | None) -> bool: ...

    def read(self, path: str | None) -> FileTags | None: ...

    async def read_async(self, path: str | None) -> FileTags | None: ...


class LibraryReader:
    """Read and cache local file tags."""

    def __init__(
        self,
        *,
        cache_size: int = 512,
        timeout: float = 2.0,
        roots: tuple[str, ...] | list[str] = (),
    ) -> None:
        self._cache: OrderedDict[tuple[str, int, int], FileTags | None] = OrderedDict()
        self._cache_size = max(1, cache_size)
        self._timeout = timeout
        self._roots = tuple(Path(root).expanduser() for root in roots)
        if TinyTag is None:
            logger.warning(
                "tinytag is not installed; file tags are disabled, "
                "install the library extra to enable them"
            )
        if self._roots:
            logger.info(
                "library reads are limited to %s",
                ", ".join(str(root) for root in self._roots),
            )

    @property
    def available(self) -> bool:
        return TinyTag is not None

    @property
    def roots(self) -> tuple[Path, ...]:
        return self._roots

    def allowed(self, path: str | None) -> bool:
        """Whether a path is readable under the configured roots."""
        if not path:
            return False
        if not self._roots:
            return True
        try:
            resolved = Path(path).resolve()
        except OSError:
            return False
        for root in self._roots:
            try:
                resolved.relative_to(root.resolve())
            except (OSError, ValueError):
                continue
            return True
        return False

    def read(self, path: str | None) -> FileTags | None:
        """Read tags for one local path, returning ``None`` on any failure."""
        if TinyTag is None or not path or "://" in path:
            return None
        candidate = Path(path)
        if not candidate.is_absolute() or not self.allowed(path):
            return None
        try:
            stat = candidate.stat()
        except OSError as exc:
            logger.warning("cannot access library file %s: %s", path, exc)
            return None

        key = (str(candidate), stat.st_mtime_ns, stat.st_size)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]

        tags = self._read_uncached(candidate)
        self._cache[key] = tags
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return tags

    async def read_async(self, path: str | None) -> FileTags | None:
        """Read tags in a worker thread without blocking the event loop."""
        if TinyTag is None or not path:
            return None
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.read, path), timeout=self._timeout)
        except TimeoutError:
            logger.warning("reading tags from %s timed out after %.1fs", path, self._timeout)
            return None

    def _read_uncached(self, path: Path) -> FileTags | None:
        if TinyTag is None:  # pragma: no cover - guarded by read()
            return None
        try:
            tag = TinyTag.get(str(path), image=False)
        except Exception as exc:
            logger.warning("cannot read tags from %s: %s", path, exc)
            return None

        title = _clean(tag.title)
        album = _clean(tag.album)
        artists = _artist_values(tag)
        duration = tag.duration
        length = float(duration) if duration is not None and duration > 0 else None
        if title is None and album is None and not artists and length is None:
            return None
        return FileTags(
            path=str(path),
            title=title,
            artists=artists,
            album=album,
            length_seconds=length,
        )


def _artist_values(tag: Any) -> tuple[str, ...]:
    """Merge tinytag's first value with the remaining multi-value ones."""
    values: list[str] = []
    primary = getattr(tag, "artist", None)
    if primary:
        values.append(str(primary))
    other = getattr(tag, "other", None) or {}
    for key in _OTHER_ARTIST_KEYS:
        raw = other.get(key)
        if isinstance(raw, (list, tuple)):
            values.extend(str(item) for item in raw if item)
        elif raw:
            values.append(str(raw))
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None
