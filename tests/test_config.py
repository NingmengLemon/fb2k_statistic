from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from fb2k_statistic.config import Settings, load_settings


def write_config(tmp_path: Path, data: dict[str, object]) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_loads_new_style_config(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        {
            "api_root": "http://127.0.0.1:1234/api",
            "username": "user",
            "password": "secret",
            "artist_delimiters": ["/"],
            "artist_join": "|",
        },
    )
    settings = load_settings(path)

    assert settings.api_root == "http://127.0.0.1:1234/api"
    assert settings.password_value == "secret"
    assert settings.artist_delimiters == ["/"]


def test_accepts_legacy_key_names(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        {
            "fb2k_artist_delimiters": ["/", ","],
            "database_artist_delimiter": "|",
        },
    )
    settings = load_settings(path)

    assert settings.artist_delimiters == ["/", ","]
    assert settings.artist_join == "|"


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path, {"columns_as_id": ["%title%"]})
    with pytest.raises(ValidationError):
        load_settings(path)


def test_env_overrides_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_config(tmp_path, {"api_root": "http://from-file/api"})
    monkeypatch.setenv("FB2K_API_ROOT", "http://from-env/api")

    settings = load_settings(path)
    assert settings.api_root == "http://from-env/api"


def test_relative_sqlite_url_resolves_against_config_dir(tmp_path: Path) -> None:
    path = write_config(tmp_path, {"database_url": "sqlite:///data/db.sqlite"})
    settings = load_settings(path)

    resolved = settings.resolve_database_url(path)
    assert resolved == f"sqlite:///{(tmp_path / 'data' / 'db.sqlite').resolve()}"


def test_absolute_sqlite_url_is_untouched(tmp_path: Path) -> None:
    absolute = f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}"
    path = write_config(tmp_path, {"database_url": absolute})
    settings = load_settings(path)

    assert settings.resolve_database_url(path) == absolute


def test_relative_log_file_resolves_against_config_dir(tmp_path: Path) -> None:
    path = write_config(tmp_path, {"log_file": "logs/app.log"})
    settings = load_settings(path)

    assert settings.resolve_log_file(path) == (tmp_path / "logs" / "app.log").resolve()


def test_password_is_not_rendered(tmp_path: Path) -> None:
    path = write_config(tmp_path, {"password": "topsecret"})
    settings = load_settings(path)

    assert "topsecret" not in repr(settings)
    assert "topsecret" not in settings.model_dump_json(exclude={"password"})


def test_empty_delimiters_are_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path, {"artist_delimiters": []})
    with pytest.raises(ValidationError):
        load_settings(path)


def test_invalid_log_level_is_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path, {"log_level": "BOGUS"})
    with pytest.raises(ValidationError):
        load_settings(path)


def test_bare_settings_do_not_read_ambient_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "config.json").write_text(
        json.dumps({"api_root": "http://ambient/api"}), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    assert Settings().api_root == "http://127.0.0.1:8880/api"


def test_example_config_is_usable() -> None:
    path = Path(__file__).parents[1] / "config.example.json"
    settings = load_settings(path)

    assert settings.preserved_artists == ["Leo/need"]
    assert settings.log_file == "fb2kstat.log"
    assert settings.checkpoint_interval == 30.0
    assert settings.heartbeat_interval == 30.0


def test_interval_settings_are_validated(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_settings(write_config(tmp_path, {"checkpoint_interval": 0}))
    with pytest.raises(ValidationError):
        load_settings(write_config(tmp_path, {"heartbeat_interval": 0}))
