from __future__ import annotations

import logging
import struct
import time
from pathlib import Path

import pytest

pytest.importorskip("tinytag")

from fb2k_statistic.library import reader as reader_module
from fb2k_statistic.library.reader import LibraryReader, _artist_values


def write_id3(
    path: Path,
    *,
    title: str | None = "Song",
    artist: str | None = "Artist",
    album: str | None = "Album",
) -> None:
    def frame(frame_id: bytes, text: str) -> bytes:
        payload = b"\x03" + text.encode("utf-8")
        return frame_id + struct.pack(">I", len(payload)) + b"\x00\x00" + payload

    frames = b""
    if title is not None:
        frames += frame(b"TIT2", title)
    if artist is not None:
        frames += frame(b"TPE1", artist)
    if album is not None:
        frames += frame(b"TALB", album)
    size = len(frames)
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    path.write_bytes(b"ID3\x03\x00\x00" + syncsafe + frames + b"\x00" * 256)


def test_reads_id3_tags(tmp_path: Path) -> None:
    path = tmp_path / "song.mp3"
    write_id3(path)

    tags = LibraryReader().read(str(path))

    assert tags is not None
    assert tags.title == "Song"
    assert tags.artists == ("Artist",)
    assert tags.album == "Album"
    assert tags.length_seconds is None


def test_missing_and_unsupported_files_return_none(tmp_path: Path) -> None:
    reader = LibraryReader()
    assert reader.read(str(tmp_path / "missing.mp3")) is None

    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"not an audio file")
    assert reader.read(str(broken)) is None
    assert reader.read(None) is None
    assert reader.read("https://example.com/stream.mp3") is None


def test_cache_avoids_a_second_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "song.mp3"
    write_id3(path)
    reader = LibraryReader()
    first = reader.read(str(path))

    calls: list[Path] = []

    def counted(candidate: Path):
        calls.append(candidate)
        return first

    monkeypatch.setattr(reader, "_read_uncached", counted)
    second = reader.read(str(path))

    assert second == first
    assert calls == []


def test_file_change_invalidates_the_cache(tmp_path: Path) -> None:
    path = tmp_path / "song.mp3"
    write_id3(path, title="Short")
    reader = LibraryReader()
    first = reader.read(str(path))
    assert first is not None
    assert first.title == "Short"

    write_id3(path, title="A much longer title")
    tags = reader.read(str(path))

    assert tags is not None
    assert tags.title == "A much longer title"


def test_roots_restrict_reads(tmp_path: Path) -> None:
    root = tmp_path / "music"
    root.mkdir()
    inside = root / "inside.mp3"
    outside = tmp_path / "outside.mp3"
    write_id3(inside)
    write_id3(outside)
    reader = LibraryReader(roots=(str(root),))

    assert reader.allowed(str(inside))
    assert not reader.allowed(str(outside))
    assert reader.read(str(inside)) is not None
    assert reader.read(str(outside)) is None


def test_missing_tinytag_disables_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader_module, "TinyTag", None)
    reader = LibraryReader()

    assert reader.available is False
    assert reader.read("C:/Music/song.mp3") is None


def test_multi_value_artists_are_merged() -> None:
    class Tag:
        def __init__(self) -> None:
            self.artist = "First"
            self.other = {"artist": ["Second", "Third"], "artists": ["Fourth"]}

    assert _artist_values(Tag()) == ("First", "Second", "Third", "Fourth")


async def test_read_async_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "song.mp3"
    write_id3(path)
    reader = LibraryReader(timeout=0.01)

    def slow(_: Path):
        time.sleep(0.1)
        return None

    monkeypatch.setattr(reader, "_read_uncached", slow)

    assert await reader.read_async(str(path)) is None


def test_missing_file_logs_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        assert LibraryReader().read(str(tmp_path / "missing.mp3")) is None

    assert "cannot access library file" in caplog.text
