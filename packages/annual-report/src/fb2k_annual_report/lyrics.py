"""LRC lyric analytics powered by lemony-lrc-parser.

Reads sidecar ``.lrc`` files strictly read-only, extracts songwriter credits,
language spectrum, weighted lyric motifs, and bilingual highlight excerpts for
the annual listening report.
"""
# ruff: noqa: RUF001

from __future__ import annotations

import contextlib
import io
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import lemony_lrc_parser as llp

from .library import norm_text

LyricLanguage = Literal["ja", "zh", "en", "other"]

_ROLE_TOKEN = (
    r"作[词詞]|填[词詞]|作[曲]|编[曲]|編[曲]|词曲|詞曲|词/曲|詞/曲|歌词|歌詞|"
    r"Lyricist|Lyrics|Words|Composer|Music|Composed\s+by|Arranger|Arrangement|"
    r"Vocal|Singer|演唱|原唱|混音|Mix|Mixing|Mastering|母带|制作人|Producer|"
    r"统筹|监制|和声|吉他|贝斯|鼓|弦乐|录音|出品|发行|OP|SP|企划|文案|画师|曲绘|PV|调教|调校"
)
# Require a real colon separator between roles and names so combined headers like
# "作词/作曲: 周杰伦" or "Lyrics/Music: John Doe" credit both roles accurately.
_CREDIT_LINE_RE = re.compile(
    rf"^\s*((?:{_ROLE_TOKEN})(?:\s*[/／、,&＆]\s*(?:{_ROLE_TOKEN}))*)\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)
_ROLE_SPLIT_RE = re.compile(r"\s*[/／、,&＆]\s*")
_LYRICIST_ROLES = frozenset(
    {"作词", "作詞", "填词", "填詞", "词曲", "詞曲", "词", "詞", "lyricist", "lyrics", "words"}
)
_COMPOSER_ROLES = frozenset({"作曲", "词曲", "詞曲", "曲", "composer", "music", "composed by"})
_CREDIT_NOISE = frozenset(
    {
        "",
        "-",
        "无",
        "無",
        "暂无",
        "未知",
        "纯音乐",
        "純音樂",
        "instrumental",
        "n/a",
        "none",
        "unknown",
        "群星",
    }
)
_CREDIT_SPLIT_RE = re.compile(r"\s*[/／、,&＆]\s*|\s+\+\s+")

# Curated cross-lingual poetic/musical motifs.
_POETIC_MOTIFS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("雨", ("雨", "rain", "rainy")),
    ("夜", ("夜", "晚", "midnight", "night")),
    ("星", ("星", "star", "stars", "starlight")),
    ("梦 / 夢", ("梦", "夢", "dream", "dreams")),
    ("世界", ("世界", "world")),
    ("未来", ("未来", "未來", "future")),
    ("光", ("光", "light", "shine")),
    ("风 / 風", ("风", "風", "wind", "breeze")),
    ("空 / 天空", ("天空", "青空", "星空", "夜空", "空", "sky")),
    ("海", ("海", "ocean", "sea")),
    ("夏", ("夏", "summer")),
    ("心", ("心", "heart")),
    ("声 / 聲", ("声音", "聲音", "声", "聲", "voice")),
    ("花", ("花", "桜", "樱", "flower", "bloom")),
    ("涙 / 泪", ("泪", "涙", "tears", "cry")),
    ("爱 / 愛", ("爱", "愛", "love")),
    ("时间 / 時", ("时间", "時間", "時代", "time")),
    ("记忆 / 記憶", ("记忆", "記憶", "memory", "memories")),
    ("月", ("月", "moon", "moonlight")),
    ("笑", ("笑", "smile", "laugh")),
    ("歌", ("歌", "song", "sing", "melody")),
    ("色", ("色", "color", "colour")),
    ("雪", ("雪", "snow")),
    ("孤独", ("孤独", "孤獨", "寂寞", "lonely", "alone")),
    ("奇迹 / 奇跡", ("奇迹", "奇跡", "miracle")),
    ("自由", ("自由", "free", "freedom")),
    ("秘密", ("秘密", "secret")),
    ("魔法", ("魔法", "magic")),
    ("告别 / さよなら", ("告别", "告別", "再见", "再見", "さよなら", "goodbye")),
    ("永远 / 永遠", ("永远", "永遠", "forever", "eternal")),
)

