"""Collector loop: consume beefweb updates and persist listening segments."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic import __version__
from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.tracker import PlaybackTracker
from fb2k_statistic.config import Settings
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.domain import (
    CompletedSegment,
    OpenPlaySession,
    PlaybackContext,
    PlaybackSnapshot,
    TrackKey,
    TrackMetadata,
)
from fb2k_statistic.heartbeat import RUNNING, STOPPED, write_heartbeat
from fb2k_statistic.library import TagReader, merge_library_metadata
from fb2k_statistic.models import PlayerState
from fb2k_statistic.utils.artists import split_artists
from fb2k_statistic.utils.time import utcnow

COLUMNS = ("%path%", "%title%", "%artist%", "%album%", "%length_seconds_fp%")
_MISSING_FIELD = "?"
_MAX_PENDING = 1000
_PERSIST_ATTEMPTS = 3
_CHECKPOINT_RETRY_SECONDS = 5.0

logger = logging.getLogger(__name__)


def _initial_backoff(retry_interval: float) -> float:
    return max(retry_interval, 0.1)


def _next_backoff(backoff: float, max_retry_interval: float) -> float:
    return min(backoff * 2, max_retry_interval)


def snapshot_from_player(
    player: PlayerState,
    settings: Settings,
    *,
    monotonic_fn: Callable[[], float] = time.monotonic,
    now_fn: Callable[[], datetime] = utcnow,
) -> PlaybackSnapshot:
    """Convert a beefweb player state into the tracker's snapshot type."""
    active = player.active_item
    metadata: TrackMetadata | None = None

    if len(active.columns) == len(COLUMNS):
        fields = dict(zip(COLUMNS, active.columns, strict=True))
        title = _clean(fields["%title%"])
        if title:
            length = _as_float(fields["%length_seconds_fp%"])
            if length is None and active.duration > 0:
                length = active.duration
            metadata = TrackMetadata(
                title=title,
                artists=tuple(
                    split_artists(
                        _clean(fields["%artist%"]) or "",
                        settings.artist_delimiters,
                        settings.preserved_artists,
                    )
                ),
                album=_clean(fields["%album%"]),
                length_seconds=length,
                path=_clean(fields["%path%"]),
            )

    playlist_id = active.playlist_id.strip() if active.playlist_id else None
    playlist_index = (
        active.playlist_index
        if active.playlist_index is not None and active.playlist_index >= 0
        else None
    )
    playlist_item_index = active.index if active.index is not None and active.index >= 0 else None

    return PlaybackSnapshot(
        state=player.playback_state,
        metadata=metadata,
        position=active.position,
        duration=active.duration,
        monotonic=monotonic_fn(),
        wall_time=now_fn(),
        context=PlaybackContext(
            playlist_id=playlist_id or None,
            playlist_index=playlist_index,
            playlist_item_index=playlist_item_index,
            playback_mode=player.resolved_playback_mode,
        ),
    )


