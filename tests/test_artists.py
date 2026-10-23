from __future__ import annotations

from fb2k_statistic.utils.artists import split_artists

DELIMITERS = ["/", ","]


def test_splits_on_slash() -> None:
    assert split_artists("40mP/164/初音ミク", DELIMITERS) == ["40mP", "164", "初音ミク"]


def test_falls_back_to_comma() -> None:
    assert split_artists("A, B", DELIMITERS) == ["A", "B"]


def test_keeps_preserved_name_whole() -> None:
    assert split_artists("Leo/need/初音ミク", DELIMITERS, ["Leo/need"]) == [
        "Leo/need",
        "初音ミク",
    ]


def test_preserved_match_is_case_insensitive() -> None:
    assert split_artists("leo/NEED/foo", DELIMITERS, ["Leo/need"]) == ["Leo/need", "foo"]


def test_no_delimiter_returns_single_value() -> None:
    assert split_artists("Solo Artist", DELIMITERS) == ["Solo Artist"]


def test_trailing_delimiter_does_not_create_empty_value() -> None:
    assert split_artists("A/", DELIMITERS) == ["A"]


def test_multi_value_input_is_used_as_is() -> None:
    assert split_artists(["A", " B ", "A"], DELIMITERS) == ["A", "B"]


def test_empty_inputs() -> None:
    assert split_artists(None, DELIMITERS) == []
    assert split_artists("", DELIMITERS) == []
    assert split_artists("   ", DELIMITERS) == []


def test_whitespace_is_stripped() -> None:
    assert split_artists(" A / B ", DELIMITERS) == ["A", "B"]
