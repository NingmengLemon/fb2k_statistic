"""A scripted beefweb server for end-to-end tests.

Mirrors the real plugin's wire format: ``/api/player`` returns the current
state, ``/api/query/updates`` is a ``text/event-stream`` whose events are
``data: {"player": ...}``, and the stream pushes the current state as soon as
the client connects.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import time
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

COLUMNS = ("%path%", "%title%", "%artist%", "%album%", "%length_seconds_fp%")


def player_payload(
    *,
    state: str = "playing",
    title: str = "Song",
    path: str = "D:/Music/song.flac",
    artist: str = "A",
    album: str | None = "Album",
    position: float = 0.0,
    duration: float = 200.0,
    length: float | None = None,
) -> dict[str, Any]:
    """Build a player response in beefweb's format."""
    columns = [
        path,
        title,
        artist,
        album if album else "?",
        f"{duration if length is None else length:.7f}",
    ]
    return {
        "player": {
            "playbackState": state,
            "activeItem": {
                "index": 0,
                "position": position,
                "duration": duration,
                "playlistId": "default",
                "playlistIndex": 0,
                "columns": columns,
            },
            "info": {
                "name": "foobar2000",
                "title": "foobar2000",
                "version": "2.24",
                "pluginVersion": "0.10.0",
            },
            "volume": {"type": "db", "min": -100.0, "max": 0.0, "value": -10.0, "isMuted": False},
        }
    }


class FakeBeefweb:
    """A tiny aiohttp server that can push player updates on demand."""

    def __init__(self, *, username: str | None = None, password: str | None = None) -> None:
        self.player = player_payload(state="stopped")
        self.connections: list[float] = []
        self.requests: list[str] = []
        self._queues: list[asyncio.Queue[str | None]] = []
        self._server: TestServer | None = None
        self._authorization: str | None = None
        if username and password:
            token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
            self._authorization = f"Basic {token}"

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("server is not running")
        return str(self._server.make_url("/api"))

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/api/player", self._handle_player)
        app.router.add_get("/api/query/updates", self._handle_updates)
        self._server = TestServer(app, host="127.0.0.1")
        await self._server.start_server()

    async def close(self) -> None:
        await self.close_streams()
        if self._server is not None:
            await self._server.close()
            self._server = None

    async def __aenter__(self) -> FakeBeefweb:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def push(self, payload: dict[str, Any] | None = None) -> None:
        """Broadcast a player state to every connected stream."""
        if payload is not None:
            self.player = payload
        text = json.dumps(self.player)
        for queue in list(self._queues):
            await queue.put(text)

    async def close_streams(self) -> None:
        """Drop every open event stream, forcing the collector to reconnect."""
        for queue in list(self._queues):
            await queue.put(None)

    async def wait_connected(self, *, count: int = 1, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while len(self.connections) < count:
            if time.monotonic() > deadline:
                raise TimeoutError(f"expected {count} connection(s), got {len(self.connections)}")
            await asyncio.sleep(0.01)

    def _authorized(self, request: web.Request) -> bool:
        if self._authorization is None:
            return True
        return request.headers.get("Authorization") == self._authorization

    async def _handle_player(self, request: web.Request) -> web.StreamResponse:
        self.requests.append("player")
        if not self._authorized(request):
            return web.Response(status=401)
        return web.json_response(self.player)

    async def _handle_updates(self, request: web.Request) -> web.StreamResponse:
        if not self._authorized(request):
            return web.Response(status=401)
        self.connections.append(time.monotonic())
        response = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"},
        )
        await response.prepare(request)
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._queues.append(queue)
        try:
            await response.write(self._event(self.player))
            while True:
                item = await queue.get()
                if item is None:
                    break
                await response.write(self._event(item))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            if queue in self._queues:
                self._queues.remove(queue)
        with contextlib.suppress(ConnectionResetError, asyncio.CancelledError):
            await response.write_eof()
        return response

    @staticmethod
    def _event(payload: str | dict[str, Any]) -> bytes:
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return f"data: {data}\n\n".encode()
