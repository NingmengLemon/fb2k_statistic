"""Domain types shared by the collector, storage and migration layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from fb2k_statistic.utils.identity import metadata_identity, normalize_path

PlaybackState = Literal["stopped", "playing", "paused"]
IdentityKind = Literal["path", "metadata", "legacy"]
SegmentEndReason = Literal[
    "switch",
    "finished",
    "repeat",
    "suspend",
    "pause",
    "stop",
    "disconnect",
    "shutdown",
    "legacy",
    "recovered",
]


@dataclass(frozen=True, slots=True)
class TrackKey:
    """A lookup key in the track identity table."""

    kind: IdentityKind
    value: str


@dataclass(frozen=True, slots=True)
class TrackMetadata:
    """Metadata observed for the currently playing item."""

    title: str
    artists: tuple[str, ...] = ()
    album: str | None = None
    length_seconds: float | None = None
    path: str | None = None

    @property
    def metadata_key(self) -> TrackKey:
        return TrackKey("metadata", metadata_identity(self.title, self.artists))

    @property
    def path_key(self) -> TrackKey | None:
        if not self.path or "://" in self.path:
            return None
        return TrackKey("path", normalize_path(self.path))

    @property
    def play_key(self) -> TrackKey:
        """Identity used to recognize consecutive snapshots of the same play."""
        return self.path_key or self.metadata_key

    def identity_keys(self) -> tuple[TrackKey, ...]:
        """All identities that should point at the resulting track.

        The path comes first: a known path must win over a colliding metadata
        key, otherwise a retagged file would be attributed to another track.
        """
        keys: list[TrackKey] = []
        path_key = self.path_key
        if path_key is not None:
            keys.append(path_key)
        keys.append(self.metadata_key)
        return tuple(keys)


@dataclass(frozen=True, slots=True)
class PlaybackContext:
    """Playlist position and playback order captured alongside a play."""

    playlist_id: str | None = None
    playlist_index: int | None = None
    playlist_item_index: int | None = None
    playback_mode: str | None = None

    def merge(self, newer: PlaybackContext) -> PlaybackContext:
        """Fill fields with non-None values from ``newer`` while keeping prior context."""
        return PlaybackContext(
            playlist_id=newer.playlist_id if newer.playlist_id is not None else self.playlist_id,
            playlist_index=(
                newer.playlist_index if newer.playlist_index is not None else self.playlist_index
            ),
            playlist_item_index=(
                newer.playlist_item_index
                if newer.playlist_item_index is not None
                else self.playlist_item_index
            ),
            playback_mode=(
                newer.playback_mode if newer.playback_mode is not None else self.playback_mode
            ),
        )


@dataclass(frozen=True, slots=True)
class PlaybackSnapshot:
    """A single observation of the player state."""

    state: PlaybackState
    metadata: TrackMetadata | None
    position: float
    duration: float
    monotonic: float
    wall_time: datetime
    metadata_source: str = "fb2k"
    metadata_mismatch: tuple[str, ...] = ()
    context: PlaybackContext = field(default_factory=PlaybackContext)


@dataclass(frozen=True, slots=True)
class OpenPlaySession:
    """A segment that is still being listened to.

    The collector mirrors this state into ``play_sessions`` so that a finished
    segment survives a hard kill. ``last_position`` is the estimated playback
    position at the checkpoint, not necessarily the final one.
    """

    id: str
    metadata: TrackMetadata
    started_at: datetime
    start_position: float | None
    listened_seconds: float
    last_position: float | None
    last_seen: datetime
    seeked: bool = False
    metadata_source: str = "fb2k"
    metadata_mismatch: tuple[str, ...] = ()
    context: PlaybackContext = field(default_factory=PlaybackContext)


@dataclass(frozen=True, slots=True)
class CompletedSegment:
    """One contiguous listening segment ready to be persisted."""

    metadata: TrackMetadata
    started_at: datetime
    listened_seconds: float
    start_position: float | None
    end_position: float | None
    end_reason: SegmentEndReason
    session_id: str | None = None
    seeked: bool = False
    metadata_source: str = "fb2k"
    metadata_mismatch: tuple[str, ...] = ()
    context: PlaybackContext = field(default_factory=PlaybackContext)
