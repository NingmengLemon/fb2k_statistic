"""Persistence helpers for tracks and listening segments."""

from __future__ import annotations

import logging
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from fb2k_statistic.db.models import PlaySegment, PlaySession, Track, TrackIdentity, utcnow
from fb2k_statistic.domain import (
    CompletedSegment,
    OpenPlaySession,
    PlaybackContext,
    SegmentEndReason,
    TrackKey,
    TrackMetadata,
)
from fb2k_statistic.utils.playback import completion_ratio

logger = logging.getLogger(__name__)


class TrackRepository:
    """Resolve or create tracks, then append listening segments."""

    def __init__(self, session: Session, *, artist_join: str = "|") -> None:
        self._session = session
        self._artist_join = artist_join

    def find_by_identity(self, key: TrackKey) -> Track | None:
        identity = self._session.scalar(
            select(TrackIdentity).where(
                TrackIdentity.kind == key.kind,
                TrackIdentity.value == key.value,
            )
        )
        return identity.track if identity is not None else None

    def get_or_create(self, metadata: TrackMetadata) -> Track:
        """Resolve a track by path first, then by metadata.

        A path that is already known always wins. If the path is unknown, a
        matching metadata key is accepted as a fallback: this consolidates
        copies of the same track while never moving a known file to another
        track because its tags collided.
        """
        keys = metadata.identity_keys()
        path_key = metadata.path_key
        track = self.find_by_identity(path_key) if path_key is not None else None
        if track is None:
            track = self.find_by_identity(metadata.metadata_key)

        if track is None:
            track = Track(
                id=uuid4().hex,
                title=metadata.title,
                artists=self._artist_join.join(metadata.artists),
                album=metadata.album,
                length_seconds=metadata.length_seconds,
            )
            self._session.add(track)
            self._session.flush()
            logger.info("new track: %s / %s", track.artists, track.title)
        else:
            self._update_metadata(track, metadata)

        self._link_identities(track, keys)
        return track

    def save_session(self, session: OpenPlaySession) -> PlaySession:
        """Insert or refresh the journal row of an open play session.

        The track is resolved here rather than only when the segment ends, so
        the journal row already points at a valid track when recovery runs.
        A track can therefore exist for a segment that ``record_threshold``
        later drops; storing metadata in the journal would avoid that, at the
        cost of a schema change.
        """
        track = self.get_or_create(session.metadata)
        row = self._session.get(PlaySession, session.id)
        if row is None:
            row = PlaySession(id=session.id, track_id=track.id, started_at=session.started_at)
            self._session.add(row)
        row.track_id = track.id
        row.start_position = session.start_position
        row.listened_seconds = max(0.0, session.listened_seconds)
        row.last_position = session.last_position
        row.last_seen = session.last_seen
        _apply_snapshot(row, session.metadata, session.seeked)
        row.metadata_source = session.metadata_source
        row.metadata_mismatch = list(session.metadata_mismatch) or None
        _apply_context(row, session.context)
        return row

    def refresh_session(self, session: OpenPlaySession) -> bool:
        """Update an existing journal row without ever recreating it.

        Periodic checkpoints take this path. A missing row means the segment is
        already stored, so the checkpoint must not resurrect it.
        """
        row = self._session.get(PlaySession, session.id)
        if row is None:
            return False
        row.listened_seconds = max(0.0, session.listened_seconds)
        row.last_position = session.last_position
        row.last_seen = session.last_seen
        _apply_snapshot(row, session.metadata, session.seeked)
        row.metadata_source = session.metadata_source
        row.metadata_mismatch = list(session.metadata_mismatch) or None
        _apply_context(row, session.context)
        return True

    def close_session(self, session_id: str | None) -> None:
        """Drop the journal row once its segment has been handled."""
        if session_id is None:
            return
        row = self._session.get(PlaySession, session_id)
        if row is not None:
            self._session.delete(row)

    def add_segment(
        self, track: Track, segment: CompletedSegment, *, source: str = "collector"
    ) -> PlaySegment | None:
        """Append a finished segment and drop its journal row in one transaction."""
        return self.add_finished_segment(
            track,
            metadata=segment.metadata,
            seeked=segment.seeked,
            metadata_source=segment.metadata_source,
            metadata_mismatch=segment.metadata_mismatch,
            context=segment.context,
            session_id=segment.session_id,
            started_at=segment.started_at,
            listened_seconds=segment.listened_seconds,
            start_position=segment.start_position,
            end_position=segment.end_position,
            end_reason=segment.end_reason,
            source=source,
        )

    def add_finished_segment(
        self,
        track: Track,
        *,
        metadata: TrackMetadata,
        session_id: str | None,
        started_at: datetime,
        listened_seconds: float,
        start_position: float | None,
        end_position: float | None,
        end_reason: SegmentEndReason,
        seeked: bool = False,
        metadata_source: str = "fb2k",
        metadata_mismatch: tuple[str, ...] = (),
        context: PlaybackContext | None = None,
        source: str = "collector",
    ) -> PlaySegment | None:
        """Store a segment once and close its journal row.

        The session id doubles as the segment id, so a retried persist after a
        cancellation, or recovering the same session twice, cannot duplicate a
        segment. Returns ``None`` when the id was already stored.
        """
        segment_id = session_id or uuid4().hex
        existing = self._session.get(PlaySegment, segment_id)
        self.close_session(session_id)
        if existing is not None:
            return None
        row = PlaySegment(
            id=segment_id,
            track_id=track.id,
            started_at=started_at,
            listened_seconds=listened_seconds,
            start_position=start_position,
            end_position=end_position,
            end_reason=end_reason,
            source=source,
        )
        _apply_snapshot(row, metadata, seeked)
        row.completion = completion_ratio(listened_seconds, metadata.length_seconds)
        row.metadata_source = metadata_source
        row.metadata_mismatch = list(metadata_mismatch) or None
        _apply_context(row, context or PlaybackContext())
        self._session.add(row)
        return row

    def _update_metadata(self, track: Track, metadata: TrackMetadata) -> None:
        changed = False
        if metadata.title and track.title != metadata.title:
            track.title = metadata.title
            changed = True

        artists = self._artist_join.join(metadata.artists)
        if artists and track.artists != artists:
            track.artists = artists
            changed = True

        if metadata.album is not None and track.album != metadata.album:
            track.album = metadata.album
            changed = True

        if metadata.length_seconds is not None and (
            track.length_seconds is None
            or abs(track.length_seconds - metadata.length_seconds) > 0.01
        ):
            track.length_seconds = metadata.length_seconds
            changed = True

        if changed:
            track.updated_at = utcnow()

    def _link_identities(self, track: Track, keys: tuple[TrackKey, ...]) -> None:
        for key in keys:
            identity = self._session.scalar(
                select(TrackIdentity).where(
                    TrackIdentity.kind == key.kind,
                    TrackIdentity.value == key.value,
                )
            )
            if identity is None:
                self._session.add(TrackIdentity(track_id=track.id, kind=key.kind, value=key.value))
            elif identity.track_id != track.id:
                logger.warning(
                    "identity %s=%r already points to track %s, keeping it",
                    key.kind,
                    key.value,
                    identity.track_id,
                )


def _apply_snapshot(row: PlaySegment | PlaySession, metadata: TrackMetadata, seeked: bool) -> None:
    """Copy the playback-time metadata onto a segment or journal row."""
    row.title_at_play = metadata.title
    row.artists_at_play = list(metadata.artists) or None
    row.album_at_play = metadata.album
    row.length_at_play = metadata.length_seconds
    row.path_at_play = metadata.path
    row.seeked = seeked


def _apply_context(row: PlaySegment | PlaySession, context: PlaybackContext) -> None:
    """Copy playlist and playback-order context onto a segment or journal row."""
    row.playlist_id = context.playlist_id
    row.playlist_index = context.playlist_index
    row.playlist_item_index = context.playlist_item_index
    row.playback_mode = context.playback_mode
