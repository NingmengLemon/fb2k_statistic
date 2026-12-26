"""Turn player snapshots into listening segments.

The tracker is pure logic: it receives observations and returns completed
segments. No I/O happens here, which makes the state machine easy to test.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from fb2k_statistic.domain import (
    CompletedSegment,
    OpenPlaySession,
    PlaybackContext,
    PlaybackSnapshot,
    PlaybackState,
    SegmentEndReason,
    TrackKey,
    TrackMetadata,
)
from fb2k_statistic.utils.time import utcnow

_SEEK_TOLERANCE_SECONDS = 3.0
_START_SEEK_THRESHOLD_SECONDS = 1.0
_FINISH_TOLERANCE_SECONDS = 3.0
_REPEAT_START_THRESHOLD_SECONDS = 3.0
_MIN_REPEAT_TRACK_SECONDS = 5.0
_SUSPEND_GAP_SECONDS = 300.0
_SUSPEND_POSITION_DRIFT_SECONDS = 60.0


@dataclass(slots=True)
class _OpenSegment:
    id: str
    key: TrackKey
    metadata: TrackMetadata
    started_at: datetime
    start_position: float
    last_monotonic: float
    last_wall_time: datetime
    anchor_position: float
    anchor_monotonic: float
    last_state: PlaybackState
    duration: float | None = None
    listened: float = 0.0
    seeked: bool = False
    metadata_source: str = "fb2k"
    metadata_mismatch: tuple[str, ...] = ()
    context: PlaybackContext = field(default_factory=PlaybackContext)

    @property
    def effective_length(self) -> float | None:
        length = self.metadata.length_seconds
        if length is not None and length > 0:
            return length
        if self.duration is not None and self.duration > 0:
            return self.duration
        return None


class PlaybackTracker:
    """Accumulate listening time and close a segment on pause, switch, repeat or stop."""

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
        the time that follows. Checkpoints do NOT move the playback position
        anchor, so the next real beefweb position update can still be compared
        against the last observed position.

        If a large sleep/freeze gap occurred since the last observation or
        checkpoint, skip crediting the gap and defer closing to the next
        ``handle`` or ``flush`` call.
        """
        segment = self._open
        if segment is None:
            return None
        mono_delta = max(0.0, monotonic - segment.last_monotonic)
        wall_delta = (now - segment.last_wall_time).total_seconds()
        if self._is_clock_gap(mono_delta, wall_delta):
            return None
        self._accumulate(monotonic)
        segment.last_monotonic = monotonic
        segment.last_wall_time = now
        estimated_pos = self._estimate_position(segment, monotonic)
        return OpenPlaySession(
            id=segment.id,
            metadata=segment.metadata,
            started_at=segment.started_at,
            start_position=segment.start_position,
            listened_seconds=max(0.0, segment.listened),
            last_position=estimated_pos,
            last_seen=now,
            seeked=segment.seeked,
            metadata_source=segment.metadata_source,
            metadata_mismatch=segment.metadata_mismatch,
            context=segment.context,
        )

    def handle(self, snapshot: PlaybackSnapshot) -> list[CompletedSegment]:
        completed: list[CompletedSegment] = []
        metadata = snapshot.metadata
        key = metadata.play_key if metadata is not None else None

        if self._open is not None:
            segment = self._open
            mono_delta = max(0.0, snapshot.monotonic - segment.last_monotonic)
            wall_delta = (snapshot.wall_time - segment.last_wall_time).total_seconds()
            anchor_elapsed = max(0.0, snapshot.monotonic - segment.anchor_monotonic)
            expected_pos = segment.anchor_position + anchor_elapsed
            same_track = key == segment.key
            is_repeat = same_track and self._is_repeat_wrap(
                segment, snapshot, mono_delta, expected_pos
            )

            if self._is_suspend_gap(
                segment,
                snapshot,
                same_track=same_track,
                is_repeat=is_repeat,
                mono_delta=mono_delta,
                wall_delta=wall_delta,
            ):
                # Do not credit unverified sleep/freeze time. Any legitimate pre-sleep
                # progress not already billed by checkpoints is bounded strictly by the
                # observed position delta since the last checkpointed estimate.
                already_billed = max(0.0, segment.last_monotonic - segment.anchor_monotonic)
                end_pos = self._estimate_position(segment, segment.last_monotonic)
                if same_track:
                    pos_gain = snapshot.position - segment.anchor_position
                    unbilled_gain = pos_gain - already_billed
                    if 0.0 < unbilled_gain <= _SUSPEND_POSITION_DRIFT_SECONDS:
                        segment.listened += unbilled_gain
                        end_pos = snapshot.position
                completed.append(self._close("suspend", end_position=end_pos))
            elif not same_track:
                self._accumulate(snapshot.monotonic)
                estimated_end = self._estimate_position(segment, snapshot.monotonic)
                reason = self._classify_track_change(segment, key, expected_pos, estimated_end)
                completed.append(self._close(reason, end_position=estimated_end))
            elif is_repeat:
                length = segment.effective_length
                assert length is not None
                remaining = max(0.0, length - segment.anchor_position)
                already_elapsed = max(0.0, segment.last_monotonic - segment.anchor_monotonic)
                credit = min(mono_delta, max(0.0, remaining - already_elapsed))
                if segment.last_state == "playing":
                    segment.listened += credit
                completed.append(self._close("repeat", end_position=length))
            else:
                self._accumulate(snapshot.monotonic)
                if (
                    snapshot.state == "playing"
                    and segment.last_state == "playing"
                    and anchor_elapsed > 0
                    and abs(snapshot.position - expected_pos) > _SEEK_TOLERANCE_SECONDS
                ):
                    segment.seeked = True

        if self._open is None:
            if key is not None and snapshot.state == "playing":
                assert metadata is not None
                self._open = self._start_segment(key, metadata, snapshot)
            return completed

        segment = self._open
        segment.last_monotonic = snapshot.monotonic
        segment.last_wall_time = snapshot.wall_time
        segment.anchor_position = snapshot.position
        segment.anchor_monotonic = snapshot.monotonic
        if snapshot.duration > 0:
            segment.duration = snapshot.duration
        if metadata is not None:
            segment.metadata = metadata
            segment.metadata_source = snapshot.metadata_source
            segment.metadata_mismatch = snapshot.metadata_mismatch
        segment.context = segment.context.merge(snapshot.context)

        if snapshot.state == "paused":
            completed.append(self._close("pause", end_position=snapshot.position))
        elif snapshot.state == "stopped":
            completed.append(self._close("stop", end_position=snapshot.position))
        else:
            segment.last_state = "playing"

        return completed

    def flush(self, reason: SegmentEndReason) -> list[CompletedSegment]:
        if self._open is None:
            return []
        segment = self._open
        now_mono = self._monotonic()
        now_wall = self._now()
        mono_delta = max(0.0, now_mono - segment.last_monotonic)
        wall_delta = (now_wall - segment.last_wall_time).total_seconds()
        if segment.last_state == "playing" and self._is_clock_gap(mono_delta, wall_delta):
            # Do not credit an unverified sleep/freeze gap on disconnect or shutdown.
            end_pos = self._estimate_position(segment, segment.last_monotonic)
            return [self._close("suspend", end_position=end_pos)]
        self._accumulate(now_mono)
        estimated_end = self._estimate_position(segment, now_mono)
        return [self._close(reason, end_position=estimated_end)]

    def _start_segment(
        self, key: TrackKey, metadata: TrackMetadata, snapshot: PlaybackSnapshot
    ) -> _OpenSegment:
        duration = metadata.length_seconds
        if (duration is None or duration <= 0) and snapshot.duration > 0:
            duration = snapshot.duration
        return _OpenSegment(
            id=uuid4().hex,
            key=key,
            metadata=metadata,
            started_at=snapshot.wall_time,
            start_position=snapshot.position,
            last_monotonic=snapshot.monotonic,
            last_wall_time=snapshot.wall_time,
            anchor_position=snapshot.position,
            anchor_monotonic=snapshot.monotonic,
            last_state="playing",
            duration=duration,
            seeked=snapshot.position > _START_SEEK_THRESHOLD_SECONDS,
            metadata_source=snapshot.metadata_source,
            metadata_mismatch=snapshot.metadata_mismatch,
            context=snapshot.context,
        )

    @staticmethod
    def _is_clock_gap(mono_delta: float, wall_delta: float) -> bool:
        """Whether elapsed time indicates OS sleep or process suspension."""
        return (wall_delta - mono_delta) > _SUSPEND_GAP_SECONDS or mono_delta > _SUSPEND_GAP_SECONDS

    def _is_suspend_gap(
        self,
        segment: _OpenSegment,
        snapshot: PlaybackSnapshot,
        *,
        same_track: bool,
        is_repeat: bool,
        mono_delta: float,
        wall_delta: float,
    ) -> bool:
        if segment.last_state != "playing":
            return False
        if (wall_delta - mono_delta) > _SUSPEND_GAP_SECONDS:
            return True
        if mono_delta > _SUSPEND_GAP_SECONDS:
            if not same_track:
                # Normal runs checkpoint every ~30s; a >5 min silent jump ending on
                # a different/stopped track cannot be safely credited.
                return True
            pos_gain = snapshot.position - segment.anchor_position
            if pos_gain < mono_delta - _SUSPEND_POSITION_DRIFT_SECONDS and not is_repeat:
                return True
        return False

    def _is_repeat_wrap(
        self,
        segment: _OpenSegment,
        snapshot: PlaybackSnapshot,
        mono_delta: float,
        expected_pos: float,
    ) -> bool:
        if snapshot.state != "playing" or segment.last_state != "playing":
            return False
        length = segment.effective_length
        if length is None or length <= _MIN_REPEAT_TRACK_SECONDS:
            return False
        if snapshot.position > _REPEAT_START_THRESHOLD_SECONDS:
            return False
        if expected_pos < length - _FINISH_TOLERANCE_SECONDS:
            return False
        min_heard = min(length * 0.5, _MIN_REPEAT_TRACK_SECONDS)
        return (segment.listened + mono_delta) >= min_heard

    def _classify_track_change(
        self,
        segment: _OpenSegment,
        next_key: TrackKey | None,
        expected_pos: float,
        estimated_end: float,
    ) -> SegmentEndReason:
        if next_key is None:
            return "stop"
        length = segment.effective_length
        if length is not None and length > 0:
            near_end = (
                expected_pos >= length - _FINISH_TOLERANCE_SECONDS
                or estimated_end >= length - _FINISH_TOLERANCE_SECONDS
            )
            meaningful_play = segment.listened >= min(length * 0.5, 5.0) or (
                segment.start_position > 0 and segment.listened > 0
            )
            if near_end and meaningful_play:
                return "finished"
        return "switch"

    def _estimate_position(self, segment: _OpenSegment, monotonic: float) -> float:
        if segment.last_state != "playing":
            return segment.anchor_position
        estimated = segment.anchor_position + max(0.0, monotonic - segment.anchor_monotonic)
        length = segment.effective_length
        if length is not None and length > 0:
            return min(length, estimated)
        return estimated

    def _accumulate(self, monotonic: float) -> None:
        segment = self._open
        if segment is not None and segment.last_state == "playing":
            segment.listened += max(0.0, monotonic - segment.last_monotonic)

    def _close(self, reason: SegmentEndReason, *, end_position: float) -> CompletedSegment:
        segment = self._open
        assert segment is not None
        self._open = None
        return CompletedSegment(
            metadata=segment.metadata,
            started_at=segment.started_at,
            listened_seconds=max(0.0, segment.listened),
            start_position=segment.start_position,
            end_position=end_position,
            end_reason=reason,
            session_id=segment.id,
            seeked=segment.seeked,
            metadata_source=segment.metadata_source,
            metadata_mismatch=segment.metadata_mismatch,
            context=segment.context,
        )
