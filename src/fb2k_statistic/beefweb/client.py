"""Async client for the beefweb player API."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator, Sequence

import aiohttp

from fb2k_statistic.beefweb.sse import iter_sse_events
from fb2k_statistic.errors import BeefwebAuthError, BeefwebError
from fb2k_statistic.models import PlayerState, QueryResponse

logger = logging.getLogger(__name__)


class BeefwebClient:
    """Thin wrapper around the beefweb HTTP and SSE endpoints."""

    def __init__(
        self,
        base_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        request_timeout: float = 10.0,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._request_timeout_seconds = request_timeout
        self._request_timeout = aiohttp.ClientTimeout(total=request_timeout)
        self._session = session
        self._owns_session = session is None
        self._headers: dict[str, str] = {}
        if username and password:
            token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
            self._headers["Authorization"] = f"Basic {token}"

    async def __aenter__(self) -> BeefwebClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(headers=self._headers)
        return self._session

    async def close(self) -> None:
        if self._session is not None and self._owns_session:
            await self._session.close()
        self._session = None

    async def get_player(self, columns: Sequence[str]) -> PlayerState:
        """Fetch the current player state once."""
        url = f"{self._base_url}/player"
        params = {"columns": ",".join(columns)}
        async with self.session.get(url, params=params, timeout=self._request_timeout) as response:
            if response.status == 401:
                raise BeefwebAuthError("GET /player rejected the configured credentials")
            if response.status != 200:
                raise BeefwebError(f"GET /player returned HTTP {response.status}")
            payload = await response.json()
        try:
            return PlayerState.model_validate(payload["player"])
        except (KeyError, ValueError) as exc:
            raise BeefwebError(f"unexpected player payload: {exc}") from exc

    async def query_updates(self, columns: Sequence[str]) -> AsyncIterator[QueryResponse]:
        """Stream player updates over server-sent events.

        The iterator returns when the server closes the stream or the caller
        cancels; reconnection is the responsibility of the collector loop.
        """
        url = f"{self._base_url}/query/updates"
        params = {"player": "true", "trcolumns": ",".join(columns)}
        headers = {"Accept": "text/event-stream", **self._headers}
        sse_timeout = aiohttp.ClientTimeout(total=None, sock_connect=self._request_timeout_seconds)
        async with self.session.get(
            url, params=params, headers=headers, timeout=sse_timeout
        ) as response:
            if response.status == 401:
                raise BeefwebAuthError("GET /query/updates rejected the configured credentials")
            if response.status != 200:
                raise BeefwebError(f"GET /query/updates returned HTTP {response.status}")
            content_type = response.headers.get("Content-Type", "")
            if "text/event-stream" not in content_type:
                raise BeefwebError(f"unexpected content type: {content_type!r}")

            async for event in iter_sse_events(response.content):
                if event.event not in ("message", ""):
                    logger.debug("ignoring SSE event %r", event.event)
                    continue
                if not event.data or event.data == "{}":
                    continue
                try:
                    payload = json.loads(event.data)
                except json.JSONDecodeError:
                    logger.warning("ignoring malformed SSE payload: %r", event.data[:200])
                    continue
                yield QueryResponse.model_validate(payload)
