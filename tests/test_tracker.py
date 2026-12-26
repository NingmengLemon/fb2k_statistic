from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from fb2k_statistic.collector.tracker import PlaybackTracker
from fb2k_statistic.domain import PlaybackContext, PlaybackSnapshot, PlaybackState, TrackMetadata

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
        duration: float = 180.0,
        source: str = "fb2k",
        mismatch: tuple[str, ...] = (),
        playlist_id: str | None = None,
        playlist_index: int | None = None,
        playlist_item_index: int | None = None,
        playback_mode: str | None = None,
    ) -> PlaybackSnapshot:
        return PlaybackSnapshot(
            state=state,
            metadata=metadata,
            position=position,
            duration=duration,
            monotonic=self.mono,
            wall_time=self.wall,
            metadata_source=source,
            metadata_mismatch=mismatch,
            context=PlaybackContext(
                playlist_id=playlist_id,
                playlist_index=playlist_index,
                playlist_item_index=playlist_item_index,
                playback_mode=playback_mode,
            ),
        )


def meta(
    title: str = "Song",
    *,
    artists: tuple[str, ...] = ("A",),
    path: str | None = None,
    length_seconds: float | None = None,
) -> TrackMetadata:
    return TrackMetadata(title=title, artists=artists, path=path, length_seconds=length_seconds)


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


def test_switch_estimates_end_position_of_old_track(tracker: PlaybackTracker, clock: Clock) -> None:
    tracker.handle(clock.snapshot("playing", meta("A"), 0))
    clock.advance(2)
    tracker.handle(clock.snapshot("playing", meta("A"), 2))
    clock.advance(2)
    segments = tracker.handle(clock.snapshot("playing", meta("B"), 0))

    assert len(segments) == 1
    assert segments[0].metadata.title == "A"
    assert segments[0].listened_seconds == pytest.approx(4.0)
    assert segments[0].end_position == pytest.approx(4.0)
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


