from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from fb2k_statistic.cli import main
from fb2k_statistic.db.engine import create_db_engine, create_session_factory
from fb2k_statistic.db.models import PlaySegment, Track, TrackIdentity
from fb2k_statistic.doctor import Check


def write_config(tmp_path: Path, data: dict[str, object]) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def prepare_identity_db(tmp_path: Path) -> Path:
    config = write_config(tmp_path, {"database_url": "sqlite:///identity.db"})
    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    engine = create_db_engine(f"sqlite:///{tmp_path / 'identity.db'}")
    with create_session_factory(engine)() as session:
        track = Track(id="a" * 32, title="Song", artists="A")
        session.add(track)
        session.add(TrackIdentity(track_id=track.id, kind="path", value="d:/music/a.flac"))
        session.commit()
    engine.dispose()
    return config


def prepare_export_db(tmp_path: Path) -> Path:
    config = write_config(tmp_path, {"database_url": "sqlite:///export.db"})
    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    engine = create_db_engine(f"sqlite:///{tmp_path / 'export.db'}")
    with create_session_factory(engine)() as session:
        track = Track(id="t" * 32, title="Track", artists="A")
        session.add(track)
        session.add(
            PlaySegment(
                id="s1",
                track_id=track.id,
                started_at=datetime(2026, 1, 1, 12, 0, 0),
                listened_seconds=10.0,
                end_reason="pause",
                source="collector",
                title_at_play="Song",
                artists_at_play=["A"],
                length_at_play=100.0,
                completion=0.1,
            )
        )
        session.commit()
    engine.dispose()
    return config


def test_export_writes_jsonl(tmp_path: Path, capsys) -> None:
    config = prepare_export_db(tmp_path)
    capsys.readouterr()

    code = main(["export", "--config", str(config), "--log-level", "ERROR"])

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert code == 0
    assert len(lines) == 1
    assert lines[0]["segment_id"] == "s1"
    assert lines[0]["title"] == "Song"
    assert lines[0]["completion"] == 0.1


def test_export_filters_and_writes_a_file(tmp_path: Path) -> None:
    config = prepare_export_db(tmp_path)
    output = tmp_path / "plays.json"

    code = main(
        [
            "export",
            "--format",
            "json",
            "--since",
            "2026-01-02",
            "--output",
            str(output),
            "--config",
            str(config),
            "--log-level",
            "ERROR",
        ]
    )

    assert code == 0
    assert json.loads(output.read_text(encoding="utf-8")) == []


def test_export_rejects_an_invalid_since(tmp_path: Path, capsys) -> None:
    config = prepare_export_db(tmp_path)

    code = main(["export", "--since", "nope", "--config", str(config), "--log-level", "ERROR"])

    assert code == 2
    assert "invalid timestamp" in capsys.readouterr().err


def test_fingerprint_scan_reports_a_missing_fpcalc(tmp_path: Path, capsys) -> None:
    config = write_config(
        tmp_path,
        {
            "database_url": "sqlite:///fingerprint.db",
            "fpcalc_path": "fb2k-statistic-no-such-fpcalc",
        },
    )

    code = main(["fingerprint", "scan", "--config", str(config), "--log-level", "ERROR"])

    assert code == 2
    assert "fpcalc was not found" in capsys.readouterr().err


def test_fingerprint_commands_on_an_empty_database(tmp_path: Path, capsys) -> None:
    config = write_config(
        tmp_path,
        {
            "database_url": "sqlite:///fingerprint.db",
            "fpcalc_path": sys.executable,
        },
    )
    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    capsys.readouterr()

    scan_code = main(
        [
            "fingerprint",
            "scan",
            "--dry-run",
            "--json",
            "--config",
            str(config),
            "--log-level",
            "ERROR",
        ]
    )
    scan_payload = json.loads(capsys.readouterr().out)
    assert scan_code == 0
    assert scan_payload["scanned"] == 0
    assert scan_payload["failed"] == []

    duplicate_code = main(
        ["fingerprint", "duplicates", "--json", "--config", str(config), "--log-level", "ERROR"]
    )
    assert duplicate_code == 0
    assert json.loads(capsys.readouterr().out) == []


def test_backup_create_and_database_check(tmp_path: Path, capsys) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///ops.db"})
    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    capsys.readouterr()

    backup_code = main(
        ["backup", "create", "--json", "--config", str(config), "--log-level", "ERROR"]
    )
    backup_payload = json.loads(capsys.readouterr().out)
    assert backup_code == 0
    assert Path(backup_payload["path"]).is_file()
    assert backup_payload["retained"] == 1

    check_code = main(["db", "check", "--json", "--config", str(config), "--log-level", "ERROR"])
    check_payload = json.loads(capsys.readouterr().out)
    assert check_code == 0
    assert check_payload["ok"] is True
    assert check_payload["integrity"] == ["ok"]

    missing = write_config(tmp_path, {"database_url": "sqlite:///missing.db"})
    assert main(["db", "check", "--config", str(missing), "--log-level", "ERROR"]) == 2
    assert not (tmp_path / "missing.db").exists()


