from __future__ import annotations

from pathlib import Path

from fb2k_statistic import __version__
from fb2k_statistic.banner import startup_banner
from fb2k_statistic.config import Settings


def test_banner_lists_paths_without_credentials() -> None:
    settings = Settings(
        api_root="http://listener:topsecret@127.0.0.1:8880/api",
        username="listener",
        password="topsecret",
    )

    lines = startup_banner(settings, Path("config.json"), "sqlite:///C:/music/playback.db")
    joined = "\n".join(lines)

    assert lines[0] == f"fb2k-statistic {__version__}"
    assert "config: config.json" in joined
    assert str(Path("C:/music/playback.db")) in joined
    assert "http://127.0.0.1:8880/api" in joined
    assert "listener" not in joined
    assert "topsecret" not in joined


def test_banner_reports_built_in_defaults() -> None:
    lines = startup_banner(Settings(), None, "sqlite:///playback.db")

    assert lines[1] == "config: built-in defaults"