def test_checkpoint_does_not_cause_false_seek_or_stale_end_position(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    """Reproduces the 61s beefweb update after 30s checkpoints."""
    track_a = meta("Long Song", length_seconds=236.0)
    tracker.handle(clock.snapshot("playing", track_a, 0.1, duration=236.0))

    clock.advance(30)
    cp1 = tracker.checkpoint(clock.mono, clock.wall)
    assert cp1 is not None
    assert cp1.last_position == pytest.approx(30.1)
    assert cp1.seeked is False

    clock.advance(30)
    cp2 = tracker.checkpoint(clock.mono, clock.wall)
    assert cp2 is not None
    assert cp2.last_position == pytest.approx(60.1)
    assert cp2.seeked is False

    # beefweb pushes a metadata/playcount update at 61s
    clock.advance(1)
    assert tracker.handle(clock.snapshot("playing", track_a, 61.1, duration=236.0)) == []

    # Silent until track ends naturally at 236s and switches to track B
    clock.advance(175)
    segments = tracker.handle(clock.snapshot("playing", meta("Next Song"), 0.2))

    assert len(segments) == 1
    seg = segments[0]
    assert seg.seeked is False
    assert seg.end_reason == "finished"
    assert seg.end_position == pytest.approx(236.0)
    assert seg.listened_seconds == pytest.approx(236.0)


def test_repeat_one_splits_each_loop_into_its_own_segment(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    loop_track = meta("Dreamland", length_seconds=128.0)
    tracker.handle(clock.snapshot("playing", loop_track, 0.0, duration=128.0))
    first_id = tracker.open_session_id

    clock.advance(30)
    tracker.checkpoint(clock.mono, clock.wall)
    clock.advance(98)
    first_done = tracker.handle(clock.snapshot("playing", loop_track, 0.2, duration=128.0))

    assert len(first_done) == 1
    assert first_done[0].end_reason == "repeat"
    assert first_done[0].seeked is False
    assert first_done[0].end_position == pytest.approx(128.0)
    assert first_done[0].listened_seconds == pytest.approx(128.0)
    assert first_done[0].session_id == first_id
    assert tracker.open_session_id != first_id

    clock.advance(128)
    second_done = tracker.handle(clock.snapshot("playing", loop_track, 0.1, duration=128.0))
    assert len(second_done) == 1
    assert second_done[0].end_reason == "repeat"
    assert second_done[0].seeked is False
    assert second_done[0].listened_seconds == pytest.approx(127.8)


def test_suspend_gap_on_wall_clock_jump_closes_old_segment(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    tracker.handle(clock.snapshot("playing", meta("A", length_seconds=200.0), 10.0, duration=200.0))
    clock.advance(20)
    # Simulate OS hibernate: wall clock leaps 3 hours while monotonic stays put.
    clock.wall += timedelta(hours=3)
    segments = tracker.handle(
        clock.snapshot("playing", meta("A", length_seconds=200.0), 30.0, duration=200.0)
    )

    assert len(segments) == 1
    assert segments[0].end_reason == "suspend"
    assert segments[0].listened_seconds == pytest.approx(20.0)
    assert tracker.has_open_segment


def test_suspend_gap_on_monotonic_jump_without_progress_does_not_overcredit(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    tracker.handle(clock.snapshot("playing", meta("A", length_seconds=200.0), 50.0, duration=200.0))
    # Simulate 2-hour freeze where playback position only moved 2 seconds.
    clock.advance(7200)
    segments = tracker.handle(
        clock.snapshot("playing", meta("A", length_seconds=200.0), 52.0, duration=200.0)
    )

    assert len(segments) == 1
    assert segments[0].end_reason == "suspend"
    assert segments[0].listened_seconds == pytest.approx(2.0)
    assert segments[0].end_position == pytest.approx(52.0)


def test_playlist_context_and_playback_mode_are_recorded(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    tracker.handle(
        clock.snapshot(
            "playing",
            meta("A", length_seconds=200.0),
            0.0,
            duration=200.0,
            playlist_id="p3",
            playlist_index=2,
            playlist_item_index=41,
            playback_mode="Repeat (track)",
        )
    )
    clock.advance(10)
    cp = tracker.checkpoint(clock.mono, clock.wall)
    assert cp is not None
    assert cp.context.playlist_id == "p3"
    assert cp.context.playlist_index == 2
    assert cp.context.playlist_item_index == 41
    assert cp.context.playback_mode == "Repeat (track)"

    clock.advance(5)
    segments = tracker.handle(
        clock.snapshot(
            "paused",
            meta("A", length_seconds=200.0),
            15.0,
            duration=200.0,
            playlist_id="p3",
            playlist_index=2,
            playlist_item_index=41,
            playback_mode="Repeat (track)",
        )
    )
    assert len(segments) == 1
    assert segments[0].context.playlist_id == "p3"
    assert segments[0].context.playlist_index == 2
    assert segments[0].context.playlist_item_index == 41
    assert segments[0].context.playback_mode == "Repeat (track)"


def test_checkpoint_and_flush_do_not_overcredit_os_sleep(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    tracker.handle(clock.snapshot("playing", meta("A", length_seconds=200.0), 10.0, duration=200.0))
    clock.advance(30)
    cp1 = tracker.checkpoint(clock.mono, clock.wall)
    assert cp1 is not None
    assert cp1.listened_seconds == pytest.approx(30.0)

    # Simulate 2-hour Windows sleep (monotonic and wall both advance 7200s).
    clock.advance(7200)
    # Periodic checkpoint must refuse to credit the 2-hour sleep gap.
    assert tracker.checkpoint(clock.mono, clock.wall) is None

    # A disconnect flush after wake must close as suspend with only pre-sleep time.
    flushed = tracker.flush("disconnect")
    assert len(flushed) == 1
    assert flushed[0].end_reason == "suspend"
    assert flushed[0].listened_seconds == pytest.approx(30.0)
    assert flushed[0].end_position == pytest.approx(40.0)


def test_suspend_after_checkpoint_does_not_double_count_pre_sleep_time(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    tracker.handle(clock.snapshot("playing", meta("A", length_seconds=200.0), 10.0, duration=200.0))
    clock.advance(30)
    assert tracker.checkpoint(clock.mono, clock.wall) is not None

    # Machine sleeps 1 hour; only 2 extra seconds played before freeze (pos 10 -> 42).
    clock.advance(3600)
    segments = tracker.handle(
        clock.snapshot("playing", meta("A", length_seconds=200.0), 42.0, duration=200.0)
    )
    assert len(segments) == 1
    assert segments[0].end_reason == "suspend"
    assert segments[0].listened_seconds == pytest.approx(32.0)
    assert segments[0].end_position == pytest.approx(42.0)


def test_suspend_waking_to_stopped_or_different_track_does_not_overcredit(
    tracker: PlaybackTracker, clock: Clock
) -> None:
    tracker.handle(clock.snapshot("playing", meta("A", length_seconds=200.0), 0.0, duration=200.0))
    clock.advance(25)
    assert tracker.checkpoint(clock.mono, clock.wall) is not None

    clock.advance(3600)
    segments = tracker.handle(clock.snapshot("stopped", None, 0.0))
    assert len(segments) == 1
    assert segments[0].end_reason == "suspend"
    assert segments[0].listened_seconds == pytest.approx(25.0)
