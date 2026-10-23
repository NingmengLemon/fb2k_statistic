from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from fb2k_statistic.collector.tracker import PlaybackTracker
from fb2k_statistic.domain import PlaybackSnapshot, PlaybackState, TrackMetadata

BASE_TIME = datetime(2026, 1, 1, 12, 0, 0)


class Clock:
    def __init__(self) -> None:
        self.mono = 0.0
        self.wall = BASE_TIME

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.wall += timedelta(seconds=seconds)

    def snapshot(
        self,
        state: PlaybackState,
        metadata: TrackMetadata | None,
        position: float,
        *,
        source: str = "fb2k",
        mismatch: tuple[str, ...] = (),
    ) -> PlaybackSnapshot:
        return PlaybackSnapshot(
            state=state,
            metadata=metadata,
            position=position,
            duration=180.0,
            monotonic=self.mono,
            wall_time=self.wall,
            metadata_source=source,
            metadata_mismatch=mismatch,
        )


def meta(
    title: str = "Song",
    *,
    artists: tuple[str, ...] = ("A",),
    path: str | None = None,
) -> TrackMetadata:
    return TrackMetadata(title=title, artists=artists, path=path)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def tracker(clock: Clock) -> PlaybackTracker:
    return PlaybackTracker(monotonic_fn=lambda: clock.mono, now_fn=lambda: clock.wall)


def test_segment_closes_on_pause(tracker: PlaybackTracker, clock: Clock) -> None:
    assert tracker.handle(clock.snapshot("playing", meta(), 0)) == []

    clock.advance(3)
    tracker.handle(clock.snapshot("playing", meta(), 3))
    clock.advance(2)
    tracker.handle(clock.snapshot("playing", meta(), 5))
    clock.advance(1)
    segments = tracker.handle(clock.snapshot("paused", meta(), 6))

    assert len(segments) == 1
    segment = segments[0]
    assert segment.listened_seconds == pytest.approx(6.0)
    assert segment.start_position == 0
    assert segment.end_position == 6
    assert segment.end_reason == "pause"
    assert segment.started_at == BASE_TIME


def test_switch_uses_last_position_of_old_track(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    clock.advance(2)
    tracker.handle(clock.snapshot("playing", meta("A"), 2))
    clock.advance(2)
    segments = tracker.handle(clock.snapshot("playing", meta("B"), 0))

    assert len(segments) == 1
    assert segments[0].metadata.title == "A"
    assert segments[0].listened_seconds == pytest.approx(4.0)
    assert segments[0].end_position == 2
    assert segments[0].end_reason == "switch"
    assert tracker.has_open_segment


def test_stop_without_metadata_closes_segment(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta(), 0))
    clock.advance(2)
    segments = tracker.handle(clock.snapshot("stopped", None, 2))

    assert len(segments) == 1
    assert segments[0].end_reason == "stop"
    assert segments[0].listened_seconds == pytest.approx(2.0)
    assert not tracker.has_open_segment


def test_flush_closes_open_segment(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta(), 0))
    clock.advance(5)
    segments = tracker.flush("shutdown")

    assert len(segments) == 1
    assert segments[0].end_reason == "shutdown"
    assert segments[0].listened_seconds == pytest.approx(5.0)


def test_paused_start_does_not_open_segment(tracker: PlaybackTracker, clock: Clock) -> None:
    assert tracker.handle(clock.snapshot("paused", meta(), 10)) == []
    assert not tracker.has_open_segment


def test_resume_after_pause_starts_new_segment(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta(), 0))
    clock.advance(2)
    first = tracker.handle(clock.snapshot("paused", meta(), 2))
    assert len(first) == 1

    clock.advance(30)
    tracker.handle(clock.snapshot("playing", meta(), 2))
    clock.advance(3)
    second = tracker.flush("stop")

    assert len(second) == 1
    assert second[0].listened_seconds == pytest.approx(3.0)
    assert second[0].start_position == 2