class CollectorService:
    """Long-running service that records one row per listening segment."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        client: BeefwebClient,
        *,
        tracker: PlaybackTracker | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] = utcnow,
        stop_file: Path | None = None,
        stop_poll_interval: float = 2.0,
        heartbeat_path: Path | None = None,
        install_signal_handlers: bool = True,
        library_reader: TagReader | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._client = client
        self._tracker = tracker or PlaybackTracker(monotonic_fn=monotonic_fn, now_fn=now_fn)
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._now = now_fn
        self._stop_file = stop_file
        self._stop_poll_interval = stop_poll_interval
        self._heartbeat_path = heartbeat_path
        self._install_signal_handlers = install_signal_handlers
        self._library_reader = library_reader
        self._enriched_key: TrackKey | None = None
        self._enriched_metadata: TrackMetadata | None = None
        self._enriched_source = "fb2k"
        self._enriched_mismatch: tuple[str, ...] = ()
        self._started_at = datetime.now(UTC)
        self._pending: list[CompletedSegment] = []
        self._journaled_session_id: str | None = None
        self._next_checkpoint_at = 0.0
        self._checkpoint_in_flight = False

    async def run(self) -> None:
        stop = asyncio.Event()
        if self._install_signal_handlers:
            _install_stop_handlers(stop)
        self._remove_stale_stop_file()

        stream = asyncio.create_task(self._stream_forever(), name="beefweb-stream")
        waiter = asyncio.create_task(stop.wait(), name="stop-waiter")
        heartbeat = asyncio.create_task(self._heartbeat_forever(), name="heartbeat")
        checkpointer = asyncio.create_task(self._checkpoint_forever(), name="checkpoint")
        watcher = (
            asyncio.create_task(self._watch_stop_file(stop), name="stop-file-watcher")
            if self._stop_file is not None
            else None
        )
        try:
            done, _ = await asyncio.wait({stream, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if stream in done:
                error = stream.exception()
                if error is not None:
                    raise error
            logger.info("stopping collector")
        finally:
            for task in (stream, waiter, heartbeat, checkpointer, watcher):
                if task is None:
                    continue
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await self._shutdown()

    async def _stream_forever(self) -> None:
        backoff = _initial_backoff(self._settings.retry_interval)
        while True:
            try:
                async for response in self._client.query_updates(COLUMNS):
                    player = response.player
                    if player is None:
                        continue
                    snapshot = snapshot_from_player(
                        player,
                        self._settings,
                        monotonic_fn=self._monotonic,
                        now_fn=self._now,
                    )
                    snapshot = await self._enrich(snapshot)
                    await self._persist(self._tracker.handle(snapshot))
                    await self._sync_session()
                    backoff = _initial_backoff(self._settings.retry_interval)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("beefweb stream failed: %s", exc)
            else:
                logger.info("beefweb stream closed")

            await self._persist(self._tracker.flush("disconnect"))
            logger.info("reconnecting in %.1f seconds", backoff)
            await self._sleep(backoff)
            backoff = _next_backoff(backoff, self._settings.max_retry_interval)

    async def _persist(self, segments: list[CompletedSegment]) -> None:
        if segments:
            self._pending.extend(segments)
        if not self._pending:
            return

        delay = 0.5
        for attempt in range(1, _PERSIST_ATTEMPTS + 1):
            try:
                saved = await asyncio.to_thread(self._persist_sync, list(self._pending))
            except Exception as exc:
                logger.warning(
                    "persist attempt %d/%d failed: %s",
                    attempt,
                    _PERSIST_ATTEMPTS,
                    exc,
                )
                if attempt == _PERSIST_ATTEMPTS:
                    self._handle_persist_failure()
                    return
                await self._sleep(delay)
                delay *= 2
            else:
                self._pending.clear()
                logger.info("saved %d segment(s)", saved)
                return

    async def _sync_session(self, *, force: bool = False) -> None:
        """Mirror the open segment into the journal.

        A new session is inserted as soon as it opens; later writes are
        update-only and throttled to ``checkpoint_interval``. ``force`` lets the
        periodic task bypass the throttle so a silent stream cannot widen the
        recovery window. A vanished row means the segment finished, so a
        refresh never recreates it.
        """
        session_id = self._tracker.open_session_id
        if session_id is None:
            self._journaled_session_id = None
            self._next_checkpoint_at = 0.0
            return
        if self._checkpoint_in_flight:
            return

        now = self._monotonic()
        create = session_id != self._journaled_session_id
        if not create and not force and now < self._next_checkpoint_at:
            return
        checkpoint = self._tracker.checkpoint(now, self._now())
        if checkpoint is None:
            return

        self._checkpoint_in_flight = True
        try:
            await asyncio.to_thread(self._save_session_sync, checkpoint, create)
        except Exception as exc:
            logger.warning("could not checkpoint the open segment: %s", exc)
            retry = min(_CHECKPOINT_RETRY_SECONDS, self._settings.checkpoint_interval)
            self._next_checkpoint_at = now + retry
        else:
            self._journaled_session_id = session_id
            self._next_checkpoint_at = now + self._settings.checkpoint_interval
        finally:
            self._checkpoint_in_flight = False

    def _save_session_sync(self, checkpoint: OpenPlaySession, create: bool) -> None:
        with self._session_factory() as session:
            repository = TrackRepository(session, artist_join=self._settings.artist_join)
            if create:
                repository.save_session(checkpoint)
            elif not repository.refresh_session(checkpoint):
                logger.debug(
                    "journal row for %s is gone; the segment is already stored", checkpoint.id
                )
                return
            session.commit()

    async def _checkpoint_forever(self) -> None:
        """Refresh the journal even when the stream sends no snapshots."""
        interval = max(1.0, self._settings.checkpoint_interval)
        while True:
            await self._sleep(interval)
            try:
                await self._sync_session(force=True)
            except Exception as exc:
                logger.warning("checkpoint task failed: %s", exc)

    async def _enrich(self, snapshot: PlaybackSnapshot) -> PlaybackSnapshot:
        """Replace player metadata with file tags for the current play.

        The first observation of a play may wait for a disk read; later
        observations reuse the result so a slow or missing file cannot delay
        every update. A failed read keeps the beefweb values for the whole
        play instead of retrying on each snapshot.
        """
        metadata = snapshot.metadata
        if self._library_reader is None or metadata is None:
            return snapshot

        key = metadata.play_key
        if key == self._enriched_key and self._enriched_metadata is not None:
            return replace(
                snapshot,
                metadata=self._enriched_metadata,
                metadata_source=self._enriched_source,
                metadata_mismatch=self._enriched_mismatch,
            )

        self._enriched_key = key
        self._enriched_metadata = metadata
        self._enriched_source = snapshot.metadata_source
        self._enriched_mismatch = snapshot.metadata_mismatch

        tags = await self._library_reader.read_async(metadata.path)
        if tags is None:
            return snapshot
        merged = merge_library_metadata(
            metadata,
            tags,
            delimiters=self._settings.artist_delimiters,
            preserved=self._settings.preserved_artists,
        )
        self._enriched_metadata = merged.metadata
        self._enriched_source = merged.source
        self._enriched_mismatch = merged.mismatch
        return replace(
            snapshot,
            metadata=merged.metadata,
            metadata_source=merged.source,
            metadata_mismatch=merged.mismatch,
        )

    async def _heartbeat_forever(self) -> None:
        while True:
            await self._write_heartbeat(RUNNING)
            await self._sleep(self._settings.heartbeat_interval)

    async def _write_heartbeat(self, state: str) -> None:
        if self._heartbeat_path is None:
            return
        try:
            await asyncio.to_thread(
                write_heartbeat,
                self._heartbeat_path,
                state=state,
                started_at=self._started_at,
                version=__version__,
            )
        except Exception as exc:
            logger.warning("could not write heartbeat %s: %s", self._heartbeat_path, exc)

    def _handle_persist_failure(self) -> None:
        if len(self._pending) > _MAX_PENDING:
            dropped = len(self._pending) - _MAX_PENDING
            self._pending = self._pending[-_MAX_PENDING:]
            logger.critical(
                "persist failed, dropped %d oldest segment(s), %d still pending",
                dropped,
                len(self._pending),
            )
        else:
            logger.critical(
                "persist failed, keeping %d segment(s) in memory for the next attempt",
                len(self._pending),
            )

    def _persist_sync(self, segments: list[CompletedSegment]) -> int:
        threshold = self._settings.record_threshold
        saved = 0
        with self._session_factory() as session:
            repository = TrackRepository(session, artist_join=self._settings.artist_join)
            for segment in segments:
                if segment.listened_seconds < threshold:
                    logger.debug(
                        "skipping segment shorter than threshold: %.2fs",
                        segment.listened_seconds,
                    )
                    repository.close_session(segment.session_id)
                    continue
                track = repository.get_or_create(segment.metadata)
                if repository.add_segment(track, segment) is not None:
                    saved += 1
            session.commit()
        return saved

    async def _shutdown(self) -> None:
        try:
            if self._tracker.has_open_segment:
                await self._refresh_before_flush()
            await self._persist(self._tracker.flush("shutdown"))
            if self._pending:
                logger.critical(
                    "exiting with %d unsaved segment(s); they are lost",
                    len(self._pending),
                )
        finally:
            with contextlib.suppress(Exception):
                await self._client.close()
            await self._write_heartbeat(STOPPED)

    async def _refresh_before_flush(self) -> None:
        """Fetch the player once more so the final position is not stale.

        beefweb only pushes updates on state changes and occasional position
        reports, so the last streamed position can be minutes old.
        """
        try:
            player = await self._client.get_player(COLUMNS)
        except Exception:
            logger.debug("could not refresh player state before shutdown", exc_info=True)
            return
        snapshot = snapshot_from_player(
            player,
            self._settings,
            monotonic_fn=self._monotonic,
            now_fn=self._now,
        )
        await self._persist(self._tracker.handle(await self._enrich(snapshot)))

    def _remove_stale_stop_file(self) -> None:
        if self._stop_file is None or not self._stop_file.exists():
            return
        logger.warning("removing stale stop file %s", self._stop_file)
        with contextlib.suppress(OSError):
            self._stop_file.unlink()

    async def _watch_stop_file(self, stop: asyncio.Event) -> None:
        assert self._stop_file is not None
        while not stop.is_set():
            if self._stop_file.exists():
                logger.info("stop file detected: %s", self._stop_file)
                with contextlib.suppress(OSError):
                    self._stop_file.unlink()
                stop.set()
                return
            await asyncio.sleep(self._stop_poll_interval)


def _install_stop_handlers(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()

    def _handler(signum: int, _frame: object) -> None:
        logger.info("received signal %s, stopping", signum)
        loop.call_soon_threadsafe(stop.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            logger.debug("cannot install handler for signal %s", sig)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value or value == _MISSING_FIELD:
        return None
    return value


def _as_float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None
