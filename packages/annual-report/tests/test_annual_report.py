"""Unit and integration tests for fb2k-annual-report."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

from fb2k_annual_report.analytics import (
    build_report_data,
    detect_salt_month_offset,
    merge_intervals_hours,
)
from fb2k_annual_report.cli import main as cli_main
from fb2k_annual_report.library import CoverVault, LibraryIndex, TagSnippet
from fb2k_annual_report.renderer import render_html_report, render_markdown_summary


def _make_fb2k_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE tracks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            artists TEXT NOT NULL DEFAULT '',
            album TEXT,
            length_seconds REAL
        );
        CREATE TABLE track_identities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            value TEXT NOT NULL
        );
        CREATE TABLE play_segments (
            id TEXT PRIMARY KEY,
            track_id TEXT NOT NULL,
            started_at TEXT NOT NULL,
            listened_seconds REAL NOT NULL,
            title_at_play TEXT,
            artists_at_play TEXT,
            album_at_play TEXT,
            length_at_play REAL,
            path_at_play TEXT,
            completion REAL,
            seeked INTEGER NOT NULL DEFAULT 0,
            end_reason TEXT NOT NULL DEFAULT 'switch'
        );
        """
    )
    conn.execute(
        "INSERT INTO tracks VALUES (?, ?, ?, ?, ?)",
        ("t1", "Remember", "CreatorA|CreatorB", "AlbumAlpha", 240.0),
    )
    conn.execute(
        "INSERT INTO tracks VALUES (?, ?, ?, ?, ?)",
        ("t2", "Vocaloid Song", "ProducerX|初音ミク", "AlbumBeta", 200.0),
    )
    conn.execute(
        "INSERT INTO tracks VALUES (?, ?, ?, ?, ?)",
        ("t3", "Focus Theme </script>", "StudyComposer", "StudyOST", 300.0),
    )
    # 2026 plays (UTC -> UTC+8)
    for i in range(20):
        ts = f"2026-03-{i + 1:02d} 12:00:00"
        conn.execute(
            "INSERT INTO play_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"s1_{i}",
                "t1",
                ts,
                240.0,
                "Remember",
                json.dumps(["CreatorA", "CreatorB"]),
                "AlbumAlpha",
                240.0,
                None,
                1.0,
                0,
                "switch",
            ),
        )
    for i in range(20):
        ts = f"2026-04-{i + 1:02d} 14:00:00"
        conn.execute(
            "INSERT INTO play_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"s2_{i}", "t2", ts, 200.0, None, None, None, None, None, 0.95, 0, "switch"),
        )
    conn.execute(
        "INSERT INTO play_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "s3_0",
            "t3",
            "2026-05-01 10:00:00",
            300.0,
            None,
            None,
            None,
            None,
            None,
            1.0,
            0,
            "switch",
        ),
    )
    # Zero-second anomaly should be ignored
    conn.execute(
        "INSERT INTO play_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("s_zero", "t1", "2026-05-02 10:00:00", 0.0, None, None, None, None, None, 0.0, 0, "pause"),
    )
    conn.commit()
    conn.close()