def test_retag_on_same_path_keeps_segment_open(tracker: PlaybackTracker, clock: Clock) -> None:
    same = "D:/Music/song.flac"
    tracker.handle(clock.snapshot("playing", meta("Old title", path=same), 0))
    clock.advance(2)
    assert tracker.handle(clock.snapshot("playing", meta("New title", path=same), 2)) == []
    clock.advance(1)
    segments = tracker.handle(clock.snapshot("paused", meta("New title", path=same), 3))

    assert len(segments) == 1
    assert segments[0].metadata.title == "New title"
    assert segments[0].listened_seconds == pytest.approx(3.0)


def test_no_metadata_at_all_is_ignored(tracker: PlaybackTracker, clock: Clock) -> None:
    assert tracker.handle(clock.snapshot("playing", None, 0)) == []
    assert not tracker.has_open_segment


def test_checkpoint_reports_listened_time_once(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    session_id = tracker.open_session_id
    assert session_id is not None

    clock.advance(10)
    tracker.handle(clock.snapshot("playing", meta("A"), 10))
    first = tracker.checkpoint(clock.mono, clock.wall)
    assert first is not None
    assert first.id == session_id
    assert first.listened_seconds == pytest.approx(10.0)
    assert first.last_position == 10

    clock.advance(5)
    second = tracker.checkpoint(clock.mono, clock.wall)
    assert second is not None
    assert second.listened_seconds == pytest.approx(15.0)

    clock.advance(5)
    segments = tracker.flush("shutdown")
    assert segments[0].listened_seconds == pytest.approx(20.0)


def test_checkpoint_without_open_segment_returns_none(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    assert tracker.open_session_id is None
    assert tracker.checkpoint(clock.mono, clock.wall) is None


def test_completed_segment_keeps_session_id(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    session_id = tracker.open_session_id
    clock.advance(3)
    segments = tracker.handle(clock.snapshot("paused", meta("A"), 3))

    assert len(segments) == 1
    assert segments[0].session_id == session_id


def test_switch_starts_a_new_session(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    first = tracker.open_session_id
    clock.advance(2)
    tracker.handle(clock.snapshot("playing", meta("B"), 0))
    second = tracker.open_session_id

    assert first is not None
    assert second is not None
    assert first != second


def test_forward_seek_marks_the_segment(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    clock.advance(2)
    tracker.handle(clock.snapshot("playing", meta("A"), 2))
    clock.advance(2)
    tracker.handle(clock.snapshot("playing", meta("A"), 120))
    clock.advance(2)
    segments = tracker.handle(clock.snapshot("paused", meta("A"), 122))

    assert len(segments) == 1
    assert segments[0].seeked is True


def test_normal_progress_is_not_a_seek(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    for _ in range(3):
        clock.advance(5)
        tracker.handle(clock.snapshot("playing", meta("A"), clock.mono))
    clock.advance(1)
    segments = tracker.handle(clock.snapshot("paused", meta("A"), clock.mono))

    assert len(segments) == 1
    assert segments[0].seeked is False


def test_starting_mid_track_marks_the_segment(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 90))
    clock.advance(2)
    segments = tracker.handle(clock.snapshot("paused", meta("A"), 92))

    assert len(segments) == 1
    assert segments[0].seeked is True


def test_pause_after_a_long_gap_is_not_a_seek(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    clock.advance(60)
    segments = tracker.handle(clock.snapshot("paused", meta("A"), 0))

    assert len(segments) == 1
    assert segments[0].seeked is False


def test_checkpoint_carries_the_seek_flag(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 50))

    checkpoint = tracker.checkpoint(clock.mono, clock.wall)

    assert checkpoint is not None
    assert checkpoint.seeked is True


def test_segment_carries_the_metadata_trace(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0, source="file", mismatch=("title",)))
    checkpoint = tracker.checkpoint(clock.mono, clock.wall)
    assert checkpoint is not None
    assert checkpoint.metadata_source == "file"
    assert checkpoint.metadata_mismatch == ("title",)

    clock.advance(2)
    segments = tracker.handle(
        clock.snapshot("paused", meta("A"), 2, source="file", mismatch=("title",))
    )

    assert len(segments) == 1
    assert segments[0].metadata_source == "file"
    assert segments[0].metadata_mismatch == ("title",)
