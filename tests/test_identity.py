from __future__ import annotations

from fb2k_statistic.domain import TrackMetadata
from fb2k_statistic.utils.identity import (
    metadata_identity,
    normalize_path,
    normalize_text,
)


def test_normalize_text_folds_case_width_and_space() -> None:
    assert normalize_text("  ＡＢＣ   Song ") == "abc song"  # noqa: RUF001


def test_normalize_path_folds_separator_and_case() -> None:
    assert normalize_path(r"D:\Music\Album\Track.FLAC") == "d:/music/album/track.flac"


def test_metadata_identity_is_order_insensitive() -> None:
    first = metadata_identity("Song", ["A", "B"])
    second = metadata_identity("song", ["b", "a"])
    assert first == second


def test_metadata_identity_distinguishes_titles() -> None:
    assert metadata_identity("Song", ["A"]) != metadata_identity("Other", ["A"])


def test_play_key_prefers_path() -> None:
    metadata = TrackMetadata(title="Song", artists=("A",), path=r"D:\Music\a.flac")
    assert metadata.play_key.kind == "path"
    keys = metadata.identity_keys()
    assert {key.kind for key in keys} == {"metadata", "path"}


def test_play_key_falls_back_to_metadata() -> None:
    metadata = TrackMetadata(title="Song", artists=("A",))
    assert metadata.play_key.kind == "metadata"
    assert len(metadata.identity_keys()) == 1


def test_path_and_metadata_keys_never_collide() -> None:
    metadata = TrackMetadata(title="Song", artists=("A",), path="D:/Music/a.flac")
    keys = metadata.identity_keys()
    assert keys[0] != keys[1]
