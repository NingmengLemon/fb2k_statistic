"""Persistence helpers for tracks and listening segments."""

from __future__ import annotations

import logging
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from fb2k_statistic.db.models import PlaySegment, Track, TrackIdentity, utcnow
from fb2k_statistic.domain import CompletedSegment, TrackKey, TrackMetadata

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

    def add_segment(
        self, track: Track, segment: CompletedSegment, *, source: str = "collector"
    ) -> PlaySegment:
        row = PlaySegment(
            id=uuid4().hex,
            track_id=track.id,
            started_at=segment.started_at,
            listened_seconds=segment.listened_seconds,
            start_position=segment.start_position,
            end_position=segment.end_position,
            end_reason=segment.end_reason,
            source=source,
        )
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