def test_db_upgrade_backs_up_an_older_schema(tmp_path: Path, capsys) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///old.db"})
    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    capsys.readouterr()

    database = tmp_path / "old.db"
    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE track_fingerprints")
        connection.execute("UPDATE schema_version SET version = 4")

    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0

    backups = list((tmp_path / "backups").glob("*.db"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as connection:
        assert connection.execute("select version from schema_version").fetchone()[0] == 4
    assert "schema version: 6" in capsys.readouterr().out


def test_config_init_and_check(tmp_path: Path, capsys) -> None:
    target = tmp_path / "new.json"

    code = main(["config", "init", "--config", str(target), "--log-level", "ERROR"])
    assert code == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["password"] is None
    assert payload["username"] is None
    assert payload["api_root"]
    capsys.readouterr()

    assert main(["config", "check", "--config", str(target), "--log-level", "ERROR"]) == 0
    assert "valid" in capsys.readouterr().out

    assert main(["config", "init", "--config", str(target), "--log-level", "ERROR"]) == 2
    assert main(["config", "init", "--force", "--config", str(target), "--log-level", "ERROR"]) == 0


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
    assert "schema version: 6" in capsys.readouterr().out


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


def test_status_json_reports_a_missing_database(tmp_path: Path, capsys) -> None:
    config = write_config(
        tmp_path, {"database_url": "sqlite:///fresh.db", "log_file": "status.log"}
    )

    code = main(["status", "--config", str(config), "--json", "--log-level", "ERROR"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["collector"]["state"] == "not running"
    assert payload["database"]["exists"] is False
    assert payload["database"]["schema_version"] == 0


def test_doctor_returns_checks_and_exit_code(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///fresh.db"})

    def fake_doctor(settings: object, config_path: object) -> list[Check]:
        return [Check("config", "ok", "fine")]

    monkeypatch.setattr("fb2k_statistic.cli.run_doctor", fake_doctor)

    code = main(["doctor", "--config", str(config), "--json", "--log-level", "ERROR"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert payload["checks"] == [{"name": "config", "status": "ok", "message": "fine"}]


def test_doctor_exits_non_zero_on_a_failed_check(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///fresh.db"})

    def fake_doctor(settings: object, config_path: object) -> list[Check]:
        return [Check("beefweb", "fail", "unreachable")]

    monkeypatch.setattr("fb2k_statistic.cli.run_doctor", fake_doctor)

    code = main(["doctor", "--config", str(config), "--log-level", "ERROR"])

    assert code == 1
    assert "[fail] beefweb: unreachable" in capsys.readouterr().out


def test_identity_conflicts_json(tmp_path: Path, capsys) -> None:
    config = prepare_identity_db(tmp_path)
    capsys.readouterr()

    code = main(
        ["identity", "conflicts", "--config", str(config), "--json", "--log-level", "ERROR"]
    )

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["total"] == 0


def test_identity_relocate_dry_run_does_not_change_the_database(tmp_path: Path, capsys) -> None:
    config = prepare_identity_db(tmp_path)
    capsys.readouterr()

    code = main(
        [
            "identity",
            "relocate",
            "--old",
            "D:/Music",
            "--new",
            "E:/Music",
            "--dry-run",
            "--json",
            "--config",
            str(config),
            "--log-level",
            "ERROR",
        ]
    )

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["changes"][0]["new"] == "e:/music/a.flac"
    engine = create_db_engine(f"sqlite:///{tmp_path / 'identity.db'}")
    with create_session_factory(engine)() as session:
        values = {identity.value for identity in session.scalars(select(TrackIdentity))}
    engine.dispose()
    assert values == {"d:/music/a.flac"}


def test_library_check_json_on_an_empty_database(tmp_path: Path, capsys) -> None:
    pytest.importorskip("tinytag")
    config = write_config(tmp_path, {"database_url": "sqlite:///library.db"})
    assert main(["db", "upgrade", "--config", str(config), "--log-level", "ERROR"]) == 0
    capsys.readouterr()

    code = main(["library", "check", "--json", "--config", str(config), "--log-level", "ERROR"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["checked"] == 0
    assert payload["problems"] == 0


def test_identity_commands_refuse_a_missing_database(tmp_path: Path, capsys) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///absent.db"})
    commands = [
        ["identity", "conflicts"],
        ["identity", "relocate", "--old", "D:/Music", "--new", "E:/Music"],
        ["identity", "merge", "a" * 32, "b" * 32],
    ]

    for command in commands:
        code = main([*command, "--config", str(config), "--log-level", "ERROR"])

        assert code == 2
        assert not (tmp_path / "absent.db").exists()
        assert "database does not exist" in capsys.readouterr().err


def test_library_check_rejects_a_non_positive_limit(tmp_path: Path, capsys) -> None:
    config = write_config(tmp_path, {"database_url": "sqlite:///library.db"})

    with pytest.raises(SystemExit) as excinfo:
        main(["library", "check", "--limit", "0", "--config", str(config), "--log-level", "ERROR"])

    assert excinfo.value.code == 2
    assert "must be a positive integer" in capsys.readouterr().err