_EN_WORD_RE = re.compile(r"[a-zA-Z]{3,}")
_FILLER_LINE_RE = re.compile(
    r"^[\s\W_0-9♪♫~～ー…・]+$|"
    r"^(?:la|na|ah|oh|uh|ha|hm|yeah|woah|hey|da|ba|ra|pa|ya|\s|[!?,~～ー・])+$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ParsedLrcInfo:
    path: Path
    language: LyricLanguage
    line_count: int
    char_count: int
    has_bilingual: bool
    lyricists: tuple[str, ...]
    composers: tuple[str, ...]
    motifs: frozenset[str]
    excerpt: list[dict[str, str]]


@dataclass(slots=True)
class _CreatorBucket:
    seconds: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    display: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    songs: dict[str, dict[tuple[str, tuple[str, ...]], float]] = field(
        default_factory=lambda: defaultdict(dict)
    )

    def add(self, names: Sequence[str], sk: tuple[str, tuple[str, ...]], secs: float) -> None:
        for name in names:
            nk = norm_text(name)
            if not nk:
                continue
            self.seconds[nk] += secs
            self.display[nk][name] += 1
            self.songs[nk][sk] = self.songs[nk].get(sk, 0.0) + secs

    def top(
        self,
        canonical_song_meta: dict[tuple[str, tuple[str, ...]], dict[str, Any]],
        cover_for_song: Callable[[tuple[str, tuple[str, ...]] | None], str | None],
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for nk, secs in sorted(self.seconds.items(), key=lambda x: x[1], reverse=True)[:limit]:
            top_sk = max(self.songs[nk].items(), key=lambda x: x[1])[0]
            tmeta = canonical_song_meta[top_sk]
            out.append(
                {
                    "name": self.display[nk].most_common(1)[0][0],
                    "hours": round(secs / 3600.0, 1),
                    "tracks": len(self.songs[nk]),
                    "top_track": str(tmeta["title"]),
                    "cover": cover_for_song(top_sk),
                }
            )
        return out


def _format_artists(artists: Sequence[str]) -> str:
    return " / ".join(artists) if artists else "未知艺人"


def find_sidecar_lrc(audio_path: Path | None) -> Path | None:
    """Locate a same-stem ``.lrc`` file next to an audio file."""
    if audio_path is None:
        return None
    cand = audio_path.with_suffix(".lrc")
    if cand.is_file():
        return cand
    return None


def _cjk_readability_score(text: str) -> float:
    """Score decoded legacy CJK text so Shift-JIS Japanese beats GB18030 mojibake."""
    kana = 0
    common_han = 0
    rare_or_ext = 0
    for ch in text:
        cp = ord(ch)
        if 0x3040 <= cp <= 0x30FF:
            kana += 1
        elif 0x4E00 <= cp <= 0x9FA5:
            common_han += 1
        elif cp > 0x7F and not (0x3000 <= cp <= 0x303F or 0xFF00 <= cp <= 0xFFEF):
            rare_or_ext += 1
    # Genuine Japanese text contains abundant kana; GB18030 mojibake of Shift-JIS
    # produces mostly rare Hanzi with almost zero kana.
    return kana * 4.0 + common_han * 0.6 - rare_or_ext * 2.0


def _decode_lrc(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    # Compare legacy CJK encodings by readability rather than trusting gb18030 first,
    # because almost any Shift-JIS byte sequence decodes cleanly as GB18030 mojibake.
    candidates: list[tuple[float, str]] = []
    for enc in ("shift_jis", "gb18030", "utf-16"):
        try:
            decoded = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        candidates.append((_cjk_readability_score(decoded), decoded))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _parse_credit_line(text: str) -> tuple[tuple[str, ...], list[str]]:
    """Parse credit headers like ``作词/作曲: 周杰伦`` into ``(roles, names)``."""
    cleaned = text.strip()
    if not cleaned:
        return (), []
    m = _CREDIT_LINE_RE.match(cleaned)
    if not m:
        return (), []
    roles = tuple(
        part.strip().casefold() for part in _ROLE_SPLIT_RE.split(m.group(1)) if part.strip()
    )
    raw_names = m.group(2).strip()
    raw_names = re.sub(r"（[^）]*）|\([^)]*\)", "", raw_names).strip()
    names = [
        part.strip()
        for part in _CREDIT_SPLIT_RE.split(raw_names)
        if part.strip() and part.strip().casefold() not in _CREDIT_NOISE and len(part.strip()) <= 40
    ]
    return roles, names


def _detect_language(body_texts: list[str]) -> LyricLanguage:
    joined = "".join(body_texts)
    if not joined:
        return "other"
    kana = 0
    han = 0
    latin = 0
    for ch in joined:
        cp = ord(ch)
        if 0x3040 <= cp <= 0x30FF or 0x31F0 <= cp <= 0x31FF:
            kana += 1
        elif 0x4E00 <= cp <= 0x9FFF:
            han += 1
        elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            latin += 1
    total = kana + han + latin
    if total == 0:
        return "other"
    if kana >= 8 and (kana / total) >= 0.12:
        return "ja"
    if (han / total) >= 0.30:
        return "zh"
    if (latin / total) >= 0.40:
        return "en"
    return "other"


def _extract_motifs(body_texts: list[str]) -> frozenset[str]:
    joined = "\n".join(body_texts)
    lower = joined.casefold()
    en_tokens = set(_EN_WORD_RE.findall(lower))
    found: set[str] = set()
    for label, keywords in _POETIC_MOTIFS:
        for kw in keywords:
            if kw.isascii():
                if kw in en_tokens:
                    found.add(label)
                    break
            else:
                if kw in joined:
                    found.add(label)
                    break
    return frozenset(found)


def _format_ms(ms: int) -> str:
    total_sec = max(0, ms // 1000)
    minutes, seconds = divmod(total_sec, 60)
    return f"{minutes:02d}:{seconds:02d}"


def _pick_highlight_excerpt(
    body_lines: list[tuple[int, str, str | None]],
) -> list[dict[str, str]]:
    """Select 2-4 consecutive poetic lines near the heart of the song."""
    if not body_lines:
        return []
    n = len(body_lines)
    start_lo = max(0, int(n * 0.22))
    start_hi = max(start_lo + 1, int(n * 0.78))

    best_score = -1.0
    best_slice: list[tuple[int, str, str | None]] = body_lines[: min(3, n)]
    window = 3 if n >= 3 else n

    for idx in range(start_lo, max(start_lo + 1, start_hi - window + 1)):
        chunk = body_lines[idx : idx + window]
        if len(chunk) < window:
            continue
        if chunk[-1][0] - chunk[0][0] > 35_000:
            continue
        score = 0.0
        for _, txt, trans in chunk:
            if _FILLER_LINE_RE.match(txt):
                score -= 6.0
                continue
            tlen = len(txt)
            if 6 <= tlen <= 34:
                score += 4.0
            elif 4 <= tlen <= 48:
                score += 2.0
            else:
                score -= 1.0
            if trans:
                score += 2.5
            if any(kw in txt for _, kws in _POETIC_MOTIFS[:16] for kw in kws if not kw.isascii()):
                score += 1.2
        if score > best_score:
            best_score = score
            best_slice = chunk

    return [
        {
            "time": _format_ms(ts),
            "text": txt,
            "translation": trans or "",
        }
        for ts, txt, trans in best_slice
    ]


def parse_lrc_file(path: Path) -> ParsedLrcInfo | None:
    """Parse one LRC file using lemony-lrc-parser."""
    raw_text = _decode_lrc(path)
    if not raw_text or not raw_text.strip():
        return None
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink):
            lyrics, _report = llp.parse_with_report(raw_text)
    except Exception:
        return None

    lyricists: list[str] = []
    composers: list[str] = []
    body_lines: list[tuple[int, str, str | None]] = []
    bilingual_lines = 0
    char_count = 0

    for idx, line in enumerate(lyrics):
        main_text = line.text.strip()
        ref_texts = [ref.text.strip() for ref in line.reference_lines if ref.text.strip()]

        if idx < 12 or line.start <= 15_000:
            all_at_ts = [main_text, *ref_texts]
            any_credit = False
            non_credit: list[str] = []
            for candidate in all_at_ts:
                roles, names = _parse_credit_line(candidate)
                if roles:
                    any_credit = True
                    if any(r in _LYRICIST_ROLES for r in roles):
                        lyricists.extend(names)
                    if any(r in _COMPOSER_ROLES for r in roles):
                        composers.extend(names)
                elif candidate:
                    non_credit.append(candidate)
            if any_credit:
                if not non_credit:
                    continue
                main_text = non_credit[0]
                ref_texts = non_credit[1:]

        if not main_text:
            continue
        # Skip pure marker lines indicating instrumental audio
        if "纯音乐" in main_text and len(main_text) <= 16:
            continue

        trans = ref_texts[0] if ref_texts else None
        if trans:
            bilingual_lines += 1
        char_count += len(re.sub(r"\s+", "", main_text))
        body_lines.append((line.start, main_text, trans))

    if not body_lines:
        return None

    body_texts = [txt for _, txt, _ in body_lines]
    return ParsedLrcInfo(
        path=path,
        language=_detect_language(body_texts),
        line_count=len(body_lines),
        char_count=char_count,
        has_bilingual=bilingual_lines >= max(2, len(body_lines) // 4),
        lyricists=tuple(dict.fromkeys(lyricists)),
        composers=tuple(dict.fromkeys(composers)),
        motifs=_extract_motifs(body_texts),
        excerpt=_pick_highlight_excerpt(body_lines),
    )


def build_lyrics_section(
    *,
    song_sec: dict[tuple[str, tuple[str, ...]], float],
    song_plays: Counter[tuple[str, tuple[str, ...]]],
    canonical_song_meta: dict[tuple[str, tuple[str, ...]], dict[str, Any]],
    cover_for_song: Callable[[tuple[str, tuple[str, ...]] | None], str | None],
) -> dict[str, Any]:
    """Analyze sidecar LRC files for played tracks and build the Lyric Archives payload."""
    total_sec = sum(song_sec.values()) or 1.0

    parsed_by_path: dict[Path, ParsedLrcInfo | None] = {}
    parsed_by_song: dict[tuple[str, tuple[str, ...]], ParsedLrcInfo] = {}
    total_lrc_files_parsed = 0
    total_lrc_lines_parsed = 0

    for sk, secs in song_sec.items():
        if secs <= 0:
            continue
        meta = canonical_song_meta.get(sk)
        if not meta:
            continue
        fpath = meta.get("file")
        lrc_path = find_sidecar_lrc(fpath if isinstance(fpath, Path) else None)
        if lrc_path is None:
            continue
        if lrc_path not in parsed_by_path:
            info = parse_lrc_file(lrc_path)
            parsed_by_path[lrc_path] = info
            if info is not None:
                total_lrc_files_parsed += 1
                total_lrc_lines_parsed += info.line_count
        info = parsed_by_path[lrc_path]
        if info is not None:
            parsed_by_song[sk] = info

    if not parsed_by_song:
        return {"available": False}

    lang_sec: dict[str, float] = defaultdict(float)
    bilingual_tracks = 0
    experienced_lines = 0
    experienced_chars = 0

    lyricist_bucket = _CreatorBucket()
    composer_bucket = _CreatorBucket()
    motif_weight: dict[str, float] = defaultdict(float)
    motif_tracks: dict[str, list[tuple[float, tuple[str, tuple[str, ...]]]]] = defaultdict(list)

    for sk, secs in song_sec.items():
        info = parsed_by_song.get(sk)
        if info is None:
            lang_sec["instrumental"] += secs
            continue
        lang_sec[info.language] += secs
        if info.has_bilingual:
            bilingual_tracks += 1
        plays = max(1, int(song_plays.get(sk, 1)))
        experienced_lines += info.line_count * plays
        experienced_chars += info.char_count * plays

        lyricist_bucket.add(info.lyricists, sk, secs)
        composer_bucket.add(info.composers, sk, secs)

        w = math.sqrt(max(1.0, secs / 60.0))
        for motif in info.motifs:
            motif_weight[motif] += w
            motif_tracks[motif].append((secs, sk))

    lang_labels = (
        ("ja", "日语人声", "#e57f84"),
        ("zh", "华语人声", "#e8b86d"),
        ("en", "英语 / 外语", "#6ca9e8"),
        ("other", "其他语种", "#a88ee6"),
        ("instrumental", "纯音乐 / 无歌词", "#5ec2b7"),
    )
    language_spectrum = [
        {
            "key": key,
            "label": label,
            "color": color,
            "hours": round(lang_sec.get(key, 0.0) / 3600.0, 1),
            "pct": round(lang_sec.get(key, 0.0) / total_sec * 100.0, 1),
        }
        for key, label, color in lang_labels
        if lang_sec.get(key, 0.0) > 0
    ]

    motif_cloud = []
    for motif, weight in sorted(motif_weight.items(), key=lambda x: x[1], reverse=True):
        tlist = sorted(motif_tracks[motif], key=lambda x: x[0], reverse=True)
        if len(tlist) < 3 and len(parsed_by_song) >= 5:
            continue
        samples = []
        for s_sec, sk in tlist[:3]:
            tm = canonical_song_meta[sk]
            samples.append(
                {
                    "title": str(tm["title"]),
                    "artist": _format_artists(tm["artists"]),
                    "minutes": round(s_sec / 60.0, 1),
                    "cover": cover_for_song(sk),
                }
            )
        motif_cloud.append(
            {
                "word": motif,
                "weight": round(weight, 2),
                "tracks": len(tlist),
                "samples": samples,
            }
        )
        if len(motif_cloud) >= 20:
            break

    postcards = []
    for sk, secs in sorted(song_sec.items(), key=lambda x: x[1], reverse=True):
        info = parsed_by_song.get(sk)
        if info is None or not info.excerpt:
            continue
        tm = canonical_song_meta[sk]
        postcards.append(
            {
                "title": str(tm["title"]),
                "artist": _format_artists(tm["artists"]),
                "album": str(tm["album"]) if tm["album"] else "",
                "minutes": round(secs / 60.0, 1),
                "plays": int(song_plays.get(sk, 1)),
                "language": info.language,
                "has_bilingual": info.has_bilingual,
                "lyricists": list(info.lyricists[:3]),
                "composers": list(info.composers[:3]),
                "excerpt": info.excerpt,
                "cover": cover_for_song(sk),
            }
        )
        if len(postcards) >= 12:
            break

    wordy_candidates = [
        (info.char_count, info.line_count, sk)
        for sk, info in parsed_by_song.items()
        if song_sec.get(sk, 0.0) >= 180.0
    ]
    wordy_candidates.sort(reverse=True)
    wordiest = None
    if wordy_candidates:
        chars, lines, wsk = wordy_candidates[0]
        wm = canonical_song_meta[wsk]
        wordiest = {
            "title": str(wm["title"]),
            "artist": _format_artists(wm["artists"]),
            "chars": chars,
            "lines": lines,
            "minutes": round(song_sec[wsk] / 60.0, 1),
            "cover": cover_for_song(wsk),
        }

    inst_candidates = [
        (secs, sk) for sk, secs in song_sec.items() if sk not in parsed_by_song and secs > 0
    ]
    inst_candidates.sort(reverse=True)
    top_instrumental = None
    if inst_candidates:
        isec, isk = inst_candidates[0]
        im = canonical_song_meta[isk]
        top_instrumental = {
            "title": str(im["title"]),
            "artist": _format_artists(im["artists"]),
            "minutes": round(isec / 60.0, 1),
            "cover": cover_for_song(isk),
        }

    return {
        "available": True,
        "tracks_with_lrc": len(parsed_by_song),
        "bilingual_tracks": bilingual_tracks,
        "bilingual_pct": round(bilingual_tracks / len(parsed_by_song) * 100.0, 1),
        "experienced_lines": experienced_lines,
        "experienced_chars": experienced_chars,
        "files_parsed": total_lrc_files_parsed,
        "lines_parsed": total_lrc_lines_parsed,
        "language_spectrum": language_spectrum,
        "top_lyricists": lyricist_bucket.top(canonical_song_meta, cover_for_song),
        "top_composers": composer_bucket.top(canonical_song_meta, cover_for_song),
        "motif_cloud": motif_cloud,
        "postcards": postcards,
        "wordiest_track": wordiest,
        "top_instrumental": top_instrumental,
    }
