"""Server-sent events parsing.

beefweb sends one JSON payload per ``data:`` line and uses an empty object as a
keepalive. The parser is deliberately strict about framing and tolerant about
chunk boundaries, because aiohttp may split a line across reads.
"""

from __future__ import annotations

import codecs
import contextlib
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass


@dataclass(slots=True)
class SSEEvent:
    id: str | None = None
    event: str = "message"
    data: str = ""
    retry: int | None = None


async def iter_sse_events(chunks: AsyncIterable[bytes]) -> AsyncIterator[SSEEvent]:
    """Turn a byte stream into SSE events.

    Decoding is incremental: a codepoint may be split across two aiohttp chunks
    and must not be decoded chunk by chunk.
    """
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    buffer = ""
    event = SSEEvent()

    async for chunk in chunks:
        buffer += decoder.decode(chunk)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            event, finished = _consume(line.removesuffix("\r"), event)
            if finished is not None:
                yield finished

    buffer += decoder.decode(b"", final=True)
    if buffer:
        event, finished = _consume(buffer.removesuffix("\r"), event)
        if finished is not None:
            yield finished
    if event.data:
        event.data = event.data.removesuffix("\n")
        yield event


def _consume(line: str, event: SSEEvent) -> tuple[SSEEvent, SSEEvent | None]:
    if line == "":
        if not event.data:
            return SSEEvent(), None
        event.data = event.data.removesuffix("\n")
        return SSEEvent(), event

    if line.startswith(":"):
        return event, None

    field, separator, value = line.partition(":")
    if not separator:
        value = ""
    elif value.startswith(" "):
        value = value[1:]

    if field == "data":
        event.data += value + "\n"
    elif field == "event":
        event.event = value
    elif field == "id":
        event.id = value
    elif field == "retry":
        with contextlib.suppress(ValueError):
            event.retry = int(value)
    return event, None
