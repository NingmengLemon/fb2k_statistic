from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from fb2k_statistic.beefweb import BeefwebClient
from fb2k_statistic.collector.service import CollectorService
from fb2k_statistic.config import Settings
from fb2k_statistic.domain import PlaybackSnapshot, TrackMetadata
from fb2k_statistic.library.reader import FileTags


class FakeReader:
    available = True

    def __init__(self, tags: FileTags | None) -> None:
        self.tags = tags
        self.calls = 0

    def allowed(self, path: str | None) -> bool:
        return True

    def read(self, path: str | None) -> FileTags | None:
        return self.tags

    async def read_async(self, path: str | None) -> FileTags | None:
        self.calls += 1
        return self.tags


def make_settings() -> Settings:
    return Settings(
        api_root="http://127.0.0.1:1/api",
        database_url="sqlite:///unused.db",
        artist_delimiters=["/", ","],
        preserved_artists=["Leo/need"],
    )


def make_snapshot(
    *,
    title: str = "Old title",
    path: str = "D:/Music/song.flac",
    position: float = 0.0,
) -> PlaybackSnapshot:
    return PlaybackSnapshot(
        state="playing",
        metadata=TrackMetadata(
            title=title,
            artists=("A",),
            album="Old album",
            length_seconds=100.0,
            path=path,
        ),
        position=position,
        duration=200.0,
        monotonic=0.0,
        wall_time=datetime(2026, 1, 1, 12, 0, 0),
    )


def make_service(session_factory: sessionmaker[Session], reader: FakeReader) -> CollectorService:
    return CollectorService(
        make_settings(),
        session_factory,
        BeefwebClient("http://127.0.0.1:1/api"),
        library_reader=reader,
    )


async def test_file_tags_replace_player_metadata(
    session_factory: sessionmaker[Session],
) -> None:
    reader = FakeReader(
        FileTags(
            path="D:/Music/song.flac",
            title="New title",
            artists=("B",),
            album="New album",
            length_seconds=101.0,
        )
    )
    service = make_service(session_factory, reader)

    enriched = await service._enrich(make_snapshot())

    assert enriched.metadata is not None
    assert enriched.metadata.title == "New title"
    assert enriched.metadata.artists == ("B",)
    assert enriched.metadata_source == "file"
    assert enriched.metadata_mismatch == ("title", "artists", "album", "length")


async def test_enrichment_is_cached_for_the_whole_play(
    session_factory: sessionmaker[Session],
) -> None:
    reader = FakeReader(
        FileTags(
            path="D:/Music/song.flac",
            title="New title",
            artists=("A",),
            album=None,
            length_seconds=None,
        )
    )
    service = make_service(session_factory, reader)

    await service._enrich(make_snapshot())
    later = await service._enrich(make_snapshot(position=30.0))

    assert reader.calls == 1
    assert later.position == 30.0
    assert later.metadata is not None
    assert later.metadata.title == "New title"


async def test_failed_read_keeps_player_metadata(
    session_factory: sessionmaker[Session],
) -> None:
    reader = FakeReader(None)
    service = make_service(session_factory, reader)

    first = await service._enrich(make_snapshot())
    second = await service._enrich(make_snapshot(position=10.0))

    assert reader.calls == 1
    assert first.metadata_source == "fb2k"
    assert first.metadata is not None
    assert first.metadata.title == "Old title"
    assert second.metadata_source == "fb2k"


async def test_a_new_play_reads_the_file_again(
    session_factory: sessionmaker[Session],
) -> None:
    reader = FakeReader(
        FileTags(
            path="D:/Music/song.flac",
            title="New title",
            artists=("A",),
            album=None,
            length_seconds=None,
        )
    )
    service = make_service(session_factory, reader)

    await service._enrich(make_snapshot())
    await service._enrich(make_snapshot(path="D:/Music/other.flac"))

    assert reader.calls == 2
