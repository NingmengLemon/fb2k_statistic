from __future__ import annotations

from fb2k_statistic.utils.urls import redact_url


def test_plain_url_is_unchanged() -> None:
    assert redact_url("http://127.0.0.1:8880/api") == "http://127.0.0.1:8880/api"


def test_userinfo_is_removed() -> None:
    assert redact_url("http://user:secret@host:1234/api?x=1") == "http://host:1234/api?x=1"


def test_username_only_is_removed() -> None:
    assert redact_url("http://user@host/api") == "http://host/api"


def test_ipv6_host_is_preserved() -> None:
    assert redact_url("http://user:secret@[::1]:8880/api") == "http://[::1]:8880/api"


def test_database_url_without_credentials_is_unchanged() -> None:
    assert (
        redact_url("sqlite:///C:/path/to/db.sqlite")
        == "sqlite:///C:/path/to/db.sqlite"
    )
