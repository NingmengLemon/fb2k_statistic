"""Playback statistics collector for foobar2000 via the beefweb plugin."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("fb2k-statistic")
except PackageNotFoundError:  # pragma: no cover - only when running from a source tree
    __version__ = "0.10.0"
