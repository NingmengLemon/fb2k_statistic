"""Tests for offline legacy path identity backfill."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.cli import main
from fb2k_statistic.db.models import Track, TrackIdentity
from fb2k_statistic.errors import MaintenanceError
from fb2k_statistic.library.backfill import backfill_path_identities
from fb2k_statistic.library.reader import FileTags
from fb2k_statistic.utils.identity import metadata_identity, normalize_path


class FakeTagReader:
    """In-memory tag reader for deterministic backfill tests."""

    def __init__(self, mapping: dict[Path, FileTags | None]) -> None:
        self._mapping = {path.resolve(): tags for path, tags in mapping.items()}

    @property
    def available(self) -> bool:
        return True

    def allowed(self, path: str | None) -> bool:
        return path is not None

    def read(self, path: str | None) -> FileTags | None:
        if path is None:
            return None
        return self._mapping.get(Path(path).resolve())

    async def read_async(self, path: str | None) -> FileTags | None:
        return self.read(path)


def test_backfill_matches_unique_and_album_disambiguated_tracks(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    root = tmp_path / "music"
    f_unique = root / "ArtistA - Unique.flac"
    f_dup1 = root / "AlbOne" / "01-Dup.flac"
    f_dup2 = root / "AlbTwo" / "01-Dup.flac"
    f_amb1 = root / "Copy1" / "Ambig.flac"
    f_amb2 = root / "Copy2" / "Ambig.flac"
    f_taken = root / "Taken.flac"
    f_contested = root / "Contested.flac"
    for p in (f_unique, f_dup1, f_dup2, f_amb1, f_amb2, f_taken, f_contested):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")

    reader = FakeTagReader(
        {
            f_unique: FileTags(str(f_unique), "Unique", ("ArtistA",), "UniqueAlb", 210.5),
            f_dup1: FileTags(str(f_dup1), "Dup", ("ArtistB",), "AlbOne", 180.0),
            f_dup2: FileTags(str(f_dup2), "Dup", ("ArtistB",), "AlbTwo", 185.0),
            f_amb1: FileTags(str(f_amb1), "Ambig", ("ArtistC",), "SameAlb", 190.0),
            f_amb2: FileTags(str(f_amb2), "Ambig", ("ArtistC",), "SameAlb", 190.0),
            f_taken: FileTags(str(f_taken), "Taken", ("ArtistD",), "TakenAlb", 150.0),
            f_contested: FileTags(str(f_contested), "Contested", ("ArtistE",), "AlbE", 160.0),
        }
    )

    with session_factory() as session:
        t_unique = Track(id="1" * 32, title="Unique", artists="ArtistA", album=None)
        t_dup = Track(id="2" * 32, title="Dup", artists="ArtistB", album="AlbTwo")
        t_amb = Track(id="3" * 32, title="Ambig", artists="ArtistC", album="SameAlb")
        t_unmatched = Track(id="4" * 32, title="Missing", artists="Nobody", album=None)
        t_owner = Track(id="5" * 32, title="Owner", artists="ArtistD", album="TakenAlb")
        t_duplicate_no_path = Track(id="6" * 32, title="Taken", artists="ArtistD", album="TakenAlb")
        # Two unlinked legacy tracks competing for the exact same file: both must be skipped
        t_contest_a = Track(id="7" * 32, title="Contested", artists="ArtistE", album="AlbE")
        t_contest_b = Track(id="8" * 32, title="Contested", artists="ArtistE", album="AlbE")
        session.add_all(
            [
                t_unique,
                t_dup,
                t_amb,
                t_unmatched,
                t_owner,
                t_duplicate_no_path,
                t_contest_a,
                t_contest_b,
            ]
        )
        session.flush()
        session.add(
            TrackIdentity(
                track_id=t_owner.id,
                kind="path",
                value=normalize_path(str(f_taken)),
            )
        )
        session.add(
            TrackIdentity(
                track_id=t_unique.id,
                kind="metadata",
                value=metadata_identity("Unique", ("ArtistA",)),
            )
        )
        session.commit()

    # Dry run does not mutate the database
    dry = backfill_path_identities(session_factory, roots=[root], dry_run=True, reader=reader)
    assert len(dry.matched) == 2
    assert len(dry.ambiguous) == 3  # t_amb + t_contest_a + t_contest_b
    assert dry.already_linked == 1
    assert dry.unmatched == 1
    with session_factory() as session:
        paths = session.scalars(select(TrackIdentity).where(TrackIdentity.kind == "path")).all()
        assert len(paths) == 1

    # Real run links both unambiguous matches and fills missing album/length
    real = backfill_path_identities(session_factory, roots=[root], dry_run=False, reader=reader)
    assert len(real.matched) == 2
    assert "identity backfill" in real.render()
    assert real.to_dict()["matched_count"] == 2

    with session_factory() as session:
        t1 = session.get(Track, "1" * 32)
        t2 = session.get(Track, "2" * 32)
        assert t1 is not None
        assert t1.album == "UniqueAlb"
        assert t1.length_seconds == pytest.approx(210.5)
        assert t2 is not None
        assert t2.length_seconds == pytest.approx(185.0)
        paths = {
            row.track_id: row.value
            for row in session.scalars(
                select(TrackIdentity).where(TrackIdentity.kind == "path")
            ).all()
        }
        assert paths["1" * 32] == normalize_path(str(f_unique))
        assert paths["2" * 32] == normalize_path(str(f_dup2))
        assert "3" * 32 not in paths
        assert "7" * 32 not in paths
        assert "8" * 32 not in paths


def test_backfill_requires_existing_root(
    tmp_path: Path, session_factory: sessionmaker[Session]
) -> None:
    with pytest.raises(MaintenanceError, match="at least one library root"):
        backfill_path_identities(session_factory, roots=[])

    with pytest.raises(MaintenanceError, match="not a directory"):
        backfill_path_identities(session_factory, roots=[tmp_path / "missing"])


def test_cli_identity_backfill_dry_run_and_strict(tmp_path: Path, capsys) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"database_url": "sqlite:///test.db"}),
        encoding="utf-8",
    )
    assert main(["db", "upgrade", "--config", str(cfg), "--log-level", "ERROR"]) == 0
    capsys.readouterr()

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    # Unreadable/corrupt audio file triggers strict mode exit 1
    (lib_dir / "broken.flac").write_bytes(b"not a valid flac")

    code = main(
        [
            "identity",
            "backfill",
            "--library-root",
            str(lib_dir),
            "--dry-run",
            "--json",
            "--config",
            str(cfg),
            "--log-level",
            "ERROR",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["files_unreadable"] == 1

    strict_code = main(
        [
            "identity",
            "backfill",
            "--library-root",
            str(lib_dir),
            "--dry-run",
            "--strict",
            "--config",
            str(cfg),
            "--log-level",
            "ERROR",
        ]
    )
    assert strict_code == 1
