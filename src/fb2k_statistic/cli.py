"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol, TextIO

from pydantic import ValidationError
from sqlalchemy import Engine

from fb2k_statistic.banner import startup_banner
from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import COLUMNS, CollectorService, snapshot_from_player
from fb2k_statistic.config import Settings, load_settings
from fb2k_statistic.db.backup import backup_database
from fb2k_statistic.db.engine import (
    DatabaseTarget,
    create_db_engine,
    create_session_factory,
    heartbeat_path_for_url,
    redact_database_url,
    sqlite_path_from_url,
    stop_path_for_url,
)
from fb2k_statistic.db.health import check_database
from fb2k_statistic.db.locking import acquire_database_lock
from fb2k_statistic.db.maintenance import find_conflicts, merge_tracks, relocate_paths
from fb2k_statistic.db.migrate_legacy import migrate_legacy
from fb2k_statistic.db.migrations import (
    SCHEMA_VERSION,
    current_schema_version,
    upgrade_schema,
)
from fb2k_statistic.db.recovery import recover_open_sessions
from fb2k_statistic.doctor import has_failures, render_checks, run_doctor
from fb2k_statistic.errors import ConfigError, Fb2kStatisticError, MaintenanceError
from fb2k_statistic.export import (
    PlayRecord,
    iter_play_records,
    parse_timestamp,
    write_json_array,
    write_jsonl,
)
from fb2k_statistic.fingerprint import (
    FpcalcRunner,
    find_duplicate_groups,
    render_groups,
    scan_library,
)
from fb2k_statistic.library import LibraryReader, backfill_path_identities
from fb2k_statistic.library.check import check_library
from fb2k_statistic.logging_setup import configure_logging
from fb2k_statistic.status import collect_status, render_status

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
    if args.command == "config" and args.config_action == "init":
        return command_config(args, Settings())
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
        case "identity":
            return command_identity(args, settings)
        case "library":
            return command_library(args, settings)
        case "export":
            return command_export(args, settings)
        case "fingerprint":
            return command_fingerprint(args, settings)
        case "backup":
            return command_backup(args, settings)
        case "migrate-legacy":
            return command_migrate(args, settings)
        case "db":
            return command_db(args, settings)
        case "config":
            return command_config(args, settings)
        case _:  # pragma: no cover - argparse enforces the choices
            raise ConfigError(f"unknown command: {args.command}")


def _resolve_config_path(args: argparse.Namespace) -> Path | None:
    if args.command == "config" and args.config_action == "init":
        return args.config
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
        for line in startup_banner(settings, args.config, database_url):
            logger.info("%s", line)
        engine = create_db_engine(database_url)
        _backup_before_upgrade(database_url, engine, settings)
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
        reader = LibraryReader(
            timeout=settings.library_timeout,
            roots=settings.library_roots,
        )
        service = CollectorService(
            settings,
            session_factory,
            client,
            stop_file=stop_path_for_url(database_url),
            heartbeat_path=heartbeat_path_for_url(database_url),
            library_reader=reader,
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


def _open_existing_engine(database: DatabaseTarget) -> Engine:
    """Open a database that must already exist and be initialized.

    ``create_db_engine`` creates a new SQLite file on connect, so a typo in the
    database path would otherwise look like an empty library instead of an error.
    """
    path = sqlite_path_from_url(database)
    if path is not None and not path.exists():
        raise MaintenanceError(f"database does not exist: {path}")
    engine = create_db_engine(database)
    if current_schema_version(engine) == 0:
        engine.dispose()
        raise MaintenanceError(
            "database is not initialized; run `db upgrade` or start the collector"
        )
    return engine


def command_identity(args: argparse.Namespace, settings: Settings) -> int:
    database_url = settings.resolve_database_url(args.config)
    match args.identity_action:
        case "conflicts":
            engine = _open_existing_engine(database_url)
            try:
                report = find_conflicts(
                    create_session_factory(engine), artist_join=settings.artist_join
                )
            finally:
                engine.dispose()
            if args.json:
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
                print(report.render())
            return 1 if report.total else 0
        case "relocate":
            lock = acquire_database_lock(database_url)
            try:
                engine = _open_existing_engine(database_url)
                try:
                    report = relocate_paths(
                        create_session_factory(engine),
                        old_prefix=args.old,
                        new_prefix=args.new,
                        dry_run=args.dry_run,
                    )
                finally:
                    engine.dispose()
            finally:
                if lock is not None:
                    lock.release()
            _print_maintenance(report, json_output=args.json)
            return 0
        case "merge":
            lock = acquire_database_lock(database_url)
            try:
                engine = _open_existing_engine(database_url)
                try:
                    if current_schema_version(engine) < 5:
                        raise MaintenanceError(
                            "merging fingerprints requires schema 5; run `db upgrade`"
                        )
                    report = merge_tracks(
                        create_session_factory(engine),
                        source_selector=args.source,
                        target_selector=args.target,
                        dry_run=args.dry_run,
                    )
                finally:
                    engine.dispose()
            finally:
                if lock is not None:
                    lock.release()
            _print_maintenance(report, json_output=args.json)
            return 0
        case "backfill":
            roots = args.library_roots or settings.library_roots
            lock = None if args.dry_run else acquire_database_lock(database_url)
            try:
                engine = _open_existing_engine(database_url)
                try:
                    report = backfill_path_identities(
                        create_session_factory(engine),
                        roots=roots,
                        delimiters=settings.artist_delimiters,
                        preserved=settings.preserved_artists,
                        artist_join=settings.artist_join,
                        dry_run=args.dry_run,
                    )
                finally:
                    engine.dispose()
            finally:
                if lock is not None:
                    lock.release()
            _print_maintenance(report, json_output=args.json)
            if args.strict and (report.files_unreadable > 0 or bool(report.ambiguous)):
                return 1
            return 0
        case _:  # pragma: no cover - argparse enforces the choices
            raise MaintenanceError(f"unknown identity action: {args.identity_action}")


class _MaintenanceReport(Protocol):
    def to_dict(self) -> dict[str, object]: ...

    def render(self) -> str: ...


def _print_maintenance(report: _MaintenanceReport, *, json_output: bool) -> None:
    if json_output:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.render())


