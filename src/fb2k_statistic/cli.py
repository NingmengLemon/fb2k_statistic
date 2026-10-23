"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import COLUMNS, CollectorService, snapshot_from_player
from fb2k_statistic.config import Settings, load_settings
from fb2k_statistic.db.engine import (
    create_db_engine,
    create_session_factory,
    heartbeat_path_for_url,
    stop_path_for_url,
)
from fb2k_statistic.db.locking import acquire_database_lock
from fb2k_statistic.db.migrate_legacy import migrate_legacy
from fb2k_statistic.db.migrations import current_schema_version, upgrade_schema
from fb2k_statistic.db.recovery import recover_open_sessions
from fb2k_statistic.doctor import has_failures, render_checks, run_doctor
from fb2k_statistic.errors import ConfigError, Fb2kStatisticError
from fb2k_statistic.logging_setup import configure_logging
from fb2k_statistic.status import collect_status, render_status
from fb2k_statistic.utils.urls import redact_url

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _bootstrap_logging(args)
    try:
        return dispatch(args)
    except Fb2kStatisticError as exc:
        logger.error("%s", exc)
        return 2
    except ValidationError as exc:
        logger.error("invalid configuration: %s", exc)
        return 2
    except Exception:
        logger.exception("unexpected error")
        return 2


def dispatch(args: argparse.Namespace) -> int:
    config_path = _resolve_config_path(args)
    args.config = config_path
    settings = load_and_configure(args, config_path)
    match args.command:
        case "run":
            return command_run(args, settings)
        case "inspect":
            return command_inspect(settings)
        case "stop":
            return command_stop(args, settings)
        case "status":
            return command_status(args, settings)
        case "doctor":
            return command_doctor(args, settings)
        case "migrate-legacy":
            return command_migrate(args, settings)
        case "db":
            return command_db(args, settings)
        case "config":
            return command_config(args, settings)
        case _:  # pragma: no cover - argparse enforces the choices
            raise ConfigError(f"unknown command: {args.command}")


def _resolve_config_path(args: argparse.Namespace) -> Path | None:
    if args.config is not None:
        if not args.config.exists():
            raise ConfigError(f"config file not found: {args.config}")
        return args.config
    default = Path("config.json")
    return default if default.exists() else None


def _bootstrap_logging(args: argparse.Namespace) -> None:
    """Open a log file before settings are validated.

    Under pythonw there is no console, so a configuration error would otherwise
    vanish. The bootstrap logger is replaced by the configured one afterwards.
    """
    target = args.log_file
    if target is None and sys.stdout is None:
        target = Path.cwd() / "fb2kstat.log"
    if target is None:
        return
    try:
        configure_logging("INFO", target)
    except OSError:
        logging.basicConfig(level="INFO")


def load_and_configure(args: argparse.Namespace, config_path: Path | None) -> Settings:
    settings = load_settings(config_path)
    level = args.log_level or settings.log_level
    log_file = args.log_file or settings.resolve_log_file(config_path)
    configure_logging(
        level,
        log_file,
        max_bytes=settings.log_max_bytes,
        backup_count=settings.log_backup_count,
    )
    return settings


def command_run(args: argparse.Namespace, settings: Settings) -> int:
    database_url = settings.resolve_database_url(args.config)
    lock = acquire_database_lock(database_url)
    try:
        engine = create_db_engine(database_url)
        upgrade_schema(engine)
        session_factory = create_session_factory(engine)
        if lock is None:
            logger.warning("skipping crash recovery: the database is not a lockable SQLite file")
        else:
            report = recover_open_sessions(
                session_factory, record_threshold=settings.record_threshold
            )
            if report.total:
                logger.warning(
                    "recovered %d interrupted segment(s) for %.0f seconds; skipped %d",
                    report.recovered,
                    report.listened_seconds,
                    report.skipped,
                )
        client = BeefwebClient(
            settings.api_root,
            username=settings.username,
            password=settings.password_value,
            request_timeout=settings.request_timeout,
        )
        service = CollectorService(
            settings,
            session_factory,
            client,
            stop_file=stop_path_for_url(database_url),
            heartbeat_path=heartbeat_path_for_url(database_url),
        )
        logger.info("collecting from %s", settings.api_root)
        try:
            if args.run_for is not None:
                asyncio.run(asyncio.wait_for(service.run(), timeout=args.run_for))
            else:
                asyncio.run(service.run())
        except TimeoutError:
            logger.info("run finished after %.1f seconds", args.run_for)
        except KeyboardInterrupt:
            logger.info("interrupted")
        return 0
    finally:
        if lock is not None:
            lock.release()


def command_stop(args: argparse.Namespace, settings: Settings) -> int:
    database_url = settings.resolve_database_url(args.config)
    stop_file = stop_path_for_url(database_url)
    if stop_file is None:
        raise ConfigError("stop is only supported for SQLite databases")
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    stop_file.touch()
    print(f"stop requested: {stop_file}")
    return 0


