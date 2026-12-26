"""SQLAlchemy models for playback history."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from fb2k_statistic.utils.time import utcnow


class Base(DeclarativeBase):
    pass


class Track(Base):
    __tablename__ = "tracks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    artists: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    album: Mapped[str | None] = mapped_column(String(512), nullable=True)
    length_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    identities: Mapped[list[TrackIdentity]] = relationship(
        back_populates="track", cascade="all, delete-orphan"
    )
    segments: Mapped[list[PlaySegment]] = relationship(
        back_populates="track", cascade="all, delete-orphan"
    )


class TrackIdentity(Base):
    __tablename__ = "track_identities"
    __table_args__ = (UniqueConstraint("kind", "value", name="uq_track_identity"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    track_id: Mapped[str] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(String(2048), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    track: Mapped[Track] = relationship(back_populates="identities")


class PlaySegment(Base):
    __tablename__ = "play_segments"
    __table_args__ = (Index("ix_play_segments_track_started", "track_id", "started_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    track_id: Mapped[str] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    listened_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    start_position: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_position: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_reason: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="collector")
    title_at_play: Mapped[str | None] = mapped_column(String(512), nullable=True)
    artists_at_play: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    album_at_play: Mapped[str | None] = mapped_column(String(512), nullable=True)
    length_at_play: Mapped[float | None] = mapped_column(Float, nullable=True)
    path_at_play: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    completion: Mapped[float | None] = mapped_column(Float, nullable=True)
    seeked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    metadata_mismatch: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    playlist_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    playlist_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    playlist_item_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    playback_mode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    track: Mapped[Track] = relationship(back_populates="segments")


class PlaySession(Base):
    """Journal entry for a segment that is still open.

    One row exists per playing segment. It is written when playback starts and
    refreshed at every checkpoint, so a hard kill loses at most one checkpoint
    interval. A row that survives a crash is converted into a finished segment
    on the next start. Rows are removed together with the segment they become.
    """

    __tablename__ = "play_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    track_id: Mapped[str] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    start_position: Mapped[float | None] = mapped_column(Float, nullable=True)
    listened_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    last_position: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    title_at_play: Mapped[str | None] = mapped_column(String(512), nullable=True)
    artists_at_play: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    album_at_play: Mapped[str | None] = mapped_column(String(512), nullable=True)
    length_at_play: Mapped[float | None] = mapped_column(Float, nullable=True)
    path_at_play: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    seeked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    metadata_mismatch: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
    playlist_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    playlist_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    playlist_item_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    playback_mode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    track: Mapped[Track] = relationship()


class TrackFingerprint(Base):
    """One local audio fingerprint per track and algorithm.

    The fingerprint identifies the audio, not the tags, so it survives a
    retag or a move. ``path`` and the file stat describe the version that was
    scanned; a later scan replaces the row when the file changed.
    """

    __tablename__ = "track_fingerprints"
    __table_args__ = (
        UniqueConstraint("track_id", "algorithm", name="uq_track_fingerprints_track_algorithm"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    track_id: Mapped[str] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    algorithm: Mapped[str] = mapped_column(String(32), nullable=False)
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    path: Mapped[str] = mapped_column(String(2048), nullable=False)
    file_mtime_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    track: Mapped[Track] = relationship()