def command_library(args: argparse.Namespace, settings: Settings) -> int:
    reader = LibraryReader(
        timeout=settings.library_timeout,
        roots=settings.library_roots,
    )
    if not reader.available:
        raise ConfigError(
            "tinytag is not installed; install the library extra with `uv sync --extra library`"
        )
    database_url = settings.resolve_database_url(args.config)
    engine = create_db_engine(database_url)
    try:
        if current_schema_version(engine) == 0:
            raise MaintenanceError(
                "database is not initialized; run `db upgrade` or start the collector"
            )
        report = check_library(
            create_session_factory(engine),
            reader,
            artist_join=settings.artist_join,
            delimiters=settings.artist_delimiters,
            preserved=settings.preserved_artists,
            limit=None if args.all else args.limit,
        )
    finally:
        engine.dispose()
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.render())
    return 1 if report.problems else 0


def command_export(args: argparse.Namespace, settings: Settings) -> int:
    since = _parse_time_arg(args.since)
    until = _parse_time_arg(args.until)
    if since is not None and until is not None and since >= until:
        raise ConfigError("--since must be earlier than --until")
    if args.output is None and sys.stdout is None:
        raise ConfigError("no console output is available; pass --output")

    database_url = settings.resolve_database_url(args.config)
    engine = create_db_engine(database_url)
    try:
        version = current_schema_version(engine)
        if version < 3:
            raise MaintenanceError(
                f"database schema {version} cannot export playback snapshots; run `db upgrade`"
            )
        factory = create_session_factory(engine)
        with factory() as session:
            records = iter_play_records(
                session,
                artist_join=settings.artist_join,
                since=since,
                until=until,
            )
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open("w", encoding="utf-8", newline="\n") as stream:
                    count = _write_export(records, stream, args.format)
            else:
                count = _write_export(records, sys.stdout, args.format)
    finally:
        engine.dispose()
    logger.info("exported %d play(s)", count)
    return 0


