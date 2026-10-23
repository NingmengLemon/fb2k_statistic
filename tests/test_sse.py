from __future__ import annotations

from collections.abc import AsyncIterator

from fb2k_statistic.beefweb.sse import iter_sse_events


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


async def _collect(*parts: bytes):
    return [event async for event in iter_sse_events(_chunks(*parts))]


async def test_single_event_across_chunks() -> None:
    events = await _collect(b'data: {"a":', b"1}\n\n")
    assert len(events) == 1
    assert events[0].data == '{"a":1}'
    assert events[0].event == "message"


async def test_multiple_events_in_one_chunk() -> None:
    events = await _collect(b"data: one\n\ndata: two\n\n")
    assert [event.data for event in events] == ["one", "two"]


async def test_multiline_data_is_joined() -> None:
    events = await _collect(b"data: first\ndata: second\n\n")
    assert events[0].data == "first\nsecond"


async def test_keepalive_is_returned_as_data() -> None:
    events = await _collect(b"data: {}\n\n")
    assert events[0].data == "{}"


async def test_comments_and_empty_lines_are_ignored() -> None:
    events = await _collect(b": keepalive\n\n", b"data: value\n\n")
    assert [event.data for event in events] == ["value"]


async def test_event_id_and_retry_fields() -> None:
    events = await _collect(b"id: 42\nevent: custom\nretry: 1500\ndata: x\n\n")
    assert events[0].id == "42"
    assert events[0].event == "custom"
    assert events[0].retry == 1500


async def test_invalid_retry_is_ignored() -> None:
    events = await _collect(b"retry: soon\ndata: x\n\n")
    assert events[0].retry is None


async def test_trailing_event_without_blank_line() -> None:
    events = await _collect(b"data: tail")
    assert [event.data for event in events] == ["tail"]
