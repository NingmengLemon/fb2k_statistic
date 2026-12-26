"""Read-only analytics engine combining foobar2000, Salt Player, and local music libraries."""
# ruff: noqa: E501, RUF001

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypeVar

from .library import CoverVault, LibraryIndex, norm_text
from .lyrics import build_lyrics_section

_K = TypeVar("_K")


class FloatCounter(defaultdict[_K, float]):
    """Type-safe float accumulator with a Counter-compatible most_common helper."""

    def __init__(self) -> None:
        super().__init__(float)

    def most_common(self, n: int | None = None) -> list[tuple[_K, float]]:
        items = sorted(self.items(), key=lambda kv: kv[1], reverse=True)
        return items if n is None else items[:n]


TZ_SHANGHAI = timezone(timedelta(hours=8))
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
SEASON_DEFS = (
    ("spring", "春", "3–5 月", (3, 4, 5), "微风与新声"),
    ("summer", "夏", "6–8 月", (6, 7, 8), "热浪与长昼"),
    ("autumn", "秋", "9–11 月", (9, 10, 11), "落叶与循环"),
    ("winter", "冬", "12 / 1–2 月", (12, 1, 2), "夜灯与余温"),
)
VIRTUAL_SINGER_KEYS = frozenset(
    norm_text(name)
    for name in (
        "初音ミク",
        "初音未来",
        "Hatsune Miku",
        "Miku",
        "初音ミクNT",
        "初音ミク Append",
        "洛天依",
        "乐正绫",
        "樂正綾",
        "乐正龙牙",
        "言和",
        "徵羽摩柯",
        "墨清弦",
        "星尘",
        "星尘Infinity",
        "星尘Minus",
        "海伊",
        "苍穹",
        "诗岸",
        "永夜Minus",
        "赤羽",
        "牧心",
        "心华",
        "心華",
        "青龙",
        "白虎",
        "朱雀",
        "玄武",
        "无来",
        "林籁",
        "镜音铃",
        "镜音连",
        "鏡音リン",
        "鏡音レン",
        "鏡音リン・レン",
        "巡音ルカ",
        "巡音流歌",
        "KAITO",
        "MEIKO",
        "音街ウナ",
        "GUMI",
        "Megpoid",
        "IA",
        "ONE",
        "v flower",
        "flower",
        "Ci flower",
        "可不",
        "KAFU",
        "星界",
        "SEKAI",
        "裏命",
        "RIME",
        "狐子",
        "COKO",
        "羽累",
        "HARU",
        "重音テト",
        "重音テトSV",
        "Kasane Teto",
        "ずんだもん",
        "Zundamon",
        "四国めたん",
        "春日部つむぎ",
        "琴葉茜",
        "琴葉葵",
        "琴叶茜",
        "琴叶葵",
        "結月ゆかり",
        "紲星あかり",
        "東北きりたん",
        "東北ずん子",
        "東北イタコ",
        "歌愛ユキ",
        "歌爱雪",
        "足立レイ",
        "雨衣",
        "知声",
        "Chis-A",
        "小春六花",
        "夏色花梨",
        "花隈千冬",
        "双葉湊音",
        "鳴花ヒメ",
        "鳴花ミコト",
        "ナースロボ＿タイプＴ",
        "宮舞モカ",
        "フリモメン",
        "弦巻マキ",
        "桜乃そら",
        "ついなちゃん",
        "京町セイカ",
        "さとうささら",
        "すずきつづみ",
        "タカハシ",
        "Eleanor Forte",
        "Solaria",
        "Synthesizer V",
    )
)


@dataclass(slots=True)
class PlayEvent:
    source: str  # "fb2k" | "salt"
    started_at: datetime  # naive local Asia/Shanghai
    seconds: float
    title: str
    artists: tuple[str, ...]
    album: str
    song_key: tuple[str, tuple[str, ...]] | None
    file_path: Path | None
    file_match_quality: int = 0  # 2=exact path or exact (title,artists), 1=verified title fallback
    library_tag: str | None = None  # "music" | "study" | None
    salt_song_id: str | None = None
    track_length: float | None = None
    completion: float | None = None
    seeked: bool = False
    end_reason: str | None = None


def make_song_key(title: str, artists: Sequence[str]) -> tuple[str, tuple[str, ...]] | None:
    nt = norm_text(title)
    if not nt:
        return None
    na = tuple(sorted({norm_text(a) for a in artists if a and a.strip()}))
    return (nt, na)


def split_artists(raw: str | None, delimiter: str, preserved: Sequence[str]) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    if delimiter == "/":
        tokens: dict[str, str] = {}
        working = raw
        for idx, name in enumerate(preserved):
            if name and name in working:
                placeholder = f"\x00PRES{idx}\x00"
                working = working.replace(name, placeholder)
                tokens[placeholder] = name
        parts = [p.strip() for p in working.split("/") if p.strip()]
        return tuple(tokens.get(p, p) for p in parts)
    return tuple(p.strip() for p in raw.split(delimiter) if p.strip())


def parse_fb2k_artists(
    artists_at_play: str | None, fallback: str | None, preserved: Sequence[str]
) -> tuple[str, ...]:
    if artists_at_play:
        try:
            parsed = json.loads(artists_at_play)
            if isinstance(parsed, list):
                cleaned = tuple(str(x).strip() for x in parsed if str(x).strip())
                if cleaned:
                    return cleaned
        except json.JSONDecodeError:
            pass
    return split_artists(fallback, "|", preserved)


def load_preserved_artists(config_path: Path | None) -> list[str]:
    default = ["Leo/need"]
    if not config_path or not config_path.is_file():
        return default
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        val = data.get("preserved_artists")
        if isinstance(val, list) and all(isinstance(x, str) for x in val):
            return list(val)
    except Exception:
        pass
    return default


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def merge_intervals_hours(intervals: Iterable[tuple[float, float]]) -> float:
    ordered = sorted(intervals)
    if not ordered:
        return 0.0
    merged: list[list[float]] = []
    for start, end in ordered:
        if end <= start:
            continue
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            if end > merged[-1][1]:
                merged[-1][1] = end
    return sum(e - s for s, e in merged) / 3600.0


def detect_salt_month_offset(conn: sqlite3.Connection) -> int:
    """Detect whether Salt Player Listening.month is 0-based (Java Calendar.MONTH) or 1-based."""
    row = conn.execute("SELECT MIN(month), MAX(month) FROM Listening").fetchone()
    if not row or row[0] is None:
        return 0
    min_m, max_m = int(row[0]), int(row[1])
    if min_m == 0:
        return 1
    if max_m == 12:
        return 0
    # Cross-check month=1 day range (Feb has <= 29 days, Jan has 31) and Song.dateAdded
    m1_max_day = conn.execute("SELECT MAX(day) FROM Listening WHERE month = 1").fetchone()[0]
    min_added_ms = conn.execute("SELECT MIN(dateAdded) FROM Song WHERE dateAdded > 0").fetchone()[0]
    if min_added_ms:
        first_added = datetime.fromtimestamp(min_added_ms / 1000.0, TZ_SHANGHAI)
        min_ym = conn.execute(
            "SELECT year, month, MIN(day) FROM Listening "
            "WHERE year = (SELECT MIN(year) FROM Listening) "
            "GROUP BY year, month ORDER BY month LIMIT 1"
        ).fetchone()
        if min_ym and int(min_ym[0]) == first_added.year:
            raw_first_month = int(min_ym[1])
            if raw_first_month + 1 == first_added.month:
                return 1
    if m1_max_day is not None and int(m1_max_day) <= 28 and max_m == 11:
        return 1
    return 0


def classify_library_tag(
    path: Path | None,
    library_roots: Sequence[Path],
    study_root: Path | None,
) -> str | None:
    if path is None:
        return None
    p_cf = str(path.resolve()).casefold()
    if study_root and p_cf.startswith(str(study_root.resolve()).casefold()):
        return "study"
    for root in library_roots:
        if p_cf.startswith(str(root.resolve()).casefold()):
            return "music"
    return None


