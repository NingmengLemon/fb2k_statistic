"""CLI entry point for fb2k-annual-report."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from .analytics import build_report_data
from .renderer import write_reports


def _find_repo_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "fb2k_playback_statistic.db").is_file() or (
            (candidate / "pyproject.toml").is_file()
            and (candidate / "src" / "fb2k_statistic").is_dir()
        ):
            return candidate
    return start


def _default_salt_db(base_dir: Path) -> Path | None:
    candidates = sorted(
        base_dir.glob("backups/salt-music-*/work/app_database"),
        reverse=True,
    )
    if not candidates:
        candidates = sorted(
            base_dir.glob("backups/salt-music-*/app_database"),
            reverse=True,
        )
    return candidates[0] if candidates else None


def _env_paths(name: str) -> list[Path]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return []
    return [Path(p.strip()) for p in raw.split(os.pathsep) if p.strip()]


def _config_library_roots(config_path: Path | None) -> list[Path]:
    if not config_path or not config_path.is_file():
        return []
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        roots = data.get("library_roots")
        if isinstance(roots, list):
            return [Path(str(item)) for item in roots if isinstance(item, str) and item.strip()]
    except Exception:
        return []
    return []


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    base_dir = _find_repo_root(Path.cwd().resolve())
    parser = argparse.ArgumentParser(
        prog="fb2k-annual-report",
        description="Build an interactive personal annual listening report with embedded covers.",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=datetime.now().year,
        help="Target report year (default: current year)",
    )
    parser.add_argument(
        "--fb2k-db",
        type=Path,
        default=base_dir / "fb2k_playback_statistic.db",
        help="Path to foobar2000 statistics SQLite database",
    )
    parser.add_argument(
        "--salt-db",
        type=Path,
        default=_default_salt_db(base_dir),
        help="Optional path to Salt Player app_database SQLite file",
    )
    parser.add_argument(
        "--library-root",
        dest="library_roots",
        action="append",
        type=Path,
        default=None,
        help=(
            "Read-only local music library root for cover/tag lookup (repeatable; "
            "falls back to FB2K_REPORT_LIBRARY_ROOTS env var or config.json library_roots)"
        ),
    )
    parser.add_argument(
        "--study-root",
        type=Path,
        default=Path(os.environ["FB2K_REPORT_STUDY_ROOT"])
        if os.environ.get("FB2K_REPORT_STUDY_ROOT")
        else None,
        help=(
            "Optional secondary read-only work/study library root highlighted in the report "
            "(also configurable via FB2K_REPORT_STUDY_ROOT)"
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=base_dir / "config.json",
        help="Optional fb2k-statistic config.json for preserved_artists and library_roots",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output HTML path (default: reports/annual-report-<year>.html)",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="Output Markdown summary path (default: reports/annual-report-<year>-summary.md)",
    )
    parser.add_argument(
        "--no-summary",
        action="store_true",
        help="Skip writing the companion Markdown summary file",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    base_dir = _find_repo_root(Path.cwd().resolve())
    html_out = args.output or (base_dir / "reports" / f"annual-report-{args.year}.html")
    md_out = (
        None
        if args.no_summary
        else (args.summary or (base_dir / "reports" / f"annual-report-{args.year}-summary.md"))
    )

    if not args.fb2k_db.is_file():
        print(f"Error: foobar2000 database not found: {args.fb2k_db}", file=sys.stderr)
        return 1

    config_path = args.config if (args.config and args.config.is_file()) else None
    roots: list[Path] = []
    if args.library_roots:
        roots.extend(args.library_roots)
    else:
        env_roots = _env_paths("FB2K_REPORT_LIBRARY_ROOTS")
        if env_roots:
            roots.extend(env_roots)
        else:
            roots.extend(_config_library_roots(config_path))

    study_root = args.study_root if (args.study_root and args.study_root.exists()) else None
    existing_roots = [r for r in roots if r.exists() and r.is_dir()]

    t0 = time.perf_counter()
    data = build_report_data(
        year=args.year,
        fb2k_db=args.fb2k_db,
        salt_db=args.salt_db if (args.salt_db and args.salt_db.is_file()) else None,
        library_roots=existing_roots,
        study_root=study_root,
        config_path=config_path,
    )
    write_reports(data, html_out, md_out)
    elapsed = time.perf_counter() - t0

    meta = data["meta"]
    ov = data["overview"]
    size_mb = html_out.stat().st_size / (1024 * 1024)
    summary_part = f" and {md_out}" if md_out else ""
    print(f"Generated {html_out} ({size_mb:.2f} MB){summary_part} in {elapsed:.2f}s")
    print(
        f"  Window: {ov['window_start']}..{ov['window_end']} | "
        f"Union: {ov['union_hours']}h (Cumulative: {ov['cumulative_hours']}h) | "
        f"Active: {ov['active_days']}/{ov['window_days']} days (Streak: {ov['longest_streak']}d)"
    )
    print(
        f"  Covers: {meta['covers_unique_embedded']} unique embedded "
        f"({meta['covers_files_hit']}/{meta['covers_files_tried']} files hit)"
    )
    if meta["cleaned_placeholder_albums"]:
        print(f"  Cleaned placeholder albums: {meta['cleaned_placeholder_albums']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
