"""Startup banner with no credentials."""

from __future__ import annotations

from pathlib import Path

from fb2k_statistic import __version__
from fb2k_statistic.config import Settings
from fb2k_statistic.utils.urls import redact_url


def startup_banner(settings: Settings, config_path: Path | None, database_url: str) -> list[str]:
    resolved_config = str(config_path) if config_path is not None else "built-in defaults"
    return [
        f"fb2k-statistic {__version__}",
        f"config: {resolved_config}",
        f"database: {redact_url(database_url)}",
        f"api: {redact_url(settings.api_root)}",
    ]