def command_fingerprint(args: argparse.Namespace, settings: Settings) -> int:
    runner = FpcalcRunner(
        settings.fpcalc_path,
        length=settings.fingerprint_length,
        timeout=settings.fingerprint_timeout,
    )
    if not runner.available():
        raise ConfigError(
            f"fpcalc was not found: {settings.fpcalc_path}; install Chromaprint or set fpcalc_path"
        )

    database_url = settings.resolve_database_url(args.config)
    engine = create_db_engine(database_url)
    try:
        version = current_schema_version(engine)
        if version < 5:
            raise MaintenanceError(
                f"database schema {version} has no fingerprint table; run `db upgrade`"
            )
        if args.fingerprint_action == "scan":
            since = _parse_time_arg(args.since)
            report = scan_library(
                create_session_factory(engine),
                runner,
                since=since,
                limit=args.limit,
                force=args.force,
                dry_run=args.dry_run,
            )
            if args.json:
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
                print(report.render())
            return 1 if args.strict and report.failed else 0
        if args.fingerprint_action == "duplicates":
            groups = find_duplicate_groups(
                create_session_factory(engine),
                algorithm=runner.algorithm,
                duration_tolerance=args.duration_tolerance,
                artist_join=settings.artist_join,
            )
            if args.json:
                print(
                    json.dumps(
                        [group.to_dict() for group in groups],
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print(render_groups(groups))
            return 0
    finally:
        engine.dispose()
    raise ConfigError(f"unknown fingerprint action: {args.fingerprint_action}")


def _parse_time_arg(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_timestamp(value)
    except ValueError as exc:
        raise ConfigError(f"invalid timestamp: {value}") from exc


def _write_export(records: Iterable[PlayRecord], stream: TextIO, fmt: str) -> int:
    if fmt == "json":
        return write_json_array(records, stream)
    return write_jsonl(records, stream)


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
            _backup_before_upgrade(database_url, engine, settings)
            version = upgrade_schema(engine)
            print(f"schema version: {version}")
            return 0
        finally:
            if lock is not None:
                lock.release()
    if args.db_action == "check":
        path = sqlite_path_from_url(database_url)
        if path is not None and not path.exists():
            raise MaintenanceError(f"database does not exist: {path}")
        engine = create_db_engine(database_url)
        try:
            if current_schema_version(engine) == 0:
                raise MaintenanceError("database is not initialized; run `db upgrade`")
            report = check_database(engine)
        finally:
            engine.dispose()
        if args.json:
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(report.render())
        return 0 if report.ok else 1
    engine = create_db_engine(database_url)
    version = current_schema_version(engine)
    engine.dispose()
    print(f"schema version: {version}")
    return 0


def _backup_before_upgrade(database: DatabaseTarget, engine: Engine, settings: Settings) -> None:
    version = current_schema_version(engine)
    if version <= 0 or version >= SCHEMA_VERSION:
        return
    if sqlite_path_from_url(database) is None:
        logger.warning("skipping pre-migration backup: the database is not a SQLite file")
        return
    result = backup_database(database, keep=settings.backup_keep)
    logger.info(
        "backed up schema %s to %s before migrating to %s",
        version,
        result.path,
        SCHEMA_VERSION,
    )


def command_backup(args: argparse.Namespace, settings: Settings) -> int:
    if args.backup_action != "create":
        raise ConfigError(f"unknown backup action: {args.backup_action}")
    keep = args.keep if args.keep is not None else settings.backup_keep
    result = backup_database(settings.resolve_database_url(args.config), keep=keep)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"backup: {result.path}")
        print(f"size: {result.size_bytes} bytes")
        print(f"retained: {result.retained}")
    return 0


def command_config(args: argparse.Namespace, settings: Settings) -> int:
    if args.config_action == "init":
        target = args.config if args.config is not None else Path("config.json")
        if target.exists() and not args.force:
            raise ConfigError(f"refusing to overwrite {target}; pass --force")
        payload = Settings().model_dump(mode="json", exclude={"password", "username"})
        payload["username"] = None
        payload["password"] = None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        try:
            load_settings(target)
        except ValidationError as exc:
            raise ConfigError(f"wrote {target}, but it cannot be loaded: {exc}") from exc
        print(f"wrote {target}")
        return 0
    if args.config_action == "check":
        location = args.config if args.config is not None else "defaults"
        print(f"configuration is valid: {location}")
        return 0
    if args.config_action != "show":
        raise ConfigError(f"unknown config action: {args.config_action}")
    payload = settings.model_dump(mode="json", exclude={"password", "username"})
    payload["username"] = "***" if settings.username else None
    payload["password"] = "***" if settings.password else None
    resolved_db_url = settings.resolve_database_url(args.config)
    resolved_db_path = sqlite_path_from_url(resolved_db_url)
    payload["resolved_database_path"] = str(resolved_db_path) if resolved_db_path else None
    payload["resolved_database_url"] = redact_database_url(resolved_db_url)
    resolved_log_file = settings.resolve_log_file(args.config)
    payload["resolved_log_file"] = str(resolved_log_file) if resolved_log_file else None
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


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

    identity = commands.add_parser("identity", help="inspect and repair track identities")
    identity_commands = identity.add_subparsers(dest="identity_action", required=True)

    conflicts = identity_commands.add_parser(
        "conflicts", parents=[common], help="list duplicate tracks and ambiguous paths"
    )
    conflicts.add_argument("--json", action="store_true", help="print machine-readable JSON")

    relocate = identity_commands.add_parser(
        "relocate", parents=[common], help="rewrite path identities after a folder move"
    )
    relocate.add_argument("--old", required=True, help="old directory or drive prefix")
    relocate.add_argument("--new", required=True, help="new directory or drive prefix")
    relocate.add_argument("--dry-run", action="store_true", help="print the plan only")
    relocate.add_argument("--json", action="store_true", help="print machine-readable JSON")

    merge = identity_commands.add_parser(
        "merge", parents=[common], help="merge one track into another"
    )
    merge.add_argument("source", help="track id or exact file path")
    merge.add_argument("target", help="track id or exact file path")
    merge.add_argument("--dry-run", action="store_true", help="print the plan only")
    merge.add_argument("--json", action="store_true", help="print machine-readable JSON")

    backfill = identity_commands.add_parser(
        "backfill",
        parents=[common],
        help="link legacy tracks without path identities to verified local audio files",
    )
    backfill.add_argument(
        "--library-root",
        dest="library_roots",
        action="append",
        type=Path,
        default=None,
        help="local music folder to scan (repeatable; defaults to configured library_roots)",
    )
    backfill.add_argument("--dry-run", action="store_true", help="print the plan only")
    backfill.add_argument(
        "--strict",
        action="store_true",
        help="exit with code 1 when unreadable files or ambiguous tracks are skipped",
    )
    backfill.add_argument("--json", action="store_true", help="print machine-readable JSON")

    library = commands.add_parser("library", help="inspect the local music library")
    library_commands = library.add_subparsers(dest="library_action", required=True)
    check = library_commands.add_parser(
        "check",
        parents=[common],
        help="compare file tags with recorded metadata",
    )
    check.add_argument(
        "--limit", type=_positive_int, default=200, help="maximum number of paths to read"
    )
    check.add_argument("--all", action="store_true", help="check every known path")
    check.add_argument("--json", action="store_true", help="print machine-readable JSON")

    export = commands.add_parser(
        "export", parents=[common], help="export plays as a stable JSONL or JSON contract"
    )
    export.add_argument("--since", default=None, metavar="ISO", help="inclusive start, UTC")
    export.add_argument("--until", default=None, metavar="ISO", help="exclusive end, UTC")
    export.add_argument("--format", choices=["jsonl", "json"], default="jsonl")
    export.add_argument("--output", type=Path, default=None, help="write to a file")

    fingerprint = commands.add_parser("fingerprint", help="local Chromaprint fingerprints")
    fingerprint_commands = fingerprint.add_subparsers(dest="fingerprint_action", required=True)
    fp_scan = fingerprint_commands.add_parser(
        "scan", parents=[common], help="fingerprint local files in batches"
    )
    fp_scan.add_argument(
        "--limit", type=_positive_int, default=None, metavar="N", help="scan at most N tracks"
    )
    fp_scan.add_argument("--since", default=None, metavar="ISO", help="only tracks played since")
    fp_scan.add_argument(
        "--force", action="store_true", help="rescan even when the file is unchanged"
    )
    fp_scan.add_argument("--dry-run", action="store_true", help="report without reading files")
    fp_scan.add_argument("--strict", action="store_true", help="exit 1 when any file fails")
    fp_scan.add_argument("--json", action="store_true", help="print machine-readable JSON")

    fp_duplicates = fingerprint_commands.add_parser(
        "duplicates", parents=[common], help="list tracks with identical fingerprints"
    )
    fp_duplicates.add_argument(
        "--duration-tolerance",
        type=float,
        default=2.0,
        metavar="SECONDS",
        help="maximum duration spread inside a group",
    )
    fp_duplicates.add_argument("--json", action="store_true", help="print machine-readable JSON")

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
    db_check = database_commands.add_parser(
        "check", parents=[common], help="run integrity and foreign key checks"
    )
    db_check.add_argument("--json", action="store_true", help="print machine-readable JSON")

    backup = commands.add_parser("backup", help="database backups")
    backup_commands = backup.add_subparsers(dest="backup_action", required=True)
    backup_create = backup_commands.add_parser(
        "create", parents=[common], help="write a consistent SQLite backup"
    )
    backup_create.add_argument(
        "--keep", type=_positive_int, default=None, help="keep this many backups"
    )
    backup_create.add_argument("--json", action="store_true", help="print machine-readable JSON")

    config = commands.add_parser("config", help="configuration helpers")
    config_commands = config.add_subparsers(dest="config_action", required=True)
    config_commands.add_parser(
        "show", parents=[common], help="print the effective configuration, redacted"
    )
    config_init = config_commands.add_parser(
        "init", parents=[common], help="write a configuration file with defaults"
    )
    config_init.add_argument("--force", action="store_true", help="overwrite an existing file")
    config_commands.add_parser("check", parents=[common], help="validate the configuration")

    return parser


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
