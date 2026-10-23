from __future__ import annotations

import json
from pathlib import Path

from fb2k_statistic.cli import main


def write_config(tmp_path: Path, data: dict[str, object]) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_config_show_redacts_credentials(tmp_path: Path, capsys) -> None:
    config = write_config(
        tmp_path,
        {"username": "listener", "password": "topsecret", "api_root": "http://host/api"},
    )

    code = main(["config", "show", "--config", str(config), "--log-level", "ERROR"])

    output = capsys.readouterr().out
    assert code == 0
    assert "topsecret" not in output
    assert "listener" not in output
    assert '"***"' in output
    assert "http://host/api" in output


def test_missing_config_returns_error(tmp_path: Path) -> None:
    code = main(["config", "show", "--config", str(tmp_path / "missing.json")])
    assert code == 2


def test_db_version_reports_zero_for_fresh_database(tmp_path: Path, capsys) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///fresh.db"})

    code = main(["db", "version", "--config", str(config), "--log-level", "ERROR"])

    assert code == 0
    assert "schema version: 0" in capsys.readouterr().out


def test_db_upgrade_creates_schema(tmp_path: Path, capsys) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///fresh.db"})

    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    assert (tmp_path / "fresh.db").exists()

    assert main(["db", "version", "--config", str(config), "--log-level", "ERROR"]) == 0
    assert "schema version: 1" in capsys.readouterr().out


def test_stop_command_writes_stop_file(tmp_path: Path) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///fresh.db"})

    assert main(["stop", "--config", str(config), "--log-level", "ERROR"]) == 0
    assert (tmp_path / "fresh.db.stop").exists()


def test_invalid_config_is_logged_before_settings_load(tmp_path: Path) -> None:
    config = write_config(tmp_path, {"unknown_key": "value"})
    log_file = tmp_path / "bootstrap.log"

    code = main(["config", "show", "--config", str(config), "--log-file", str(log_file)])

    assert code == 2
    assert "invalid configuration" in log_file.read_text(encoding="utf-8")


def test_invalid_log_level_returns_error(tmp_path: Path) -> None:
    config = write_config(tmp_path, {"log_level": "BOGUS"})
    assert main(["config", "show", "--config", str(config)]) == 2
