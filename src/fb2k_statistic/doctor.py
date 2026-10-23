"""Environment checks that explain why the collector would not work.

The command is read-only with one exception: it opens the configured log file
for append to prove that logging will succeed.
"""

from __future__ import annotations

import asyncio
import contextlib
import platform
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Protocol

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import SQLAlchemyError

from fb2k_statistic import __version__
from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import COLUMNS
from fb2k_statistic.config import Settings
from fb2k_statistic.db.engine import create_db_engine, create_session_factory, sqlite_path_from_url
from fb2k_statistic.db.migrations import SCHEMA_VERSION, current_schema_version
from fb2k_statistic.db.models import PlaySession
from fb2k_statistic.errors import BeefwebAuthError
from fb2k_statistic.models import PlayerState

CheckStatus = Literal["ok", "warn", "fail"]


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    status: CheckStatus
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class PlayerClient(Protocol):
    async def get_player(self, columns: Sequence[str]) -> PlayerState: ...

    async def close(self) -> None: ...


ClientFactory = Callable[..., PlayerClient]


def run_doctor(
    settings: Settings,
    config_path: Path | None,
    *,
    client_factory: ClientFactory = BeefwebClient,
) -> list[Check]:
    """Run every check, including one request to beefweb."""
    checks = [
        _check_config(settings, config_path),
        _check_logging(settings, config_path),
    ]
    checks.extend(_check_database(settings, config_path))
    checks.append(asyncio.run(_check_beefweb(settings, client_factory)))
    checks.append(_check_runtime())
    return checks


def has_failures(checks: Sequence[Check]) -> bool:
    return any(check.status == "fail" for check in checks)


def render_checks(checks: Sequence[Check]) -> str:
    return "\n".join(f"[{check.status}] {check.name}: {check.message}" for check in checks)


def _check_config(settings: Settings, config_path: Path | None) -> Check:
    source = str(config_path) if config_path is not None else "built-in defaults"
    return Check("config", "ok", f"{source}; api_root={settings.api_root}")


def _check_logging(settings: Settings, config_path: Path | None) -> Check:
    log_file = settings.resolve_log_file(config_path)
    if log_file is None:
        return Check(
            "logging", "warn", "log_file is not set; errors are only visible on the console"
        )
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8"):
            pass
    except OSError as exc:
        return Check("logging", "fail", f"cannot write {log_file}: {exc}")
    return Check("logging", "ok", f"writing to {log_file}")


def _check_database(settings: Settings, config_path: Path | None) -> list[Check]:
    url = settings.resolve_database_url(config_path)
    path = sqlite_path_from_url(url)
    if path is not None and not path.exists():
        if not path.parent.exists():
            return [Check("database", "fail", f"directory does not exist: {path.parent}")]
        return [
            Check(
                "database",
                "warn",
                f"{path} does not exist yet; it will be created on first run",
            )
        ]

    try:
        engine = create_db_engine(url)
    except SQLAlchemyError as exc:
        return [Check("database", "fail", f"cannot open {path or url}: {exc}")]

    try:
        version = current_schema_version(engine)
        location = str(path) if path is not None else url
        if version == 0:
            return [
                Check(
                    "database",
                    "warn",
                    f"{location} has no schema yet; it will be created on first run",
                )
            ]
        if version < SCHEMA_VERSION:
            return [
                Check(
                    "database",
                    "warn",
                    f"schema {version} at {location}; expected {SCHEMA_VERSION}, run `db upgrade`",
                )
            ]
        if version > SCHEMA_VERSION:
            return [
                Check(
                    "database",
                    "fail",
                    f"schema {version} is newer than supported version {SCHEMA_VERSION}",
                )
            ]

        checks = [Check("database", "ok", f"schema {version} at {location}")]
        error = _probe_write(engine)
        checks.append(
            Check("database write", "ok", "write transaction acquired")
            if error is None
            else Check("database write", "fail", error)
        )
        checks.append(_check_journal(engine))
        return checks
    finally:
        engine.dispose()


def _probe_write(engine: Engine) -> str | None:
    try:
        with engine.connect() as connection:
            autocommit = connection.execution_options(isolation_level="AUTOCOMMIT")
            autocommit.exec_driver_sql("BEGIN IMMEDIATE")
            autocommit.exec_driver_sql("ROLLBACK")
    except SQLAlchemyError as exc:
        return str(exc)
    return None


def _check_journal(engine: Engine) -> Check:
    try:
        with create_session_factory(engine)() as session:
            pending = int(session.scalar(select(func.count()).select_from(PlaySession)) or 0)
    except SQLAlchemyError as exc:
        return Check("recovery", "warn", f"cannot read the session journal: {exc}")
    if pending:
        return Check(
            "recovery", "warn", f"{pending} interrupted session(s) will be recovered on next start"
        )
    return Check("recovery", "ok", "no interrupted sessions")


async def _check_beefweb(settings: Settings, client_factory: ClientFactory) -> Check:
    client = client_factory(
        settings.api_root,
        username=settings.username,
        password=settings.password_value,
        request_timeout=settings.request_timeout,
    )
    try:
        player = await client.get_player(COLUMNS)
    except BeefwebAuthError:
        return Check(
            "beefweb",
            "fail",
            f"authentication failed at {settings.api_root}; check username and password",
        )
    except Exception as exc:
        return Check("beefweb", "fail", f"cannot reach {settings.api_root}: {exc}")
    finally:
        with contextlib.suppress(Exception):
            await client.close()
    return Check(
        "beefweb", "ok", f"{settings.api_root} reachable, playback state {player.playback_state}"
    )


def _check_runtime() -> Check:
    return Check(
        "package", "ok", f"fb2k-statistic {__version__} on Python {platform.python_version()}"
    )