def command_status(args: argparse.Namespace, settings: Settings) -> int:
    report = collect_status(settings, args.config)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(render_status(report))
    return 1 if report.errors else 0


def command_doctor(args: argparse.Namespace, settings: Settings) -> int:
    checks = run_doctor(settings, args.config)
    failed = has_failures(checks)
    if args.json:
        payload = {"ok": not failed, "checks": [check.to_dict() for check in checks]}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_checks(checks))
    return 1 if failed else 0


def command_inspect(settings: Settings) -> int:
    payload = asyncio.run(_inspect(settings))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


async def _inspect(settings: Settings) -> dict[str, object]:
    async with BeefwebClient(
        settings.api_root,
        username=settings.username,
        password=settings.password_value,
        request_timeout=settings.request_timeout,
    ) as client:
        player = await client.get_player(COLUMNS)

    snapshot = snapshot_from_player(player, settings)
    payload: dict[str, object] = {
        "state": snapshot.state,
        "position_seconds": round(snapshot.position, 3),
        "duration_seconds": round(snapshot.duration, 3),
    }
    if snapshot.metadata is not None:
        metadata = snapshot.metadata
        payload["track"] = {
            "title": metadata.title,
            "artists": list(metadata.artists),
            "album": metadata.album,
            "length_seconds": metadata.length_seconds,
            "path": metadata.path,
            "metadata_key": metadata.metadata_key.value,
            "path_key": metadata.path_key.value if metadata.path_key else None,
        }
    return payload


def command_migrate(args: argparse.Namespace, settings: Settings) -> int:
    database_url = settings.resolve_database_url(args.config)
    lock = acquire_database_lock(database_url)
    try:
        engine = create_db_engine(database_url)
        upgrade_schema(engine)
        report = migrate_legacy(
            args.source,
            engine,
            force=args.force,
            artist_join=settings.artist_join,
        )
        rendered = report.to_json()
        print(rendered)
        if args.report is not None:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(rendered + "\n", encoding="utf-8")
        return 0
    finally:
        if lock is not None:
            lock.release()


def command_db(args: argparse.Namespace, settings: Settings) -> int:
    database_url = settings.resolve_database_url(args.config)
    if args.db_action == "upgrade":
        lock = acquire_database_lock(database_url)
        try:
            engine = create_db_engine(database_url)
            version = upgrade_schema(engine)
            print(f"schema version: {version}")
            return 0
        finally:
            if lock is not None:
                lock.release()
    engine = create_db_engine(database_url)
    print(f"schema version: {current_schema_version(engine)}")
    return 0


def command_config(args: argparse.Namespace, settings: Settings) -> int:
    if args.config_action != "show":
        raise ConfigError(f"unknown config action: {args.config_action}")
    payload = settings.model_dump(mode="json", exclude={"password", "username"})
    payload["username"] = "***" if settings.username else None
    payload["password"] = "***" if settings.password else None
    payload["resolved_database_url"] = redact_url(settings.resolve_database_url(args.config))
    resolved_log_file = settings.resolve_log_file(args.config)
    payload["resolved_log_file"] = str(resolved_log_file) if resolved_log_file else None
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fb2k-statistic",
        description="Record foobar2000 playback statistics through the beefweb plugin.",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=None, help="path to config.json")
    common.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="override the configured log level",
    )
    common.add_argument("--log-file", type=Path, default=None, help="write logs to a file")

    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser(
        "run", parents=[common], help="collect playback statistics until stopped"
    )
    run_parser.add_argument(
        "--run-for",
        type=float,
        default=None,
        metavar="SECONDS",
        help="stop automatically after this many seconds (smoke tests)",
    )
    commands.add_parser("inspect", parents=[common], help="print the current player state once")
    commands.add_parser("stop", parents=[common], help="ask a running collector to stop gracefully")

    status = commands.add_parser(
        "status", parents=[common], help="print collector state and recent activity"
    )
    status.add_argument("--json", action="store_true", help="print machine-readable JSON")

    doctor = commands.add_parser(
        "doctor", parents=[common], help="check configuration, database and beefweb"
    )
    doctor.add_argument("--json", action="store_true", help="print machine-readable JSON")

    migrate = commands.add_parser(
        "migrate-legacy", parents=[common], help="import the legacy SQLite database"
    )
    migrate.add_argument("--source", type=Path, required=True, help="legacy database path")
    migrate.add_argument("--force", action="store_true", help="replace existing target data")
    migrate.add_argument("--report", type=Path, default=None, help="write the report as JSON")

    database = commands.add_parser("db", help="database maintenance")
    database_commands = database.add_subparsers(dest="db_action", required=True)
    database_commands.add_parser(
        "upgrade", parents=[common], help="apply pending schema migrations"
    )
    database_commands.add_parser(
        "version", parents=[common], help="print the current schema version"
    )

    config = commands.add_parser("config", help="configuration helpers")
    config_commands = config.add_subparsers(dest="config_action", required=True)
    config_commands.add_parser(
        "show", parents=[common], help="print the effective configuration, redacted"
    )

    return parser


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
