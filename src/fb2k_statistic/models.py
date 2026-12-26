"""Pydantic models for the beefweb player API."""

from __future__ import annotations

from typing import Any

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


class PlayerOptionInfo(BaseModel):
    model_config = _MODEL_CONFIG

    id: str = ""
    name: str = ""
    type: str = ""
    value: Any = None
    enum_names: list[str] | None = Field(default=None, alias="enumNames")


class PlayerState(BaseModel):
    model_config = _MODEL_CONFIG

    info: PlayerInfo = Field(default_factory=PlayerInfo)
    active_item: ActiveItemInfo = Field(default_factory=ActiveItemInfo, alias="activeItem")
    playback_state: PlaybackState = Field(default="stopped", alias="playbackState")
    playback_mode: int | None = Field(default=None, alias="playbackMode")
    playback_modes: list[str] | None = Field(default=None, alias="playbackModes")
    options: list[PlayerOptionInfo] = Field(default_factory=list)
    volume: VolumeInfo = Field(default_factory=VolumeInfo)

    @property
    def resolved_playback_mode(self) -> str | None:
        """Return the human-readable playback order name from options or playbackMode."""
        for option in self.options:
            names = option.enum_names or []
            if (
                option.id in ("playbackOrder", "playbackMode")
                and option.type == "enum"
                and isinstance(option.value, int)
                and not isinstance(option.value, bool)
                and 0 <= option.value < len(names)
            ):
                name = names[option.value].strip()
                if name:
                    return name
        modes = self.playback_modes or []
        if self.playback_mode is not None and 0 <= self.playback_mode < len(modes):
            name = modes[self.playback_mode].strip()
            if name:
                return name
        return None


class QueryResponse(BaseModel):
    model_config = _MODEL_CONFIG

    player: PlayerState | None = None
