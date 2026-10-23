from __future__ import annotations

from fb2k_statistic.domain import TrackMetadata
from fb2k_statistic.library.merge import merge_library_metadata
from fb2k_statistic.library.reader import FileTags


def observed(
    *,
    title: str = "Old title",
    artists: tuple[str, ...] = ("A",),
    album: str | None = "Old album",
    length: float | None = 100.0,
) -> TrackMetadata:
    return TrackMetadata(
        title=title,
        artists=artists,
        album=album,
        length_seconds=length,
        path="D:/Music/song.flac",
    )


def tags(
    *,
    title: str | None = "New title",
    artists: tuple[str, ...] = ("B",),
    album: str | None = "New album",
    length: float | None = 101.0,
) -> FileTags:
    return FileTags(
        path="D:/Music/song.flac",
        title=title,
        artists=artists,
        album=album,
        length_seconds=length,
    )


def test_file_values_win_and_mismatches_are_recorded() -> None:
    result = merge_library_metadata(observed(), tags(), delimiters=("/", ","))

    assert result.source == "file"
    assert result.metadata.title == "New title"
    assert result.metadata.artists == ("B",)
    assert result.metadata.album == "New album"
    assert result.metadata.length_seconds == 101.0
    assert result.mismatch == ("title", "artists", "album", "length")


def test_empty_file_fields_keep_the_observed_values() -> None:
    result = merge_library_metadata(
        observed(),
        tags(title=None, artists=(), album=None, length=None),
        delimiters=("/", ","),
    )

    assert result.source == "fb2k"
    assert result.metadata == observed()
    assert result.mismatch == ()


def test_file_artists_are_split_and_compared_as_sets() -> None:
    result = merge_library_metadata(
        observed(artists=("A", "B")),
        tags(title=None, artists=("A/B",), album=None, length=None),
        delimiters=("/", ","),
    )

    assert result.source == "file"
    assert result.metadata.artists == ("A", "B")
    assert result.mismatch == ()


def test_length_within_tolerance_is_not_a_mismatch() -> None:
    result = merge_library_metadata(
        observed(length=100.0),
        tags(title=None, artists=(), album=None, length=100.3),
        delimiters=("/", ","),
    )

    assert result.mismatch == ()
    assert result.metadata.length_seconds == 100.3


def test_title_falls_back_to_the_file_stem() -> None:
    result = merge_library_metadata(
        observed(title=""),
        tags(title=None, artists=(), album=None, length=None),
        delimiters=("/", ","),
    )

    assert result.metadata.title == "song"
    assert result.source == "fb2k"