def _make_salt_db(path: Path, *, zero_based: bool = True) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE Song (
            id TEXT PRIMARY KEY,
            title TEXT,
            artist TEXT,
            album TEXT,
            path TEXT,
            duration INTEGER,
            dateAdded INTEGER
        );
        CREATE TABLE Listening (
            id TEXT PRIMARY KEY,
            year INTEGER,
            month INTEGER,
            day INTEGER,
            hour INTEGER,
            minute INTEGER,
            songId TEXT,
            duration INTEGER
        );
        CREATE TABLE Playlist (
            id TEXT PRIMARY KEY,
            "order" INTEGER,
            name TEXT,
            count INTEGER
        );
        CREATE TABLE SongPlaylist (
            songId TEXT,
            playlistId TEXT
        );
        """
    )
    tz8 = timezone(timedelta(hours=8))
    added_ms = int(datetime(2026, 2, 5, 10, 0, tzinfo=tz8).timestamp() * 1000)
    conn.execute(
        "INSERT INTO Song VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "ss1",
            "Loose Single",
            "SoloArtist",
            "MusicLib",
            "content://tree/primary%3AMusicLib/document/primary%3AMusicLib%2FSoloArtist%20-%20Loose%20Single.m4a",
            180000,
            added_ms,
        ),
    )
    conn.execute(
        "INSERT INTO Song VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "ss2",
            "Remember",
            "CreatorA/CreatorB",
            "AlbumAlpha",
            "/storage/emulated/0/MusicLib/AlbumAlpha/001-Remember.m4a",
            240000,
            added_ms,
        ),
    )
    conn.execute("INSERT INTO Playlist VALUES ('p1', 0, 'Night', 2)")
    conn.execute("INSERT INTO SongPlaylist VALUES ('ss1', 'p1')")
    conn.execute("INSERT INTO SongPlaylist VALUES ('ss2', 'p1')")

    m_feb = 1 if zero_based else 2
    m_dec = 11 if zero_based else 12
    conn.execute(
        "INSERT INTO Listening VALUES ('l1', 2026, ?, 6, 22, 0, 'ss1', 180000)",
        (m_feb,),
    )
    # Overlapping time with fb2k play on 2026-03-01 20:00 UTC+8
    m_mar = 2 if zero_based else 3
    conn.execute(
        "INSERT INTO Listening VALUES ('l2', 2026, ?, 1, 20, 0, 'ss2', 240000)",
        (m_mar,),
    )
    conn.execute(
        "INSERT INTO Listening VALUES ('l3', 2026, ?, 20, 23, 30, 'ss2', 240000)",
        (m_dec,),
    )
    conn.commit()
    conn.close()


def _write_cover_png(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (64, 64), color=color)
    img.save(path, format="PNG")


def test_detect_salt_month_offset(tmp_path: Path) -> None:
    db_zero = tmp_path / "salt_zero.db"
    _make_salt_db(db_zero, zero_based=True)
    conn0 = sqlite3.connect(db_zero)
    assert detect_salt_month_offset(conn0) == 1
    conn0.close()

    db_one = tmp_path / "salt_one.db"
    _make_salt_db(db_one, zero_based=False)
    conn1 = sqlite3.connect(db_one)
    assert detect_salt_month_offset(conn1) == 0
    conn1.close()


def test_resolve_by_title_prevents_same_title_cross_artist_mismatch(tmp_path: Path) -> None:
    music = tmp_path / "music"
    (music / "OtherArtist - Remember.flac").parent.mkdir(parents=True, exist_ok=True)
    p_other = music / "OtherArtist - Remember.flac"
    p_other.write_bytes(b"")
    p_alpha = music / "AlbumAlpha" / "001-Remember.flac"
    p_alpha.parent.mkdir(parents=True, exist_ok=True)
    p_alpha.write_bytes(b"")

    lib = LibraryIndex([music])
    lib._tag_cache[p_other] = TagSnippet(title="Remember", artist="OtherArtist", album="Remember")
    lib._tag_cache[p_alpha] = TagSnippet(title="Remember", artist="CreatorA", album="AlbumAlpha")

    # Matching AlbumAlpha + CreatorA must select 001-Remember.flac, not OtherArtist
    assert lib.resolve_by_title("Remember", ("CreatorA", "CreatorB"), "AlbumAlpha") == p_alpha
    # Unrelated artist and album must never fall back blindly to OtherArtist
    assert lib.resolve_by_title("Remember", ("UnrelatedSinger",), "OtherAlbum") is None


def test_cover_vault_folder_fallback_and_dedup(tmp_path: Path) -> None:
    music = tmp_path / "music"
    alb_dir = music / "AlbumAlpha"
    f1 = alb_dir / "001-Remember.flac"
    f2 = alb_dir / "002-Second.flac"
    alb_dir.mkdir(parents=True, exist_ok=True)
    f1.write_bytes(b"")
    f2.write_bytes(b"")
    _write_cover_png(alb_dir / "cover.png", (190, 80, 95))

    lib = LibraryIndex([music])
    vault = CoverVault(lib)
    cid1 = vault.get_cover_id(f1, allow_sibling_fallback=True)
    cid2 = vault.get_cover_id(f2, allow_sibling_fallback=True)
    assert cid1 is not None
    assert cid1 == cid2
    assert len(vault.entries) == 1
    assert str(vault.entries[cid1]["uri"]).startswith("data:image/webp;base64,")


def test_merge_intervals_hours() -> None:
    assert merge_intervals_hours([(0.0, 3600.0), (1800.0, 5400.0), (7200.0, 10800.0)]) == 2.5


def test_end_to_end_build_render_and_cli(tmp_path: Path) -> None:
    fb_db = tmp_path / "fb2k.db"
    salt_db = tmp_path / "salt.db"
    music = tmp_path / "music"
    study = tmp_path / "study"

    _make_fb2k_db(fb_db)
    _make_salt_db(salt_db, zero_based=True)

    # Create dummy audio files, folder covers, and bilingual sidecar LRC
    alb_dir = music / "AlbumAlpha"
    alb_dir.mkdir(parents=True, exist_ok=True)
    (alb_dir / "001-Remember.flac").write_bytes(b"")
    (alb_dir / "001-Remember.lrc").write_text(
        "\n".join(
            [
                "[00:00.000]作词 : LyricistOne",
                "[00:01.000]作曲 : ComposerOne",
                "[00:15.000]夜空の星に願いを込めて",
                "[00:15.000]向着夜空的繁星许下心愿",
                "[00:21.000]雨上がりの世界が光る",
                "[00:21.000]雨过天晴的世界闪耀着光",
                "[00:27.000]未来へ続く歌を歌おう",
                "[00:27.000]唱起通往未来的歌吧",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    _write_cover_png(alb_dir / "cover.png", (210, 120, 90))

    study_dir = study / "StudyOST"
    study_dir.mkdir(parents=True, exist_ok=True)
    (study_dir / "StudyComposer - Focus Theme.flac").write_bytes(b"")
    _write_cover_png(study_dir / "cover.png", (60, 120, 180))

    data = build_report_data(
        year=2026,
        fb2k_db=fb_db,
        salt_db=salt_db,
        library_roots=[music],
        study_root=study,
    )

    # MusicLib placeholder must never appear in top_albums
    album_names = [a["album"] for a in data["top_albums"]]
    assert "MusicLib" not in album_names
    assert data["meta"]["cleaned_placeholder_albums"].get("MusicLib", 0) >= 1

    # Creator collaboration network excludes virtual singers (初音ミク)
    creator_links = data["artist_network"]["creators"]["links"]
    assert any(
        {link["source_name"], link["target_name"]} == {"CreatorA", "CreatorB"}
        for link in creator_links
    )
    assert all(
        "初音ミク" not in (link["source_name"], link["target_name"]) for link in creator_links
    )

    # All-artists network still contains explicit vocaloid collaboration
    all_links = data["artist_network"]["all"]["links"]
    assert any("初音ミク" in (link["source_name"], link["target_name"]) for link in all_links)

    # Lyrics analytics powered by lemony-lrc-parser
    lyr = data["lyrics"]
    assert lyr["available"] is True
    assert lyr["tracks_with_lrc"] == 1
    assert lyr["bilingual_tracks"] == 1
    assert lyr["top_lyricists"][0]["name"] == "LyricistOne"
    assert lyr["top_composers"][0]["name"] == "ComposerOne"
    assert any(
        p["title"] == "Remember" and p["excerpt"][0]["translation"] for p in lyr["postcards"]
    )
    assert any(m["word"] == "雨" for m in lyr["motif_cloud"])

    # Time union deduplicates the simultaneous 240s play
    assert data["overview"]["union_hours"] < data["overview"]["cumulative_hours"]
    assert data["extremes"]["busiest_day"]["hours"] <= 24.0

    # HTML rendering uses package template resources and escapes </script>
    html = render_html_report(data)
    assert "__YEAR__" not in html
    assert "__STYLE__" not in html
    assert "__SCRIPT__" not in html
    assert "__DATA_JSON__" not in html
    assert "Focus Theme <\\/script>" in html
    m_data = re.search(
        r'<script id="report-data" type="application/json">(.*?)</script>', html, re.S
    )
    assert m_data is not None
    parsed = json.loads(m_data.group(1).replace("<\\/", "</"))
    assert parsed["overview"]["year"] == 2026

    md = render_markdown_summary(data)
    assert "2026 年度听歌档案摘要" in md

    # CLI smoke test
    out_html = tmp_path / "out" / "report.html"
    out_md = tmp_path / "out" / "summary.md"
    rc = cli_main(
        [
            "--year",
            "2026",
            "--fb2k-db",
            str(fb_db),
            "--salt-db",
            str(salt_db),
            "--library-root",
            str(music),
            "--study-root",
            str(study),
            "--output",
            str(out_html),
            "--summary",
            str(out_md),
        ]
    )
    assert rc == 0
    assert out_html.is_file()
    assert out_md.is_file()


def test_lrc_combined_credits_and_shift_jis_decoding(tmp_path: Path) -> None:
    from fb2k_annual_report.lyrics import parse_lrc_file

    # Combined role header with fullwidth colon must credit both roles accurately
    combined = tmp_path / "combined.lrc"
    combined.write_text(
        "[00:00.000]作词/作曲\uff1aDualAuthor\n"
        "[00:01.000]Lyrics/Music: EnAuthor\n"
        "[00:10.000]雨の夜に歌う\n"
        "[00:15.000]星が光る世界\n",
        encoding="utf-8",
    )
    info = parse_lrc_file(combined)
    assert info is not None
    assert "DualAuthor" in info.lyricists
    assert "DualAuthor" in info.composers
    assert "EnAuthor" in info.lyricists
    assert "EnAuthor" in info.composers

    # Shift-JIS Japanese LRC must decode as Japanese, never GB18030 Hanzi mojibake
    sjis = tmp_path / "sjis.lrc"
    sjis.write_bytes(
        (
            "[00:10.00]夜空の星に願いを込めて\n"
            "[00:15.00]雨上がりの世界が光るよ\n"
            "[00:20.00]未来へ続く歌をずっと歌おう\n"
        ).encode("shift_jis")
    )
    sjis_info = parse_lrc_file(sjis)
    assert sjis_info is not None
    assert sjis_info.language == "ja"
    assert "夜空の星に願いを込めて" in sjis_info.excerpt[0]["text"]
