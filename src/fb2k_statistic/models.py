"""Pydantic models for the beefweb player API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from fb2k_statistic.domain import PlaybackState

_MODEL_CONFIG = ConfigDict(populate_by_name=True, extra="ignore")


class ActiveItemInfo(BaseModel):
    model_config = _MODEL_CONFIG

    playlist_id: str | None = Field(default=None, alias="playlistId")
    playlist_index: int | None = Field(default=None, alias="playlistIndex")
    index: int | None = None
    position: float = 0.0
    duration: float = 0.0
    columns: list[str] = Field(default_factory=list)


class PlayerInfo(BaseModel):
    model_config = _MODEL_CONFIG

    name: str = ""
    title: str = ""
    version: str = ""
    plugin_version: str = Field(default="", alias="pluginVersion")


class VolumeInfo(BaseModel):
    model_config = _MODEL_CONFIG

    type: str = ""
    min: float = 0.0
    max: float = 0.0
    value: float = 0.0
    is_muted: bool = Field(default=False, alias="isMuted")


class PlayerState(BaseModel):
    model_config = _MODEL_CONFIG

    info: PlayerInfo = Field(default_factory=PlayerInfo)
    active_item: ActiveItemInfo = Field(default_factory=ActiveItemInfo, alias="activeItem")
    playback_state: PlaybackState = Field(default="stopped", alias="playbackState")
    volume: VolumeInfo = Field(default_factory=VolumeInfo)


class QueryResponse(BaseModel):
    model_config = _MODEL_CONFIG

    player: PlayerState | None = None
