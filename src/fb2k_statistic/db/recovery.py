"""Recover segments that a crash left in the session journal.

The collector owns the database exclusively, so any row in ``play_sessions``
when a new collector starts belongs to a process that did not shut down. Its
last checkpoint becomes a finished segment with ``end_reason="recovered"``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.db.models import PlaySession, Track
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.domain import PlaybackContext, TrackMetadata

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """What :func:`recover_open_sessions` did."""

    recovered: int = 0
    skipped: int = 0
    listened_seconds: float = 0.0

    @property
    def total(self) -> int:
        return self.recovered + self.skipped


def recover_open_sessions(
    session_factory: sessionmaker[Session], *, record_threshold: float = 0.0
) -> RecoveryReport:
    """Turn every journal row into a finished segment.

    Recovery is idempotent: the journal row is deleted in the same transaction
    that creates the segment, so running it again finds nothing.
    """
    recovered = 0
    skipped = 0
    seconds = 0.0

    with session_factory() as session:
        repository = TrackRepository(session)
        rows = session.scalars(select(PlaySession)).all()
        for row in rows:
            track = session.get(Track, row.track_id)
            listened = max(0.0, row.listened_seconds)
            if track is None or listened < record_threshold:
                repository.close_session(row.id)
                skipped += 1
                continue
            metadata = TrackMetadata(
                title=row.title_at_play or track.title,
                artists=tuple(row.artists_at_play or ()),
                album=row.album_at_play if row.album_at_play is not None else track.album,
                length_seconds=(
                    row.length_at_play if row.length_at_play is not None else track.length_seconds
                ),
                path=row.path_at_play,
            )
            segment = repository.add_finished_segment(
                track,
                metadata=metadata,
                seeked=row.seeked,
                metadata_source=row.metadata_source or "fb2k",
                metadata_mismatch=tuple(row.metadata_mismatch or ()),
                context=PlaybackContext(
                    playlist_id=row.playlist_id,
                    playlist_index=row.playlist_index,
                    playlist_item_index=row.playlist_item_index,
                    playback_mode=row.playback_mode,
                ),
                session_id=row.id,
                started_at=row.started_at,
                listened_seconds=listened,
                start_position=row.start_position,
                end_position=row.last_position,
                end_reason="recovered",
            )
            if segment is None:
                # The race fix in add_finished_segment stored it already.
                skipped += 1
                continue
            recovered += 1
            seconds += listened
            logger.warning(
                "recovered interrupted segment: %s / %s, %.1f seconds",
                track.artists,
                track.title,
                listened,
            )
        session.commit()

    return RecoveryReport(recovered=recovered, skipped=skipped, listened_seconds=seconds)
