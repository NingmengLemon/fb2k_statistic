"""Small playback calculations shared by the collector and exporters."""

from __future__ import annotations


def completion_ratio(listened_seconds: float, length_seconds: float | None) -> float | None:
    """Return the listened fraction, clamped to 0..1, or None without a length."""
    if length_seconds is None or length_seconds <= 0:
        return None
    return max(0.0, min(1.0, listened_seconds / length_seconds))
