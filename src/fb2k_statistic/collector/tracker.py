"""Turn player snapshots into listening segments.

The tracker is pure logic: it receives observations and returns completed
segments. No I/O happens here, which makes the state machine easy to test.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from fb2k_statistic.domain import (
    CompletedSegment,
    OpenPlaySession,
    PlaybackSnapshot,
    PlaybackState,
    SegmentEndReason,
    TrackKey,
    TrackMetadata,
)
from fb2k_statistic.utils.time import utcnow

_SEEK_TOLERANCE_SECONDS = 3.0
_START_SEEK_THRESHOLD_SECONDS = 1.0


@dataclass(slots=True)
class _OpenSegment:
    id: str
    key: TrackKey
    metadata: TrackMetadata
    started_at: datetime
    start_position: float
    last_monotonic: float
    last_position: float
    last_state: PlaybackState
    listened: float = 0.0
    seeked: bool = False
    metadata_source: str = "fb2k"
    metadata_mismatch: tuple[str, ...] = ()


class PlaybackTracker:
    """Accumulate listening time and close a segment on pause, switch or stop."""

    def __init__(
        self,
        *,
        monotonic_fn: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] = utcnow,
    ) -> None:
        self._monotonic = monotonic_fn
        self._now = now_fn
        self._open: _OpenSegment | None = None

    @property
    def has_open_segment(self) -> bool:
        return self._open is not None

    @property
    def open_session_id(self) -> str | None:
        return self._open.id if self._open is not None else None

    def checkpoint(self, monotonic: float, now: datetime) -> OpenPlaySession | None:
        """Snapshot the open segment for crash recovery.

        Listening time up to ``monotonic`` is accounted for before returning,
        so the value is authoritative and a later checkpoint or close only adds
        the time that follows. Returns ``None`` when no segment is open.
        """
        segment = self._open
        if segment is None:
            return None
        self._accumulate(monotonic)
        segment.last_monotonic = monotonic
        return OpenPlaySession(
            id=segment.id,
            metadata=segment.metadata,
            started_at=segment.started_at,
            start_position=segment.start_position,
            listened_seconds=max(0.0, segment.listened),
            last_position=segment.last_position,
            last_seen=now,
            seeked=segment.seeked,
            metadata_source=segment.metadata_source,
            metadata_mismatch=segment.metadata_mismatch,
        )

    def handle(self, snapshot: PlaybackSnapshot) -> list[CompletedSegment]:
        completed: list[CompletedSegment] = []
        metadata = snapshot.metadata
        key = metadata.play_key if metadata is not None else None

        if self._open is not None:
            segment = self._open
            elapsed = snapshot.monotonic - segment.last_monotonic
            self._accumulate(snapshot.monotonic)
            if key != segment.key:
                completed.append(self._close("stop" if key is None else "switch"))
            elif (
                snapshot.state == "playing"
                and segment.last_state == "playing"
                and elapsed > 0
                and abs((snapshot.position - segment.last_position) - elapsed)
                > _SEEK_TOLERANCE_SECONDS
            ):
                segment.seeked = True

        if self._open is None:
            if key is not None and snapshot.state == "playing":
                assert metadata is not None
                self._open = _OpenSegment(
                    id=uuid4().hex,
                    key=key,
                    metadata=metadata,
                    started_at=snapshot.wall_time,
                    start_position=snapshot.position,
                    last_monotonic=snapshot.monotonic,
                    last_position=snapshot.position,
                    last_state="playing",
                    seeked=snapshot.position > _START_SEEK_THRESHOLD_SECONDS,
                    metadata_source=snapshot.metadata_source,
                    metadata_mismatch=snapshot.metadata_mismatch,
                )
            return completed

        segment = self._open
        segment.last_monotonic = snapshot.monotonic
        segment.last_position = snapshot.position
        if metadata is not None:
            segment.metadata = metadata
            segment.metadata_source = snapshot.metadata_source
            segment.metadata_mismatch = snapshot.metadata_mismatch

        if snapshot.state == "paused":
            completed.append(self._close("pause"))
        elif snapshot.state == "stopped":
            completed.append(self._close("stop"))
        else:
            segment.last_state = "playing"

        return completed

    def flush(self, reason: SegmentEndReason) -> list[CompletedSegment]:
        if self._open is None:
            return []
        self._accumulate(self._monotonic())
        return [self._close(reason)]

    def _accumulate(self, monotonic: float) -> None:
        segment = self._open
        if segment is not None and segment.last_state == "playing":
            segment.listened += max(0.0, monotonic - segment.last_monotonic)

    def _close(self, reason: SegmentEndReason) -> CompletedSegment:
        segment = self._open
        assert segment is not None
        self._open = None
        return CompletedSegment(
            metadata=segment.metadata,
            started_at=segment.started_at,
            listened_seconds=max(0.0, segment.listened),
            start_position=segment.start_position,
            end_position=segment.last_position,
            end_reason=reason,
            session_id=segment.id,
            seeked=segment.seeked,
            metadata_source=segment.metadata_source,
            metadata_mismatch=segment.metadata_mismatch,
        )
