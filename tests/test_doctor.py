from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from fb2k_statistic.config import Settings
from fb2k_statistic.db.engine import create_db_engine
from fb2k_statistic.db.migrations import upgrade_schema
from fb2k_statistic.db.repository import TrackRepository
from fb2k_statistic.doctor import (
    Check,
    ClientFactory,
    PlayerClient,
    has_failures,
    run_doctor,
)
from fb2k_statistic.domain import OpenPlaySession, TrackMetadata
from fb2k_statistic.errors import BeefwebAuthError
from fb2k_statistic.models import PlayerState


class FakeClient:
    def __init__(
        self,
        *,
        error: Exception | None = None,
        player: PlayerState | None = None,
    ) -> None:
        self.error = error
        self.player = player
        self.closed = False

    async def get_player(self, columns: Sequence[str]) -> PlayerState:
        if self.error is not None:
            raise self.error
        return self.player or PlayerState()

    async def close(self) -> None:
        self.closed = True


def factory_for(client: FakeClient) -> ClientFactory:
    def factory(*args: object, **kwargs: object) -> PlayerClient:
        return client

    return factory


def make_settings(tmp_path: Path, *, log_file: str | None = None) -> Settings:
    return Settings(
        api_root="http://127.0.0.1:1/api",
        database_url=f"sqlite:///{tmp_path / 'doctor.db'}",
        log_file=log_file,
    )


def by_name(checks: list[Check]) -> dict[str, Check]:
    return {check.name: check for check in checks}


def test_missing_database_is_a_warning(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, log_file=str(tmp_path / "doctor.log"))

    checks = run_doctor(settings, None, client_factory=factory_for(FakeClient()))
    results = by_name(checks)

    assert results["config"].status == "ok"
    assert results["logging"].status == "ok"
    assert results["database"].status == "warn"
    assert results["beefweb"].status == "ok"
    assert results["package"].status == "ok"
    assert not has_failures(checks)
    assert (tmp_path / "doctor.log").exists()


def test_initialized_database_passes_write_and_recovery_checks(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'doctor.db'}"
    engine = create_db_engine(url)
    upgrade_schema(engine)
    engine.dispose()

    checks = run_doctor(make_settings(tmp_path), None, client_factory=factory_for(FakeClient()))
    results = by_name(checks)

    assert results["database"].status == "ok"
    assert results["database write"].status == "ok"
    assert results["recovery"].status == "ok"


def test_pending_session_is_reported(tmp_path: Path, db_path: Path, session_factory) -> None:
    with session_factory() as session:
        TrackRepository(session).save_session(
            OpenPlaySession(
                id="session-1",
                metadata=TrackMetadata(title="Song", artists=("A",), path="D:/Music/song.flac"),
                started_at=datetime(2026, 1, 1, 12, 0, 0),
                start_position=0.0,
                listened_seconds=30.0,
                last_position=30.0,
                last_seen=datetime(2026, 1, 1, 12, 0, 30),
            )
        )
        session.commit()

    settings = Settings(
        api_root="http://127.0.0.1:1/api",
        database_url=f"sqlite:///{db_path}",
        log_file=str(tmp_path / "doctor.log"),
    )
    checks = run_doctor(settings, None, client_factory=factory_for(FakeClient()))
    results = by_name(checks)

    assert results["recovery"].status == "warn"
    assert "will be recovered" in results["recovery"].message


def test_authentication_failure_is_explicit(tmp_path: Path) -> None:
    client = FakeClient(error=BeefwebAuthError("401"))

    checks = run_doctor(
        make_settings(tmp_path, log_file=str(tmp_path / "doctor.log")),
        None,
        client_factory=factory_for(client),
    )
    results = by_name(checks)

    assert results["beefweb"].status == "fail"
    assert "authentication failed" in results["beefweb"].message
    assert has_failures(checks)
    assert client.closed is True


def test_unreachable_beefweb_is_a_failure(tmp_path: Path) -> None:
    client = FakeClient(error=RuntimeError("connection refused"))

    checks = run_doctor(
        make_settings(tmp_path, log_file=str(tmp_path / "doctor.log")),
        None,
        client_factory=factory_for(client),
    )

    assert by_name(checks)["beefweb"].status == "fail"
    assert "connection refused" in by_name(checks)["beefweb"].message


def test_missing_database_directory_is_a_failure(tmp_path: Path) -> None:
    settings = Settings(
        api_root="http://127.0.0.1:1/api",
        database_url=f"sqlite:///{tmp_path / 'missing' / 'doctor.db'}",
        log_file=str(tmp_path / "doctor.log"),
    )

    checks = run_doctor(settings, None, client_factory=factory_for(FakeClient()))

    assert by_name(checks)["database"].status == "fail"
    assert has_failures(checks)


def test_missing_log_file_is_a_warning(tmp_path: Path) -> None:
    checks = run_doctor(make_settings(tmp_path), None, client_factory=factory_for(FakeClient()))

    assert by_name(checks)["logging"].status == "warn"
