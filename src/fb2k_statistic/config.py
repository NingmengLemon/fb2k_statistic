"""Application settings.

Settings are loaded from, in increasing priority: ``config.json``, ``.env``,
environment variables and explicit constructor arguments. Unknown keys in the
JSON file are rejected so that typos and obsolete options fail loudly instead
of being silently ignored. A bare ``Settings()`` does not read ``config.json``;
callers must pass an explicit path to :func:`load_settings`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import (
    BaseSettings,
    JsonConfigSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from sqlalchemy.engine import URL

from fb2k_statistic.db.engine import sqlite_url_for_path

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Runtime configuration for the collector."""

    model_config = SettingsConfigDict(
        env_prefix="FB2K_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        populate_by_name=True,
        hide_input_in_errors=True,
        json_file=None,
        json_file_encoding="utf-8",
    )

    api_root: str = "http://127.0.0.1:8880/api"
    username: str | None = None
    password: SecretStr | None = None

    database_path: str = "fb2k_playback_statistic.db"

    artist_delimiters: list[str] = Field(
        default_factory=lambda: ["/", ","],
        validation_alias=AliasChoices("artist_delimiters", "fb2k_artist_delimiters"),
    )
    preserved_artists: list[str] = Field(default_factory=lambda: ["Leo/need"])
    artist_join: str = Field(
        default="|",
        validation_alias=AliasChoices("artist_join", "database_artist_delimiter"),
    )

    library_roots: list[str] = Field(default_factory=list)
    library_timeout: float = Field(default=2.0, gt=0.0)

    fpcalc_path: str = "fpcalc"
    fingerprint_length: int = Field(default=120, gt=0)
    fingerprint_timeout: float = Field(default=30.0, gt=0.0)
    backup_keep: int = Field(default=7, ge=1)

    retry_interval: float = Field(default=2.0, ge=0.0)
    max_retry_interval: float = Field(default=60.0, ge=1.0)
    request_timeout: float = Field(default=10.0, gt=0.0)
    record_threshold: float = Field(default=0.0, ge=0.0)
    checkpoint_interval: float = Field(default=30.0, ge=1.0)
    heartbeat_interval: float = Field(default=30.0, ge=1.0)
    log_level: LogLevel = "INFO"
    log_file: str | None = None
    log_max_bytes: int = Field(default=5_000_000, ge=0)
    log_backup_count: int = Field(default=3, ge=0)

    @field_validator("api_root")
    @classmethod
    def _strip_api_root(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            raise ValueError("api_root must not be empty")
        return value

    @field_validator("database_path")
    @classmethod
    def _validate_database_path(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("database_path must not be empty")
        if "://" in value:
            raise ValueError(
                "database_path must be a filesystem path, not a URL (remove the sqlite:/// prefix)"
            )
        return value

    @field_validator("artist_delimiters")
    @classmethod
    def _require_delimiters(cls, value: list[str]) -> list[str]:
        cleaned = [item for item in value if item]
        if not cleaned:
            raise ValueError("artist_delimiters must contain at least one delimiter")
        return cleaned

    @field_validator("artist_join")
    @classmethod
    def _require_artist_join(cls, value: str) -> str:
        if not value:
            raise ValueError("artist_join must not be empty")
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            JsonConfigSettingsSource(settings_cls),
            file_secret_settings,
        )

    @property
    def password_value(self) -> str | None:
        return self.password.get_secret_value() if self.password else None

    def resolve_database_path(self, config_path: Path | None = None) -> Path | None:
        """Resolve a relative database file path against the config file directory.

        Returns ``None`` for an in-memory SQLite database (``:memory:``).
        Relative database paths are otherwise resolved against the process
        working directory, which silently creates a second database when the
        collector is started from somewhere else.
        """
        if self.database_path == ":memory:":
            return None
        path = Path(self.database_path).expanduser()
        if path.is_absolute():
            return path
        base = config_path.parent if config_path else Path.cwd()
        return (base / path).resolve()

    def resolve_database_url(self, config_path: Path | None = None) -> URL:
        """Build a SQLAlchemy SQLite URL for the configured database path."""
        resolved = self.resolve_database_path(config_path)
        return sqlite_url_for_path(":memory:" if resolved is None else resolved)

    def resolve_log_file(self, config_path: Path | None = None) -> Path | None:
        """Resolve a relative log path against the config file directory."""
        if not self.log_file:
            return None
        path = Path(self.log_file)
        if path.is_absolute():
            return path
        base = config_path.parent if config_path else Path.cwd()
        return (base / path).resolve()


def load_settings(config_path: Path | None = None) -> Settings:
    """Load settings, optionally from an explicit JSON file."""
    if config_path is None:
        return Settings()

    overrides = dict(Settings.model_config)
    overrides["json_file"] = str(config_path)

    class FileSettings(Settings):
        model_config = SettingsConfigDict(**overrides)

    return FileSettings()
