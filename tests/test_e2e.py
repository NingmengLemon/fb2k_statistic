from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import CollectorService
from fb2k_statistic.config import Settings
from fb2k_statistic.db.models import PlaySegment
from fb2k_statistic.heartbeat import read_heartbeat
from tests.fake_beefweb import FakeBeefweb, player_payload


@pytest.fixture
async def fake() -> AsyncIterator[FakeBeefweb]:
    async with FakeBeefweb() as server:
        yield server


def make_settings(*, retry_interval: float = 0.05) -> Settings:
    return Settings(
        api_root="http://127.0.0.1:1/api",
        database_url="sqlite:///unused.db",
        retry_interval=retry_interval,
        max_retry_interval=1.0,
        request_timeout=2.0,
        checkpoint_interval=1.0,
        heartbeat_interval=1.0,
    )


def start_service(
    fake: FakeBeefweb,
    session_factory: sessionmaker[Session],
    *,
    stop_file: Path,
    heartbeat_path: Path | None = None,
    retry_interval: float = 0.05,
) -> asyncio.Task[None]:
    service = CollectorService(
        make_settings(retry_interval=retry_interval),
        session_factory,
        BeefwebClient(fake.base_url, request_timeout=2.0),
        stop_file=stop_file,
        stop_poll_interval=0.01,
        heartbeat_path=heartbeat_path,
        install_signal_handlers=False,
    )
    return asyncio.create_task(service.run())


async def wait_for_segments(
    session_factory: sessionmaker[Session], expected: int, *, timeout: float = 3.0
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        with session_factory() as session:
            found = int(session.scalar(select(func.count()).select_from(PlaySegment)) or 0)
        if found >= expected:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"expected {expected} segment(s), found {found}")
        await asyncio.sleep(0.01)


async def stop_service(task: asyncio.Task[None], stop_file: Path) -> None:
    stop_file.touch()
    await asyncio.wait_for(task, timeout=3.0)


async def test_play_and_pause_are_recorded(
    fake: FakeBeefweb, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    stop_file = tmp_path / "db.stop"
    heartbeat_path = tmp_path / "db.heartbeat"
    task = start_service(fake, session_factory, stop_file=stop_file, heartbeat_path=heartbeat_path)
    try:
        await fake.wait_connected()
        await fake.push(player_payload(title="Song", path="D:/Music/song.flac"))
        await asyncio.sleep(0.1)
        await fake.push(
            player_payload(state="paused", title="Song", path="D:/Music/song.flac", position=0.1)
        )
        await wait_for_segments(session_factory, 1)
    finally:
        await stop_service(task, stop_file)

    with session_factory() as session:
        segment = session.scalar(select(PlaySegment))
        assert segment is not None
        assert segment.end_reason == "pause"
        assert segment.title_at_play == "Song"
        assert segment.listened_seconds > 0
    heartbeat = read_heartbeat(heartbeat_path)
    assert heartbeat is not None
    assert heartbeat.state == "stopped"


async def test_switch_closes_the_previous_segment(
    fake: FakeBeefweb, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    stop_file = tmp_path / "db.stop"
    task = start_service(fake, session_factory, stop_file=stop_file)
    try:
        await fake.wait_connected()
        await fake.push(player_payload(title="A", path="D:/Music/a.flac"))
        await asyncio.sleep(0.05)
        await fake.push(player_payload(title="B", path="D:/Music/b.flac"))
        await asyncio.sleep(0.05)
        await fake.push(
            player_payload(state="paused", title="B", path="D:/Music/b.flac", position=0.05)
        )
        await wait_for_segments(session_factory, 2)
    finally:
        await stop_service(task, stop_file)

    with session_factory() as session:
        reasons = {
            segment.title_at_play: segment.end_reason
            for segment in session.scalars(select(PlaySegment))
        }
    assert reasons == {"A": "switch", "B": "pause"}


async def test_disconnect_reconnects_and_keeps_recording(
    fake: FakeBeefweb, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    stop_file = tmp_path / "db.stop"
    task = start_service(fake, session_factory, stop_file=stop_file, retry_interval=0.05)
    try:
        await fake.wait_connected()
        await fake.push(player_payload(title="A", path="D:/Music/a.flac"))
        await asyncio.sleep(0.05)

        fake.player = player_payload(state="stopped")
        await fake.close_streams()
        await wait_for_segments(session_factory, 1)
        await fake.wait_connected(count=2)
        gap = fake.connections[1] - fake.connections[0]
        assert gap >= 0.04

        await fake.push(player_payload(title="B", path="D:/Music/b.flac"))
        await asyncio.sleep(0.05)
        await fake.push(
            player_payload(state="paused", title="B", path="D:/Music/b.flac", position=0.05)
        )
        await wait_for_segments(session_factory, 2)
    finally:
        await stop_service(task, stop_file)

    with session_factory() as session:
        reasons = {
            segment.title_at_play: segment.end_reason
            for segment in session.scalars(select(PlaySegment))
        }
    assert reasons == {"A": "disconnect", "B": "pause"}


async def test_stop_file_flushes_the_open_segment(
    fake: FakeBeefweb, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    stop_file = tmp_path / "db.stop"
    heartbeat_path = tmp_path / "db.heartbeat"
    task = start_service(fake, session_factory, stop_file=stop_file, heartbeat_path=heartbeat_path)
    await fake.wait_connected()
    await fake.push(player_payload(title="Song", path="D:/Music/song.flac"))
    await asyncio.sleep(0.1)

    await stop_service(task, stop_file)

    with session_factory() as session:
        segment = session.scalar(select(PlaySegment))
        assert segment is not None
        assert segment.end_reason == "shutdown"
        assert segment.listened_seconds > 0
    heartbeat = read_heartbeat(heartbeat_path)
    assert heartbeat is not None
    assert heartbeat.state == "stopped"
