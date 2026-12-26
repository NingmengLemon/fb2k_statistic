# fb2k-annual-report

Independent annual listening report generator for `fb2k-statistic` (foobar2000) and optional Salt Player (`app_database`) exports.

Reads all SQLite databases and local audio libraries strictly read-only, extracts embedded cover art and dominant color palettes, cleans folder-placeholder album names, and renders a self-contained offline HTML report plus a Markdown summary.

## Usage

Run directly from the repository root with `uv`:

```powershell
uv run --project packages/annual-report fb2k-annual-report `
  --year 2026 `
  --library-root "<path-to-music-library>" `
  --study-root "<path-to-study-library>"
```

Or run inside `packages/annual-report`:

```powershell
cd packages/annual-report
uv sync --all-groups
uv run fb2k-annual-report --year 2026 --library-root "<path-to-music-library>"
```

### Configuration

- `--fb2k-db`: path to `fb2k_playback_statistic.db` (auto-detected from repository root).
- `--salt-db`: optional path to Salt Player `app_database` (auto-detected under `backups/salt-music-*/`).
- `--library-root`: repeatable local audio library path for cover and tag lookup (falls back to `FB2K_REPORT_LIBRARY_ROOTS` or `library_roots` in `config.json`).
- `--study-root`: optional specialized work/study library root highlighted in its own section (or set `FB2K_REPORT_STUDY_ROOT`).
- `--output` / `--summary`: output file paths (default under gitignored `reports/`).

## Development

```powershell
cd packages/annual-report
uv sync --all-groups
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check
uv run pytest
```
