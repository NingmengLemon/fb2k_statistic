"""Shared test fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine

from fb2k_statistic.db.engine import create_db_engine, create_session_factory
from fb2k_statistic.db.migrations import upgrade_schema


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture
def database_url(db_path: Path) -> str:
    return f"sqlite:///{db_path}"


@pytest.fixture
def engine(db_path: Path) -> Iterator[Engine]:
    created = create_db_engine(f"sqlite:///{db_path}")
    upgrade_schema(created)
    yield created
    created.dispose()


@pytest.fixture
def session_factory(engine: Engine):
    return create_session_factory(engine)