def hue_to_color_label(hue: float, sat: float, light: float) -> str:
    if sat < 0.14:
        if light < 0.32:
            return "夜墨炭黑"
        if light > 0.72:
            return "银白雾灰"
        return "胶片铅灰"
    if hue < 15 or hue >= 345:
        return "绯红暮光"
    if hue < 40:
        return "暖橘琥珀"
    if hue < 68:
        return "麦穗鎏金"
    if hue < 110:
        return "嫩叶青柠"
    if hue < 158:
        return "森绿薄荷"
    if hue < 195:
        return "晴空青碧"
    if hue < 235:
        return "深海蔚蓝"
    if hue < 275:
        return "星夜靛蓝"
    if hue < 312:
        return "暮霞紫罗兰"
    return "樱粉绯霞"


def build_report_data(
    *,
    year: int,
    fb2k_db: Path,
    salt_db: Path | None = None,
    library_roots: Sequence[Path] = (),
    study_root: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Build the complete analytics payload and embedded cover vault for the target year."""
    preserved = load_preserved_artists(config_path)
    all_roots: list[Path] = []
    seen_roots: set[Path] = set()
    for r in (*library_roots, *([study_root] if study_root is not None else [])):
        if r.exists() and r.is_dir():
            resolved = r.resolve()
            if resolved not in seen_roots:
                seen_roots.add(resolved)
                all_roots.append(r)
    library = LibraryIndex(all_roots)
    vault = CoverVault(library, max_size=340, quality=80)

    # 1. Load Salt Song table first because it also acts as a fast metadata->file index
    salt_songs: dict[str, dict[str, Any]] = {}
    salt_key_to_file: dict[tuple[str, tuple[str, ...]], Path] = {}
    salt_playlists: list[tuple[str, str, int]] = []
    playlist_song_ids: dict[str, set[str]] = defaultdict(set)
    salt_month_offset = 0
    cleaned_placeholder_counts: Counter[str] = Counter()
    salt_orphan_events = 0
    salt_available = salt_db is not None and salt_db.is_file()

    salt_events_year: list[PlayEvent] = []
    if salt_available and salt_db is not None:
        sconn = connect_readonly(salt_db)
        try:
            salt_month_offset = detect_salt_month_offset(sconn)
            played_salt_ids = {
                row[0]
                for row in sconn.execute(
                    "SELECT DISTINCT songId FROM Listening WHERE year = ? AND duration > 0",
                    (year,),
                )
            }

            for sid, title, artist, album, raw_path, dur_ms in sconn.execute(
                "SELECT id, title, artist, album, path, duration FROM Song"
            ):
                title_s = (title or "").strip()
                arts = split_artists(artist, "/", preserved)
                local_file, parent_folder = library.resolve_salt_path(raw_path)
                match_quality = 2 if local_file is not None else 0

                alb_s = (album or "").strip()
                # Clean Salt Player root/folder placeholders (e.g. MusicLib, V家 without album tag)
                if alb_s.casefold() == "musiclib":
                    if sid in played_salt_ids:
                        cleaned_placeholder_counts["MusicLib"] += 1
                    alb_s = ""
                elif sid in played_salt_ids and parent_folder and alb_s == parent_folder:
                    if local_file is not None:
                        tag = library.read_tags(local_file)
                        if tag is not None:
                            if not tag.album:
                                cleaned_placeholder_counts[alb_s] += 1
                                alb_s = ""
                            else:
                                alb_s = tag.album
                elif not alb_s and sid in played_salt_ids and local_file is not None:
                    tag = library.read_tags(local_file)
                    if tag and tag.album:
                        alb_s = tag.album

                if local_file is None and title_s:
                    local_file = library.resolve_by_title(title_s, arts, alb_s)
                    if local_file is not None:
                        match_quality = 1

                sk = make_song_key(title_s, arts)
                if local_file is not None and match_quality == 2 and sk is not None:
                    salt_key_to_file.setdefault(sk, local_file)

                salt_songs[sid] = {
                    "title": title_s,
                    "artists": arts,
                    "album": alb_s,
                    "file": local_file,
                    "match_quality": match_quality,
                    "song_key": sk,
                    "length": (dur_ms / 1000.0) if dur_ms and dur_ms > 0 else None,
                }

            for pid, pname, pcount in sconn.execute(
                'SELECT id, name, count FROM Playlist ORDER BY "order"'
            ):
                salt_playlists.append((pid, pname, int(pcount or 0)))
            for sid, pid in sconn.execute("SELECT songId, playlistId FROM SongPlaylist"):
                playlist_song_ids[pid].add(sid)

            for y_val, m_raw, d_val, h_val, mi_val, sid, dur_ms in sconn.execute(
                "SELECT year, month, day, hour, minute, songId, duration "
                "FROM Listening WHERE year = ? AND duration > 0",
                (year,),
            ):
                real_m = int(m_raw) + salt_month_offset
                try:
                    dt = datetime(int(y_val), real_m, int(d_val), int(h_val), int(mi_val))
                except ValueError:
                    continue
                secs = float(dur_ms) / 1000.0
                sinfo = salt_songs.get(sid)
                if sinfo is None:
                    salt_orphan_events += 1
                    salt_events_year.append(
                        PlayEvent(
                            source="salt",
                            started_at=dt,
                            seconds=secs,
                            title="",
                            artists=(),
                            album="",
                            song_key=None,
                            file_path=None,
                            library_tag=None,
                            salt_song_id=sid,
                        )
                    )
                else:
                    fpath = sinfo["file"]
                    salt_events_year.append(
                        PlayEvent(
                            source="salt",
                            started_at=dt,
                            seconds=secs,
                            title=str(sinfo["title"]),
                            artists=tuple(sinfo["artists"]),
                            album=str(sinfo["album"]),
                            song_key=sinfo["song_key"],
                            file_path=fpath if isinstance(fpath, Path) else None,
                            file_match_quality=int(sinfo["match_quality"]),
                            library_tag=classify_library_tag(
                                fpath if isinstance(fpath, Path) else None,
                                all_roots,
                                study_root,
                            ),
                            salt_song_id=sid,
                            track_length=sinfo["length"],
                        )
                    )
        finally:
            sconn.close()

    # 2. Load foobar2000 database (target year + prior years for evolution comparison)
    fb_events_year: list[PlayEvent] = []
    fb_events_prev: list[PlayEvent] = []
    fb_all_years_summary: dict[int, dict[str, float]] = defaultdict(
        lambda: {"plays": 0.0, "seconds": 0.0}
    )
    fb_skipped_zero = 0

    fconn = connect_readonly(fb2k_db)
    try:
        fb_paths_by_tid: dict[str, list[str]] = defaultdict(list)
        for tid, val in fconn.execute(
            "SELECT track_id, value FROM track_identities WHERE kind = 'path'"
        ):
            fb_paths_by_tid[tid].append(val)

        # Cache resolved file + match quality per track_id + song_key
        resolved_fb_cache: dict[
            tuple[str, tuple[str, tuple[str, ...]] | None], tuple[Path | None, int]
        ] = {}

        def resolve_fb_file(
            tid: str,
            path_at_play: str | None,
            title_s: str,
            arts: tuple[str, ...],
            alb_s: str,
            sk: tuple[str, tuple[str, ...]] | None,
        ) -> tuple[Path | None, int]:
            ckey = (tid, sk)
            if ckey in resolved_fb_cache:
                return resolved_fb_cache[ckey]
            hit = library.resolve_fb2k_path(path_at_play)
            if hit is None:
                for cand_p in fb_paths_by_tid.get(tid, ()):
                    hit = library.resolve_fb2k_path(cand_p)
                    if hit is not None:
                        break
            if hit is not None:
                resolved_fb_cache[ckey] = (hit, 2)
                return hit, 2
            if sk is not None:
                hit = salt_key_to_file.get(sk)
                if hit is not None:
                    resolved_fb_cache[ckey] = (hit, 2)
                    return hit, 2
            if title_s:
                hit = library.resolve_by_title(title_s, arts, alb_s)
                if hit is not None:
                    resolved_fb_cache[ckey] = (hit, 1)
                    return hit, 1
            resolved_fb_cache[ckey] = (None, 0)
            return None, 0

        query = """
            SELECT p.track_id, p.started_at, p.listened_seconds,
                   p.title_at_play, p.artists_at_play, p.album_at_play,
                   p.length_at_play, p.path_at_play, p.completion, p.seeked, p.end_reason,
                   t.title, t.artists, t.album, t.length_seconds
            FROM play_segments p
            JOIN tracks t ON p.track_id = t.id
        """
        for row in fconn.execute(query):
            (
                tid,
                started_raw,
                secs,
                t_snap,
                a_snap,
                alb_snap,
                len_snap,
                path_snap,
                completion,
                seeked,
                end_reason,
                t_cur,
                a_cur,
                alb_cur,
                len_cur,
            ) = row
            if secs is None or float(secs) <= 0:
                if started_raw and str(started_raw).startswith(str(year)):
                    fb_skipped_zero += 1
                continue
            dt_utc = datetime.fromisoformat(started_raw)
            if dt_utc.tzinfo is None:
                dt_utc = dt_utc.replace(tzinfo=UTC)
            dt_local = dt_utc.astimezone(TZ_SHANGHAI).replace(tzinfo=None)

            fb_all_years_summary[dt_local.year]["plays"] += 1
            fb_all_years_summary[dt_local.year]["seconds"] += float(secs)

            if dt_local.year not in (year, year - 1):
                continue

            title_s = (t_snap or t_cur or "").strip()
            arts = parse_fb2k_artists(a_snap, a_cur, preserved)
            alb_s = (alb_snap or alb_cur or "").strip()
            if alb_s.casefold() == "musiclib":
                alb_s = ""
            sk = make_song_key(title_s, arts)
            tlen = float(len_snap) if len_snap else (float(len_cur) if len_cur else None)

            if dt_local.year == year:
                fpath, fqual = resolve_fb_file(tid, path_snap, title_s, arts, alb_s, sk)
                ev = PlayEvent(
                    source="fb2k",
                    started_at=dt_local,
                    seconds=float(secs),
                    title=title_s,
                    artists=arts,
                    album=alb_s,
                    song_key=sk,
                    file_path=fpath,
                    file_match_quality=fqual,
                    library_tag=classify_library_tag(fpath, all_roots, study_root),
                    track_length=tlen,
                    completion=float(completion) if completion is not None else None,
                    seeked=bool(seeked),
                    end_reason=str(end_reason) if end_reason else None,
                )
                fb_events_year.append(ev)
            else:
                fb_events_prev.append(
                    PlayEvent(
                        source="fb2k",
                        started_at=dt_local,
                        seconds=float(secs),
                        title=title_s,
                        artists=arts,
                        album=alb_s,
                        song_key=sk,
                        file_path=None,
                        library_tag=None,
                        track_length=tlen,
                    )
                )
    finally:
        fconn.close()

    all_events = sorted(fb_events_year + salt_events_year, key=lambda e: e.started_at)
    if not all_events:
        raise RuntimeError(f"No listening events found for year {year}.")

    # Backfill missing albums on events when the same song_key has a known clean album elsewhere
    song_album_votes: dict[tuple[str, tuple[str, ...]], Counter[str]] = defaultdict(Counter)
    song_file_exact_votes: dict[tuple[str, tuple[str, ...]], Counter[Path]] = defaultdict(Counter)
    song_file_fuzzy_votes: dict[tuple[str, tuple[str, ...]], Counter[Path]] = defaultdict(Counter)
    song_display_votes: dict[tuple[str, tuple[str, ...]], Counter[tuple[str, tuple[str, ...]]]] = (
        defaultdict(Counter)
    )
    for ev in all_events:
        if ev.song_key is None:
            continue
        song_display_votes[ev.song_key][(ev.title, ev.artists)] += 1
        if ev.album:
            song_album_votes[ev.song_key][ev.album] += 1
        if ev.file_path is not None:
            if ev.file_match_quality >= 2:
                song_file_exact_votes[ev.song_key][ev.file_path] += 1
            else:
                song_file_fuzzy_votes[ev.song_key][ev.file_path] += 1

    canonical_song_meta: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for sk, disp_cnt in song_display_votes.items():
        best_title, best_arts = disp_cnt.most_common(1)[0][0]
        best_alb = song_album_votes[sk].most_common(1)[0][0] if song_album_votes[sk] else ""
        if song_file_exact_votes[sk]:
            best_file: Path | None = song_file_exact_votes[sk].most_common(1)[0][0]
        elif song_file_fuzzy_votes[sk]:
            best_file = song_file_fuzzy_votes[sk].most_common(1)[0][0]
        else:
            best_file = None
        canonical_song_meta[sk] = {
            "title": best_title,
            "artists": best_arts,
            "album": best_alb,
            "file": best_file,
        }

    for ev in all_events:
        if ev.song_key is None:
            continue
        meta = canonical_song_meta[ev.song_key]
        if not ev.album and meta["album"]:
            ev.album = str(meta["album"])
        if ev.file_path is None and isinstance(meta["file"], Path):
            ev.file_path = meta["file"]
            ev.library_tag = classify_library_tag(ev.file_path, all_roots, study_root)

    # Helper to get cover_id for a song_key
    song_cover_cache: dict[tuple[str, tuple[str, ...]], str | None] = {}

    def cover_for_song(sk: tuple[str, tuple[str, ...]] | None) -> str | None:
        if sk is None:
            return None
        if sk in song_cover_cache:
            return song_cover_cache[sk]
        meta = canonical_song_meta.get(sk)
        fpath = meta["file"] if meta and isinstance(meta["file"], Path) else None
        cid = vault.get_cover_id(fpath, allow_sibling_fallback=True)
        song_cover_cache[sk] = cid
        return cid

    # 3. Core Overview & Overlap Breakdown
    last_dt = all_events[-1].started_at
    window_start = date(year, 1, 1)
    window_end = min(date(year, 12, 31), last_dt.date())
    total_window_days = (window_end - window_start).days + 1

    fb_iv = [
        (e.started_at.timestamp(), e.started_at.timestamp() + e.seconds) for e in fb_events_year
    ]
    salt_iv = [
        (e.started_at.timestamp(), e.started_at.timestamp() + e.seconds) for e in salt_events_year
    ]
    fb_sum_h = sum(e.seconds for e in fb_events_year) / 3600.0
    salt_sum_h = sum(e.seconds for e in salt_events_year) / 3600.0
    cum_h = fb_sum_h + salt_sum_h
    fb_union_h = merge_intervals_hours(fb_iv)
    salt_union_h = merge_intervals_hours(salt_iv)
    all_union_h = merge_intervals_hours(fb_iv + salt_iv)
    cross_overlap_h = max(0.0, fb_union_h + salt_union_h - all_union_h)
    salt_self_overlap_h = max(0.0, salt_sum_h - salt_union_h)

    # Per-day stats, streaks, silent days (including per-day time-union hours capped to the day)
    day_totals: dict[date, dict[str, Any]] = {}
    day_intervals: dict[date, list[tuple[float, float]]] = defaultdict(list)
    day_song_secs: dict[date, FloatCounter[tuple[str, tuple[str, ...]]]] = defaultdict(FloatCounter)
    day_song_plays: dict[date, Counter[tuple[str, tuple[str, ...]]]] = defaultdict(Counter)
    for ev in all_events:
        d = ev.started_at.date()
        entry = day_totals.setdefault(
            d, {"sec": 0.0, "fb": 0.0, "salt": 0.0, "plays": 0, "tracks": set()}
        )
        entry["sec"] = float(entry["sec"]) + ev.seconds
        day_start_ts = datetime(d.year, d.month, d.day).timestamp()
        day_end_ts = day_start_ts + 86400.0
        s_ts = ev.started_at.timestamp()
        e_ts = min(s_ts + ev.seconds, day_end_ts)
        if e_ts > s_ts:
            day_intervals[d].append((s_ts, e_ts))
        if ev.source == "fb2k":
            entry["fb"] = float(entry["fb"]) + ev.seconds
        else:
            entry["salt"] = float(entry["salt"]) + ev.seconds
        entry["plays"] = int(entry["plays"]) + 1
        if ev.song_key is not None:
            entry["tracks"].add(ev.song_key)
            day_song_secs[d][ev.song_key] += ev.seconds
            day_song_plays[d][ev.song_key] += 1

    day_union_hours: dict[date, float] = {
        d: merge_intervals_hours(ivs) for d, ivs in day_intervals.items()
    }

    active_days_set = set(day_totals.keys())
    silent_days: list[str] = []
    cur_d = window_start
    best_streak = 0
    best_streak_start = window_start
    best_streak_end = window_start
    cur_streak = 0
    cur_streak_start = window_start
    while cur_d <= window_end:
        if cur_d in active_days_set:
            if cur_streak == 0:
                cur_streak_start = cur_d
            cur_streak += 1
            if cur_streak > best_streak:
                best_streak = cur_streak
                best_streak_start = cur_streak_start
                best_streak_end = cur_d
        else:
            silent_days.append(cur_d.isoformat())
            cur_streak = 0
        cur_d += timedelta(days=1)

    # 4. Aggregate Songs, Artists, Albums, Monthly, Seasons, Hours, Weekdays
    song_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
    song_fb_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
    song_salt_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
    song_plays: Counter[tuple[str, tuple[str, ...]]] = Counter()
    song_fb_plays: Counter[tuple[str, tuple[str, ...]]] = Counter()
    song_salt_plays: Counter[tuple[str, tuple[str, ...]]] = Counter()
    song_days: dict[tuple[str, tuple[str, ...]], set[date]] = defaultdict(set)
    song_first_dt: dict[tuple[str, tuple[str, ...]], datetime] = {}
    song_last_dt: dict[tuple[str, tuple[str, ...]], datetime] = {}
    song_max_len: dict[tuple[str, tuple[str, ...]], float] = {}

    art_sec: FloatCounter[str] = FloatCounter()
    art_plays: Counter[str] = Counter()
    art_days: dict[str, set[date]] = defaultdict(set)
    art_songs: dict[str, FloatCounter[tuple[str, tuple[str, ...]]]] = defaultdict(FloatCounter)
    art_display: dict[str, Counter[str]] = defaultdict(Counter)
    co_artist_sec_all: FloatCounter[tuple[str, str]] = FloatCounter()
    co_artist_songs_all: dict[tuple[str, str], set[tuple[str, tuple[str, ...]]]] = defaultdict(set)
    co_artist_sec_creators: FloatCounter[tuple[str, str]] = FloatCounter()
    co_artist_songs_creators: dict[tuple[str, str], set[tuple[str, tuple[str, ...]]]] = defaultdict(
        set
    )
    v_folder_sec = 0.0
    v_folder_tracks: set[tuple[str, tuple[str, ...]]] = set()

    alb_sec: FloatCounter[str] = FloatCounter()
    alb_plays: Counter[str] = Counter()
    alb_days: dict[str, set[date]] = defaultdict(set)
    alb_songs: dict[str, FloatCounter[tuple[str, tuple[str, ...]]]] = defaultdict(FloatCounter)
    alb_display: dict[str, Counter[str]] = defaultdict(Counter)
    alb_artists: dict[str, Counter[str]] = defaultdict(Counter)

    month_sec = [0.0] * 12
    month_fb_sec = [0.0] * 12
    month_salt_sec = [0.0] * 12
    month_plays = [0] * 12
    month_song_sec: list[FloatCounter[tuple[str, tuple[str, ...]]]] = [
        FloatCounter() for _ in range(12)
    ]
    month_alb_sec: list[FloatCounter[str]] = [FloatCounter() for _ in range(12)]
    month_art_sec: list[FloatCounter[str]] = [FloatCounter() for _ in range(12)]

    hour_fb_sec = [0.0] * 24
    hour_salt_sec = [0.0] * 24
    weekday_sec = [0.0] * 7
    weekday_plays = [0] * 7
    night_song_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
    night_sec_total = 0.0
    night_days: set[date] = set()

    study_sec_total = 0.0
    study_plays = 0
    study_days: set[date] = set()
    study_alb_sec: FloatCounter[str] = FloatCounter()
    study_song_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()

    format_sec: FloatCounter[str] = FloatCounter()
    fb_completions: list[float] = []
    fb_seeked_count = 0
    fb_snapshot_count = 0

    for ev in all_events:
        d = ev.started_at.date()
        m_idx = ev.started_at.month - 1
        h_idx = ev.started_at.hour
        wd_idx = ev.started_at.weekday()

        month_sec[m_idx] += ev.seconds
        month_plays[m_idx] += 1
        if ev.source == "fb2k":
            month_fb_sec[m_idx] += ev.seconds
            hour_fb_sec[h_idx] += ev.seconds
            if ev.completion is not None:
                fb_completions.append(ev.completion)
                fb_snapshot_count += 1
                if ev.seeked:
                    fb_seeked_count += 1
        else:
            month_salt_sec[m_idx] += ev.seconds
            hour_salt_sec[h_idx] += ev.seconds

        weekday_sec[wd_idx] += ev.seconds
        weekday_plays[wd_idx] += 1

        if h_idx < 5:
            night_sec_total += ev.seconds
            night_days.add(d)
            if ev.song_key is not None:
                night_song_sec[ev.song_key] += ev.seconds

        if ev.file_path is not None:
            format_sec[ev.file_path.suffix.lower().lstrip(".")] += ev.seconds
            if ev.file_path.parent.name == "V家":
                v_folder_sec += ev.seconds
                if ev.song_key is not None:
                    v_folder_tracks.add(ev.song_key)
        if ev.library_tag == "study":
            study_sec_total += ev.seconds
            study_plays += 1
            study_days.add(d)
            if ev.album:
                study_alb_sec[norm_text(ev.album)] += ev.seconds
            if ev.song_key is not None:
                study_song_sec[ev.song_key] += ev.seconds

        if ev.song_key is not None:
            sk = ev.song_key
            song_sec[sk] += ev.seconds
            song_plays[sk] += 1
            song_days[sk].add(d)
            if ev.source == "fb2k":
                song_fb_sec[sk] += ev.seconds
                song_fb_plays[sk] += 1
            else:
                song_salt_sec[sk] += ev.seconds
                song_salt_plays[sk] += 1
            if sk not in song_first_dt:
                song_first_dt[sk] = ev.started_at
            song_last_dt[sk] = ev.started_at
            if ev.track_length and ev.track_length > song_max_len.get(sk, 0.0):
                song_max_len[sk] = ev.track_length
            month_song_sec[m_idx][sk] += ev.seconds

        if ev.artists:
            aks = []
            for a in ev.artists:
                ak = norm_text(a)
                if not ak:
                    continue
                aks.append(ak)
                art_sec[ak] += ev.seconds
                art_plays[ak] += 1
                art_days[ak].add(d)
                art_display[ak][a] += 1
                if ev.song_key is not None:
                    art_songs[ak][ev.song_key] += ev.seconds
                month_art_sec[m_idx][ak] += ev.seconds
            uniq_aks = sorted(set(aks))
            if 2 <= len(uniq_aks) <= 6:
                for i in range(len(uniq_aks)):
                    for j in range(i + 1, len(uniq_aks)):
                        pair = (uniq_aks[i], uniq_aks[j])
                        co_artist_sec_all[pair] += ev.seconds
                        if ev.song_key is not None:
                            co_artist_songs_all[pair].add(ev.song_key)
            creator_aks = sorted({ak for ak in aks if ak not in VIRTUAL_SINGER_KEYS})
            if 2 <= len(creator_aks) <= 6:
                for i in range(len(creator_aks)):
                    for j in range(i + 1, len(creator_aks)):
                        pair = (creator_aks[i], creator_aks[j])
                        co_artist_sec_creators[pair] += ev.seconds
                        if ev.song_key is not None:
                            co_artist_songs_creators[pair].add(ev.song_key)

        if ev.album:
            alk = norm_text(ev.album)
            if alk:
                alb_sec[alk] += ev.seconds
                alb_plays[alk] += 1
                alb_days[alk].add(d)
                alb_display[alk][ev.album] += 1
                if ev.song_key is not None:
                    alb_songs[alk][ev.song_key] += ev.seconds
                for a in ev.artists:
                    if a:
                        alb_artists[alk][a] += 1
                month_alb_sec[m_idx][alk] += ev.seconds

    def art_name(ak: str) -> str:
        return art_display[ak].most_common(1)[0][0] if art_display[ak] else ak

    def alb_name(alk: str) -> str:
        return alb_display[alk].most_common(1)[0][0] if alb_display[alk] else alk

    def cover_for_album(alk: str) -> str | None:
        for sk, _ in alb_songs[alk].most_common(6):
            cid = cover_for_song(sk)
            if cid:
                return cid
        return None

    def cover_for_artist(ak: str) -> str | None:
        for sk, _ in art_songs[ak].most_common(6):
            cid = cover_for_song(sk)
            if cid:
                return cid
        return None

    def serialize_song(sk: tuple[str, tuple[str, ...]]) -> dict[str, Any]:
        meta = canonical_song_meta[sk]
        arts_tuple: tuple[str, ...] = meta["artists"]
        secs = song_sec[sk]
        best_day_date: date | None = None
        best_day_sec = 0.0
        best_day_plays = 0
        for d in song_days[sk]:
            ds = day_song_secs[d][sk]
            if ds > best_day_sec:
                best_day_sec = ds
                best_day_date = d
                best_day_plays = day_song_plays[d][sk]
        return {
            "title": str(meta["title"]),
            "artists": list(arts_tuple),
            "artist_str": " / ".join(arts_tuple) if arts_tuple else "未知艺人",
            "album": str(meta["album"]) if meta["album"] else "",
            "hours": round(secs / 3600.0, 2),
            "minutes": round(secs / 60.0, 1),
            "fb_minutes": round(song_fb_sec[sk] / 60.0, 1),
            "salt_minutes": round(song_salt_sec[sk] / 60.0, 1),
            "plays": int(song_plays[sk]),
            "fb_plays": int(song_fb_plays[sk]),
            "salt_plays": int(song_salt_plays[sk]),
            "days": len(song_days[sk]),
            "first_date": song_first_dt[sk].strftime("%Y-%m-%d"),
            "last_date": song_last_dt[sk].strftime("%Y-%m-%d"),
            "peak_day": best_day_date.isoformat() if best_day_date else None,
            "peak_day_minutes": round(best_day_sec / 60.0, 1),
            "peak_day_plays": int(best_day_plays),
            "length_seconds": round(song_max_len.get(sk, 0.0), 1) or None,
            "cover": cover_for_song(sk),
        }

    # 5. Top Tracks & Spotlights (combine top by hours + top by days + top by plays into rich Top 40 pool)
    top_by_hours = [sk for sk, _ in song_sec.most_common(35)]
    top_by_days = [
        sk for sk, _ in sorted(song_days.items(), key=lambda x: (-len(x[1]), -song_sec[x[0]]))[:15]
    ]
    top_by_plays = [sk for sk, _ in song_plays.most_common(15)]
    pool_keys: list[tuple[str, tuple[str, ...]]] = []
    seen_sk: set[tuple[str, tuple[str, ...]]] = set()
    for sk in top_by_hours + top_by_days + top_by_plays:
        if sk not in seen_sk:
            seen_sk.add(sk)
            pool_keys.append(sk)
    top_tracks = [serialize_song(sk) for sk in pool_keys[:45]]

    # Spotlights: 3 honest champions
    # Champion A: Balanced / Signature Song (high days + high hours + multi-day persistence)
    balanced_ranked = sorted(
        song_sec.keys(),
        key=lambda sk: (
            (len(song_days[sk]) ** 0.65)
            * (song_sec[sk] ** 0.55)
            * (1.12 if (song_fb_sec[sk] > 0 and song_salt_sec[sk] > 0) else 1.0)
        ),
        reverse=True,
    )
    signature_sk = balanced_ranked[0]
    hours_champ_sk = top_by_hours[0]
    days_champ_sk = top_by_days[0]

    track_spotlights = {
        "signature": {
            "badge": "年度代表曲 · 陪伴与循环双冠",
            "note": "综合收听时长、陪伴天数与跨端共振选出，最能代表你 2026 的旋律。",
            **serialize_song(signature_sk),
        },
        "hours_champion": {
            "badge": "时长之最",
            "note": "全年累计收听分钟数排名第一的单曲。",
            **serialize_song(hours_champ_sk),
        },
        "days_champion": {
            "badge": "最长情陪伴",
            "note": "出现在最多不同日期里的一首歌，贯穿全年日常。",
            **serialize_song(days_champ_sk),
        },
    }

    # 6. Cover Mosaic (Top 48 distinct tracks with covers) & Annual Color DNA
    cover_mosaic: list[dict[str, object]] = []
    used_mosaic_covers: set[str] = set()
    for sk, secs in song_sec.most_common(220):
        cid = cover_for_song(sk)
        if not cid or cid in used_mosaic_covers:
            continue
        used_mosaic_covers.add(cid)
        meta = canonical_song_meta[sk]
        arts_t: tuple[str, ...] = meta["artists"]
        cover_mosaic.append(
            {
                "title": str(meta["title"]),
                "artist": " / ".join(arts_t) if arts_t else "未知艺人",
                "album": str(meta["album"]),
                "minutes": round(secs / 60.0, 1),
                "plays": int(song_plays[sk]),
                "days": len(song_days[sk]),
                "cover": cid,
            }
        )
        if len(cover_mosaic) >= 48:
            break

    # Compute Color DNA weighted by listening hours across top 120 tracks with covers
    color_buckets: dict[str, dict[str, Any]] = {}
    total_colored_sec = 0.0
    for sk, secs in song_sec.most_common(160):
        cid = cover_for_song(sk)
        if not cid:
            continue
        cinfo = vault.entries[cid]
        label = hue_to_color_label(float(cinfo["hue"]), float(cinfo["sat"]), float(cinfo["light"]))
        total_colored_sec += secs
        b = color_buckets.setdefault(
            label,
            {
                "label": label,
                "sec": 0.0,
                "best_sec": 0.0,
                "hex": str(cinfo["primary"]),
                "accent": str(cinfo["accent"]),
                "cover": cid,
                "sample_title": str(canonical_song_meta[sk]["title"]),
            },
        )
        b["sec"] = float(b["sec"]) + secs
        if secs > float(b["best_sec"]):
            b["best_sec"] = secs
            b["hex"] = str(cinfo["primary"])
            b["accent"] = str(cinfo["accent"])
            b["cover"] = cid
            b["sample_title"] = str(canonical_song_meta[sk]["title"])

    palette_dna = []
    for b in sorted(color_buckets.values(), key=lambda x: float(x["sec"]), reverse=True)[:8]:
        share = (float(b["sec"]) / total_colored_sec * 100.0) if total_colored_sec > 0 else 0.0
        palette_dna.append(
            {
                "label": b["label"],
                "hex": b["hex"],
                "accent": b["accent"],
                "share": round(share, 1),
                "hours": round(float(b["sec"]) / 3600.0, 1),
                "cover": b["cover"],
                "sample_title": b["sample_title"],
            }
        )

    # 7. Top Albums (Top 16 with top 5 tracks inside each album)
    top_albums = []
    for alk, secs in alb_sec.most_common(16):
        top_inner = []
        for sk, s_sec in alb_songs[alk].most_common(5):
            meta = canonical_song_meta[sk]
            arts_t: tuple[str, ...] = meta["artists"]
            top_inner.append(
                {
                    "title": str(meta["title"]),
                    "artist": " / ".join(arts_t) if arts_t else "未知艺人",
                    "minutes": round(s_sec / 60.0, 1),
                    "plays": int(song_plays[sk]),
                }
            )
        lead_artist = alb_artists[alk].most_common(1)[0][0] if alb_artists[alk] else "群星 / 未知"
        top_albums.append(
            {
                "album": alb_name(alk),
                "artist": lead_artist,
                "hours": round(secs / 3600.0, 2),
                "plays": int(alb_plays[alk]),
                "tracks": len(alb_songs[alk]),
                "days": len(alb_days[alk]),
                "cover": cover_for_album(alk),
                "top_tracks": top_inner,
            }
        )

    # 8. Top Artists (all + tagged virtual flag) & Dual-mode Collaboration Network
    top_artists = []
    # Include top 18 overall + ensure enough creators and virtual singers for filter tabs
    artist_pool: list[str] = []
    seen_ak: set[str] = set()
    for ak, _ in art_sec.most_common(35):
        if ak not in seen_ak:
            seen_ak.add(ak)
            artist_pool.append(ak)
    for ak in artist_pool:
        fav_sk = art_songs[ak].most_common(1)[0][0] if art_songs[ak] else None
        fav_title = str(canonical_song_meta[fav_sk]["title"]) if fav_sk else ""
        top_artists.append(
            {
                "id": ak,
                "name": art_name(ak),
                "is_virtual": ak in VIRTUAL_SINGER_KEYS,
                "hours": round(art_sec[ak] / 3600.0, 2),
                "plays": int(art_plays[ak]),
                "tracks": len(art_songs[ak]),
                "days": len(art_days[ak]),
                "top_track": fav_title,
                "cover": cover_for_artist(ak),
            }
        )

    def build_network(
        pair_sec: FloatCounter[tuple[str, str]],
        pair_songs: dict[tuple[str, str], set[tuple[str, tuple[str, ...]]]],
        limit: int = 20,
    ) -> dict[str, object]:
        links_out = []
        nodes_map: dict[str, dict[str, object]] = {}
        for (a1, a2), secs in pair_sec.most_common(limit):
            if secs < 3600:
                continue
            links_out.append(
                {
                    "source": a1,
                    "target": a2,
                    "source_name": art_name(a1),
                    "target_name": art_name(a2),
                    "hours": round(secs / 3600.0, 1),
                    "tracks": len(pair_songs[(a1, a2)]),
                }
            )
            for ak in (a1, a2):
                if ak not in nodes_map:
                    nodes_map[ak] = {
                        "id": ak,
                        "name": art_name(ak),
                        "hours": round(art_sec[ak] / 3600.0, 1),
                        "cover": cover_for_artist(ak),
                    }
        return {"nodes": list(nodes_map.values()), "links": links_out}

    network_creators = build_network(co_artist_sec_creators, co_artist_songs_creators, limit=20)
    network_all = build_network(co_artist_sec_all, co_artist_songs_all, limit=18)

    # 9. Devices split & exclusives / crossovers
    cross_tracks = [sk for sk in song_sec if song_fb_sec[sk] >= 600 and song_salt_sec[sk] >= 600]
    cross_tracks.sort(key=lambda sk: min(song_fb_sec[sk], song_salt_sec[sk]), reverse=True)

    fb_only = [sk for sk in song_sec if song_salt_sec[sk] == 0]
    fb_only.sort(key=lambda sk: song_fb_sec[sk], reverse=True)

    salt_only = [sk for sk in song_sec if song_fb_sec[sk] == 0]
    salt_only.sort(key=lambda sk: song_salt_sec[sk], reverse=True)

    devices = {
        "fb2k": {
            "label": "foobar2000（电脑端）",
            "hours": round(fb_sum_h, 1),
            "union_hours": round(fb_union_h, 1),
            "plays": len(fb_events_year),
            "days": len({e.started_at.date() for e in fb_events_year}),
            "tracks": len({e.song_key for e in fb_events_year if e.song_key}),
            "start_date": fb_events_year[0].started_at.strftime("%Y-%m-%d")
            if fb_events_year
            else None,
            "end_date": fb_events_year[-1].started_at.strftime("%Y-%m-%d")
            if fb_events_year
            else None,
        },
        "salt": {
            "label": "椒盐音乐 Salt Player（手机端）",
            "hours": round(salt_sum_h, 1),
            "union_hours": round(salt_union_h, 1),
            "plays": len(salt_events_year),
            "days": len({e.started_at.date() for e in salt_events_year}),
            "tracks": len({e.song_key for e in salt_events_year if e.song_key}),
            "start_date": salt_events_year[0].started_at.strftime("%Y-%m-%d")
            if salt_events_year
            else None,
            "end_date": salt_events_year[-1].started_at.strftime("%Y-%m-%d")
            if salt_events_year
            else None,
            "orphan_events": salt_orphan_events,
        },
        "hourly_fb": [round(s / 3600.0, 2) for s in hour_fb_sec],
        "hourly_salt": [round(s / 3600.0, 2) for s in hour_salt_sec],
        "crossover_top": [serialize_song(sk) for sk in cross_tracks[:8]],
        "fb_only_top": [serialize_song(sk) for sk in fb_only[:6]],
        "salt_only_top": [serialize_song(sk) for sk in salt_only[:6]],
    }

    # 10. Daily Calendar (attach covers for top 60 most frequent daily-favorite songs to keep HTML compact)
    daily_top_freq: Counter[tuple[str, tuple[str, ...]]] = Counter()
    for _d, scnt in day_song_secs.items():
        if scnt:
            daily_top_freq[scnt.most_common(1)[0][0]] += 1
    daily_cover_allowed = {sk for sk, _ in daily_top_freq.most_common(65)} | set(pool_keys[:45])

    calendar_days = []
    cur_d = window_start
    while cur_d <= window_end:
        info = day_totals.get(cur_d)
        if info:
            top_sk = day_song_secs[cur_d].most_common(1)[0][0] if day_song_secs[cur_d] else None
            top_meta = canonical_song_meta.get(top_sk) if top_sk else None
            top_cid = cover_for_song(top_sk) if (top_sk and top_sk in daily_cover_allowed) else None
            calendar_days.append(
                {
                    "date": cur_d.isoformat(),
                    "wd": cur_d.weekday(),
                    "min": round(float(info["sec"]) / 60.0, 1),
                    "fb": round(float(info["fb"]) / 60.0, 1),
                    "salt": round(float(info["salt"]) / 60.0, 1),
                    "plays": int(info["plays"]),
                    "tracks": len(info["tracks"]),
                    "top_title": str(top_meta["title"]) if top_meta else "",
                    "top_artist": " / ".join(top_meta["artists"]) if top_meta else "",
                    "cover": top_cid,
                }
            )
        else:
            calendar_days.append(
                {
                    "date": cur_d.isoformat(),
                    "wd": cur_d.weekday(),
                    "min": 0.0,
                    "fb": 0.0,
                    "salt": 0.0,
                    "plays": 0,
                    "tracks": 0,
                    "top_title": "",
                    "top_artist": "",
                    "cover": None,
                }
            )
        cur_d += timedelta(days=1)

    # 11. Monthly & Seasonal
    monthly = []
    for m_idx in range(12):
        top_sk = month_song_sec[m_idx].most_common(1)[0][0] if month_song_sec[m_idx] else None
        top_alk = month_alb_sec[m_idx].most_common(1)[0][0] if month_alb_sec[m_idx] else None
        top_ak = month_art_sec[m_idx].most_common(1)[0][0] if month_art_sec[m_idx] else None
        top_song_obj = None
        if top_sk:
            sm = canonical_song_meta[top_sk]
            top_song_obj = {
                "title": str(sm["title"]),
                "artist": " / ".join(sm["artists"]) if sm["artists"] else "未知艺人",
                "minutes": round(month_song_sec[m_idx][top_sk] / 60.0, 1),
                "cover": cover_for_song(top_sk),
            }
        top_alb_obj = None
        if top_alk:
            top_alb_obj = {
                "album": alb_name(top_alk),
                "hours": round(month_alb_sec[m_idx][top_alk] / 3600.0, 1),
                "cover": cover_for_album(top_alk),
            }
        monthly.append(
            {
                "month": m_idx + 1,
                "label": f"{m_idx + 1} 月",
                "hours": round(month_sec[m_idx] / 3600.0, 1),
                "fb_hours": round(month_fb_sec[m_idx] / 3600.0, 1),
                "salt_hours": round(month_salt_sec[m_idx] / 3600.0, 1),
                "plays": month_plays[m_idx],
                "top_song": top_song_obj,
                "top_album": top_alb_obj,
                "top_artist": art_name(top_ak) if top_ak else "",
                "top_artist_hours": round(month_art_sec[m_idx][top_ak] / 3600.0, 1)
                if top_ak
                else 0.0,
            }
        )

    seasons = []
    for key, label, months_txt, m_nums, tagline in SEASON_DEFS:
        s_sec = 0.0
        s_songs: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
        s_albs: FloatCounter[str] = FloatCounter()
        s_hours = [0.0] * 24
        for ev in all_events:
            if ev.started_at.month in m_nums:
                s_sec += ev.seconds
                s_hours[ev.started_at.hour] += ev.seconds
                if ev.song_key:
                    s_songs[ev.song_key] += ev.seconds
                if ev.album:
                    s_albs[norm_text(ev.album)] += ev.seconds
        top_sk = s_songs.most_common(1)[0][0] if s_songs else None
        top_alk = s_albs.most_common(1)[0][0] if s_albs else None
        peak_h = max(range(24), key=lambda h: s_hours[h])
        seasons.append(
            {
                "key": key,
                "label": label,
                "months": months_txt,
                "tagline": tagline,
                "hours": round(s_sec / 3600.0, 1),
                "peak_hour": f"{peak_h:02d}:00",
                "top_song": {
                    "title": str(canonical_song_meta[top_sk]["title"]),
                    "artist": " / ".join(canonical_song_meta[top_sk]["artists"]) or "未知艺人",
                    "minutes": round(s_songs[top_sk] / 60.0, 1),
                    "cover": cover_for_song(top_sk),
                }
                if top_sk
                else None,
                "top_album": {
                    "album": alb_name(top_alk),
                    "hours": round(s_albs[top_alk] / 3600.0, 1),
                    "cover": cover_for_album(top_alk),
                }
                if top_alk
                else None,
            }
        )

    # 12. Rhythm & Extremes
    hourly_total = [round((hour_fb_sec[h] + hour_salt_sec[h]) / 3600.0, 2) for h in range(24)]
    peak_hour_idx = max(range(24), key=lambda h: hourly_total[h])
    weekday_hours = [round(s / 3600.0, 1) for s in weekday_sec]
    workday_avg = sum(weekday_sec[:5]) / 5.0 / 3600.0
    weekend_avg = sum(weekday_sec[5:]) / 2.0 / 3600.0

    # Extreme moments
    first_named = next((e for e in all_events if e.song_key is not None), all_events[0])
    last_named = next((e for e in reversed(all_events) if e.song_key is not None), all_events[-1])

    busiest_date = max(
        day_totals.keys(), key=lambda d: (day_union_hours.get(d, 0.0), float(day_totals[d]["sec"]))
    )
    busiest_info = day_totals[busiest_date]
    busiest_top_sk = day_song_secs[busiest_date].most_common(1)[0][0]

    # Deepest single-day obsession (song with max minutes on a single day)
    obsession_day: date | None = None
    obsession_sk: tuple[str, tuple[str, ...]] | None = None
    obsession_sec = 0.0
    obsession_plays = 0
    for d, scnt in day_song_secs.items():
        if not scnt:
            continue
        sk, secs = scnt.most_common(1)[0]
        if secs > obsession_sec:
            obsession_sec = secs
            obsession_day = d
            obsession_sk = sk
            obsession_plays = day_song_plays[d][sk]

    # Longest single track played at least 3 times
    long_cands = [
        (song_max_len[sk], sk)
        for sk in song_max_len
        if song_plays[sk] >= 3 and song_max_len[sk] >= 480
    ]
    long_cands.sort(reverse=True)
    longest_sk = long_cands[0][1] if long_cands else None

    # Latest night listening moment (00:00..04:59 latest clock time)
    night_events = [e for e in all_events if e.started_at.hour < 5 and e.song_key is not None]
    latest_night_ev = (
        max(
            night_events,
            key=lambda e: (
                e.started_at.hour * 3600 + e.started_at.minute * 60 + e.started_at.second,
                e.seconds,
            ),
        )
        if night_events
        else None
    )

    def event_card(ev: PlayEvent) -> dict[str, object]:
        return {
            "time": ev.started_at.strftime("%Y-%m-%d %H:%M"),
            "source": "电脑端" if ev.source == "fb2k" else "手机端",
            "title": ev.title or "未知曲目",
            "artist": " / ".join(ev.artists) if ev.artists else "未知艺人",
            "album": ev.album,
            "minutes": round(ev.seconds / 60.0, 1),
            "cover": cover_for_song(ev.song_key),
        }

    extremes = {
        "first_track": event_card(first_named),
        "latest_track": event_card(last_named),
        "busiest_day": {
            "date": busiest_date.isoformat(),
            "hours": round(day_union_hours.get(busiest_date, 0.0), 1),
            "cumulative_hours": round(float(busiest_info["sec"]) / 3600.0, 1),
            "plays": int(busiest_info["plays"]),
            "tracks": len(busiest_info["tracks"]),
            "top_title": str(canonical_song_meta[busiest_top_sk]["title"]),
            "top_artist": " / ".join(canonical_song_meta[busiest_top_sk]["artists"]) or "未知艺人",
            "cover": cover_for_song(busiest_top_sk),
        },
        "deepest_loop": {
            "date": obsession_day.isoformat() if obsession_day else "",
            "hours": round(obsession_sec / 3600.0, 2),
            "minutes": round(obsession_sec / 60.0, 1),
            "plays": int(obsession_plays),
            "est_loops": round(obsession_sec / song_max_len[obsession_sk])
            if (obsession_sk and song_max_len.get(obsession_sk, 0) > 10)
            else None,
            "title": str(canonical_song_meta[obsession_sk]["title"]) if obsession_sk else "",
            "artist": " / ".join(canonical_song_meta[obsession_sk]["artists"])
            if obsession_sk
            else "",
            "album": str(canonical_song_meta[obsession_sk]["album"]) if obsession_sk else "",
            "cover": cover_for_song(obsession_sk),
        },
        "longest_track": {
            "title": str(canonical_song_meta[longest_sk]["title"]),
            "artist": " / ".join(canonical_song_meta[longest_sk]["artists"]) or "未知艺人",
            "length_minutes": round(song_max_len[longest_sk] / 60.0, 1),
            "plays": int(song_plays[longest_sk]),
            "hours": round(song_sec[longest_sk] / 3600.0, 1),
            "cover": cover_for_song(longest_sk),
        }
        if longest_sk
        else None,
        "latest_night": event_card(latest_night_ev) if latest_night_ev else None,
    }

    rhythm = {
        "hourly_total": hourly_total,
        "peak_hour": peak_hour_idx,
        "weekday_labels": list(WEEKDAY_LABELS),
        "weekday_hours": weekday_hours,
        "weekday_plays": weekday_plays,
        "workday_daily_avg_hours": round(workday_avg, 1),
        "weekend_daily_avg_hours": round(weekend_avg, 1),
        "night_hours": round(night_sec_total / 3600.0, 1),
        "night_days": len(night_days),
        "night_top": [
            {
                "title": str(canonical_song_meta[sk]["title"]),
                "artist": " / ".join(canonical_song_meta[sk]["artists"]) or "未知艺人",
                "hours": round(s / 3600.0, 1),
                "minutes": round(s / 60.0, 1),
                "cover": cover_for_song(sk),
            }
            for sk, s in night_song_sec.most_common(6)
        ],
    }

    # 13. Salt Player Playlists Persona
    salt_events_by_sid: dict[str, list[PlayEvent]] = defaultdict(list)
    for ev in salt_events_year:
        if ev.salt_song_id:
            salt_events_by_sid[ev.salt_song_id].append(ev)

    playlists_out = []
    for pid, pname, _ in salt_playlists:
        sids = playlist_song_ids.get(pid, set())
        if not sids:
            continue
        p_sec = 0.0
        p_plays = 0
        played_sids = 0
        p_hours = [0.0] * 24
        p_song_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
        for sid in sids:
            evs = salt_events_by_sid.get(sid)
            if not evs:
                continue
            played_sids += 1
            for ev in evs:
                p_sec += ev.seconds
                p_plays += 1
                p_hours[ev.started_at.hour] += ev.seconds
                if ev.song_key:
                    p_song_sec[ev.song_key] += ev.seconds
        if p_plays == 0:
            continue
        peak_h = max(range(24), key=lambda h: p_hours[h])
        top3 = []
        for sk, s in p_song_sec.most_common(3):
            sm = canonical_song_meta[sk]
            top3.append(
                {
                    "title": str(sm["title"]),
                    "artist": " / ".join(sm["artists"]) or "未知艺人",
                    "minutes": round(s / 60.0, 1),
                    "cover": cover_for_song(sk),
                }
            )
        playlists_out.append(
            {
                "name": pname,
                "total_songs": len(sids),
                "played_songs": played_sids,
                "coverage_pct": round(played_sids / len(sids) * 100.0, 1),
                "hours": round(p_sec / 3600.0, 1),
                "plays": p_plays,
                "peak_hour": f"{peak_h:02d}:00",
                "top_tracks": top3,
            }
        )
    playlists_out.sort(key=lambda x: float(x["hours"]), reverse=True)

    # 14. Focus Library & Year-over-Year Evolution
    study_section = {
        "available": study_root is not None and study_root.exists() and study_sec_total > 0,
        "root": str(study_root) if study_root else "",
        "hours": round(study_sec_total / 3600.0, 1),
        "plays": study_plays,
        "days": len(study_days),
        "top_albums": [
            {
                "album": alb_name(alk),
                "hours": round(s / 3600.0, 1),
                "cover": cover_for_album(alk),
            }
            for alk, s in study_alb_sec.most_common(6)
        ],
        "top_tracks": [
            {
                "title": str(canonical_song_meta[sk]["title"]),
                "artist": " / ".join(canonical_song_meta[sk]["artists"]) or "未知艺人",
                "hours": round(s / 3600.0, 1),
                "cover": cover_for_song(sk),
            }
            for sk, s in study_song_sec.most_common(6)
        ],
    }

    # 2025 vs 2026 evolution (same fb2k source for fair YoY + full 2026 for new discoveries)
    prev_song_sec: FloatCounter[tuple[str, tuple[str, ...]]] = FloatCounter()
    prev_art_sec: FloatCounter[str] = FloatCounter()
    prev_song_meta: dict[tuple[str, tuple[str, ...]], tuple[str, tuple[str, ...]]] = {}
    prev_art_disp: dict[str, Counter[str]] = defaultdict(Counter)
    for ev in fb_events_prev:
        if ev.song_key:
            prev_song_sec[ev.song_key] += ev.seconds
            prev_song_meta.setdefault(ev.song_key, (ev.title, ev.artists))
        for a in ev.artists:
            ak = norm_text(a)
            if ak:
                prev_art_sec[ak] += ev.seconds
                prev_art_disp[ak][a] += 1

    new_songs_2026 = [
        serialize_song(sk)
        for sk, _ in song_sec.most_common(200)
        if prev_song_sec.get(sk, 0.0) < 60.0
    ][:8]

    new_artists_2026 = []
    for ak, s in art_sec.most_common(120):
        if prev_art_sec.get(ak, 0.0) < 600.0:  # < 10 min in 2025
            new_artists_2026.append(
                {
                    "name": art_name(ak),
                    "hours": round(s / 3600.0, 1),
                    "tracks": len(art_songs[ak]),
                    "cover": cover_for_artist(ak),
                }
            )
            if len(new_artists_2026) >= 8:
                break

    evergreen_songs = []
    for sk, s26 in song_sec.most_common(250):
        s25 = prev_song_sec.get(sk, 0.0)
        if s25 >= 1800.0 and s26 >= 1800.0:  # >= 30 min in both years
            obj = serialize_song(sk)
            obj["prev_minutes"] = round(s25 / 60.0, 1)
            evergreen_songs.append((min(s25, s26), obj))
    evergreen_songs.sort(key=lambda x: x[0], reverse=True)

    faded_songs = []
    for sk, s25 in prev_song_sec.most_common(150):
        s26 = song_sec.get(sk, 0.0)
        if s25 >= 3600.0 and s26 < 300.0:  # >= 1h in 2025, < 5m in 2026
            t_prev, a_prev = prev_song_meta[sk]
            fpath = salt_key_to_file.get(sk) or library.resolve_by_title(t_prev, a_prev)
            faded_songs.append(
                {
                    "title": t_prev,
                    "artist": " / ".join(a_prev) if a_prev else "未知艺人",
                    "prev_hours": round(s25 / 3600.0, 1),
                    "cur_minutes": round(s26 / 60.0, 1),
                    "cover": vault.get_cover_id(fpath, allow_sibling_fallback=True),
                }
            )
            if len(faded_songs) >= 6:
                break

    # Audio format & completion telemetry
    total_fmt_sec = sum(format_sec.values()) or 1.0
    lossless_sec = sum(format_sec.get(ext, 0.0) for ext in ("flac", "wav", "ape", "wv"))
    avg_completion = (
        round(sum(fb_completions) / len(fb_completions) * 100.0, 1) if fb_completions else None
    )
    full_play_rate = (
        round(sum(1 for c in fb_completions if c >= 0.85) / len(fb_completions) * 100.0, 1)
        if fb_completions
        else None
    )

    evolution = {
        "fb2k_years": [
            {
                "year": y_k,
                "hours": round(vals["seconds"] / 3600.0, 1),
                "plays": int(vals["plays"]),
            }
            for y_k, vals in sorted(fb_all_years_summary.items())
        ],
        "new_songs": new_songs_2026,
        "new_artists": new_artists_2026,
        "evergreen_songs": [obj for _, obj in evergreen_songs[:8]],
        "faded_songs": faded_songs,
        "audio_dna": {
            "lossless_pct": round(lossless_sec / total_fmt_sec * 100.0, 1),
            "formats": [
                {"ext": ext.upper(), "pct": round(s / total_fmt_sec * 100.0, 1)}
                for ext, s in format_sec.most_common(5)
            ],
            "fb_snapshot_count": fb_snapshot_count,
            "avg_completion_pct": avg_completion,
            "full_play_pct": full_play_rate,
            "seeked_pct": round(fb_seeked_count / fb_snapshot_count * 100.0, 1)
            if fb_snapshot_count
            else None,
        },
    }

    # Final overview metrics
    overview = {
        "year": year,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "window_days": total_window_days,
        "cumulative_hours": round(cum_h, 1),
        "union_hours": round(all_union_h, 1),
        "overlap_total_hours": round(cum_h - all_union_h, 1),
        "cross_device_overlap_hours": round(cross_overlap_h, 1),
        "salt_minute_overlap_hours": round(salt_self_overlap_h, 1),
        "daily_avg_hours": round(all_union_h / max(1, len(active_days_set)), 1),
        "total_plays": len(all_events),
        "unique_tracks": len(song_sec),
        "unique_artists": len(art_sec),
        "unique_albums": len(alb_sec),
        "active_days": len(active_days_set),
        "silent_days": silent_days,
        "longest_streak": best_streak,
        "longest_streak_start": best_streak_start.isoformat(),
        "longest_streak_end": best_streak_end.isoformat(),
    }

    lyrics_section = build_lyrics_section(
        song_sec=song_sec,
        song_plays=song_plays,
        canonical_song_meta=canonical_song_meta,
        cover_for_song=cover_for_song,
    )

    meta_out = {
        "generated_at": datetime.now(TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S +08:00"),
        "year": year,
        "salt_month_offset_applied": salt_month_offset,
        "fb2k_skipped_zero_segments": fb_skipped_zero,
        "library_roots": library.root_counts,
        "covers_unique_embedded": len(vault.entries),
        "covers_files_hit": vault.files_with_cover,
        "covers_files_tried": vault.files_tried,
        "cleaned_placeholder_albums": dict(cleaned_placeholder_counts.most_common(12)),
    }

    return {
        "meta": meta_out,
        "overview": overview,
        "palette_dna": palette_dna,
        "cover_mosaic": cover_mosaic,
        "devices": devices,
        "calendar": calendar_days,
        "track_spotlights": track_spotlights,
        "top_tracks": top_tracks,
        "top_albums": top_albums,
        "top_artists": top_artists,
        "artist_network": {
            "creators": network_creators,
            "all": network_all,
            "v_folder_singles_hours": round(v_folder_sec / 3600.0, 1),
            "v_folder_singles_tracks": len(v_folder_tracks),
        },
        "monthly": monthly,
        "seasons": seasons,
        "rhythm": rhythm,
        "extremes": extremes,
        "playlists": playlists_out,
        "study": study_section,
        "lyrics": lyrics_section,
        "evolution": evolution,
        "covers": vault.entries,
    }
