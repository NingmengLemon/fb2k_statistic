"""Read-only multi-root music library indexer, tag verifier, and embedded cover extractor."""

from __future__ import annotations

import base64
import colorsys
import hashlib
import io
import os
import re
import unicodedata
import urllib.parse
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image
from tinytag import TinyTag

AUDIO_EXTS = frozenset(
    {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac", ".wma", ".ape", ".wv"}
)
TRACK_NUM_PREFIX_RE = re.compile(r"^(?:\d{1,2}[-_])?\d{1,3}(?:\s*[\.\-_]\s*|\s+)(?=\S)")


def norm_text(value: str | None) -> str:
    """Normalize text for fuzzy cross-device matching."""
    return "".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def extract_palette(img: Image.Image) -> dict[str, Any]:
    """Extract a rich, pleasant dominant color palette from a cover image."""
    sample = img.convert("RGB").resize((48, 48), Image.Resampling.BILINEAR)
    quant = sample.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    raw_palette = quant.getpalette() or []
    counts = quant.getcolors() or []

    scored: list[tuple[float, tuple[int, int, int], float, float, float]] = []
    fallback_rgb = (212, 168, 106)
    max_count = 0
    for count, idx in counts:
        if not isinstance(idx, int):
            continue
        base = idx * 3
        if base + 2 >= len(raw_palette):
            continue
        r, g, b = raw_palette[base], raw_palette[base + 1], raw_palette[base + 2]
        if count > max_count:
            max_count = count
            fallback_rgb = (r, g, b)
        h, l_val, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
        if l_val < 0.08 or l_val > 0.94:
            weight = 0.05
        else:
            sat_boost = 0.25 + (s**1.35) * 2.4
            mid_boost = 1.0 - abs(l_val - 0.52) * 0.9
            weight = sat_boost * max(0.2, mid_boost)
        scored.append((count * weight, (r, g, b), h, l_val, s))

    if scored:
        scored.sort(key=lambda item: item[0], reverse=True)
        _, dom_rgb, dom_h, dom_l, dom_s = scored[0]
    else:
        dom_rgb = fallback_rgb
        dom_h, dom_l, dom_s = colorsys.rgb_to_hls(
            dom_rgb[0] / 255.0, dom_rgb[1] / 255.0, dom_rgb[2] / 255.0
        )

    accent_l = min(0.76, max(0.56, dom_l))
    accent_s = min(0.88, max(0.32, dom_s if dom_s > 0.12 else 0.18))
    ar, ag, ab = colorsys.hls_to_rgb(dom_h, accent_l, accent_s)
    accent_rgb = (int(ar * 255), int(ag * 255), int(ab * 255))

    glow_l = min(0.42, max(0.24, dom_l * 0.65))
    glow_s = min(0.85, max(0.25, dom_s))
    gr, gg, gb = colorsys.hls_to_rgb(dom_h, glow_l, glow_s)
    glow_rgb = (int(gr * 255), int(gg * 255), int(gb * 255))

    return {
        "primary": rgb_to_hex(dom_rgb),
        "accent": rgb_to_hex(accent_rgb),
        "glow": rgb_to_hex(glow_rgb),
        "hue": round(dom_h * 360.0, 1),
        "sat": round(dom_s, 3),
        "light": round(dom_l, 3),
    }


@dataclass(frozen=True, slots=True)
class TagSnippet:
    title: str
    artist: str
    album: str


class LibraryIndex:
    """Read-only index across one or more local music library roots."""

    def __init__(self, roots: Sequence[Path]) -> None:
        self.roots: list[Path] = [r for r in roots if r.exists() and r.is_dir()]
        self.root_set: set[Path] = {r.resolve() for r in self.roots}
        self.available = bool(self.roots)
        self.file_count = 0
        self.root_counts: dict[str, int] = {}
        self.ext_counts: dict[str, int] = defaultdict(int)
        # lower relative path without extension -> Path (primary root and .flac preferred)
        self.rel_index: dict[str, Path] = {}
        # lower stem -> list[Path]
        self.stem_index: dict[str, list[Path]] = defaultdict(list)
        # normalized title part (after " - " or full stem) -> list[Path]
        self.title_part_index: dict[str, list[Path]] = defaultdict(list)
        # directory -> list[Path] (for sibling cover fallback inside album folders)
        self.dir_files: dict[Path, list[Path]] = defaultdict(list)
        self._tag_cache: dict[Path, TagSnippet | None] = {}

        for root in self.roots:
            self._scan_root(root)

    def _scan_root(self, root: Path) -> None:
        count = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            dp = Path(dirpath)
            rel_dir = os.path.relpath(dirpath, root)
            rel_dir = "" if rel_dir == "." else rel_dir.replace("\\", "/")
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in AUDIO_EXTS:
                    continue
                count += 1
                self.file_count += 1
                self.ext_counts[ext] += 1
                full = dp / fn
                stem = os.path.splitext(fn)[0]
                rel_no_ext = (f"{rel_dir}/{stem}" if rel_dir else stem).casefold()
                existing = self.rel_index.get(rel_no_ext)
                if existing is None or (ext == ".flac" and existing.suffix.lower() != ".flac"):
                    self.rel_index[rel_no_ext] = full
                self.stem_index[stem.casefold()].append(full)
                if " - " in stem:
                    title_part = stem.split(" - ", 1)[1]
                    self.title_part_index[norm_text(title_part)].append(full)
                stripped_num = TRACK_NUM_PREFIX_RE.sub("", stem)
                if stripped_num and stripped_num != stem:
                    self.title_part_index[norm_text(stripped_num)].append(full)
                    if " - " in stripped_num:
                        after_dash = stripped_num.split(" - ", 1)[1]
                        self.title_part_index[norm_text(after_dash)].append(full)
                self.title_part_index[norm_text(stem)].append(full)
                self.dir_files[dp].append(full)
        self.root_counts[str(root)] = count

    def resolve_salt_path(self, raw_path: str | None) -> tuple[Path | None, str | None]:
        """Resolve a Salt Player path/SAF URI to a local library file and parent folder name."""
        if not raw_path:
            return None, None
        decoded = urllib.parse.unquote(raw_path)
        rel: str | None = None
        if "MusicLib/" in decoded:
            rel = decoded.rsplit("MusicLib/", 1)[1]
        elif "MusicLib\\" in decoded:
            rel = decoded.rsplit("MusicLib\\", 1)[1].replace("\\", "/")
        if rel:
            parts = [p for p in rel.split("/") if p]
            parent = parts[-2] if len(parts) >= 2 else "MusicLib"
            rel_no_ext = os.path.splitext(rel)[0].casefold()
            hit = self.rel_index.get(rel_no_ext)
            if hit:
                return hit, parent
            stem = os.path.splitext(os.path.basename(rel))[0].casefold()
            cands = self.stem_index.get(stem)
            if cands:
                return cands[0], parent
            return None, parent
        parent = Path(decoded).parent.name or None
        return None, parent

    def resolve_fb2k_path(self, path_str: str | None) -> Path | None:
        """Resolve a foobar2000 path identity to an existing local audio file."""
        if not path_str:
            return None
        p = Path(path_str)
        if p.suffix.lower() in AUDIO_EXTS and p.is_file():
            return p
        norm_p = path_str.replace("\\", "/")
        for root in self.roots:
            root_prefix = root.as_posix().rstrip("/") + "/"
            if norm_p.casefold().startswith(root_prefix.casefold()):
                rel = norm_p[len(root_prefix) :]
                rel_no_ext = os.path.splitext(rel)[0].casefold()
                hit = self.rel_index.get(rel_no_ext)
                if hit:
                    return hit
        # Also try matching by basename stem across all indexed roots
        stem = os.path.splitext(os.path.basename(norm_p))[0].casefold()
        cands = self.stem_index.get(stem)
        if cands:
            return cands[0]
        return None

    def resolve_by_title(
        self, title: str, artists: tuple[str, ...], album: str = ""
    ) -> Path | None:
        """Fallback lookup by normalized title, requiring artist or album verification."""
        cands = self.title_part_index.get(norm_text(title))
        if not cands:
            return None
        # Deduplicate preserving order
        uniq_cands: list[Path] = list(dict.fromkeys(cands))
        norm_arts = [norm_text(a) for a in artists if a and a.strip()]
        norm_alb = norm_text(album)

        # If target has neither artist nor album, only accept an unambiguous match
        if not norm_arts and not norm_alb:
            if len(uniq_cands) == 1:
                return uniq_cands[0]
            for cand in uniq_cands[:8]:
                tag = self.read_tags(cand)
                if tag and not tag.artist and not tag.album:
                    return cand
            return None

        # Pass 1: fast path/folder check (prefer both album & artist match, then either)
        best_path: Path | None = None
        best_score = 0
        for cand in uniq_cands[:12]:
            stem_n = norm_text(cand.stem)
            dir_n = norm_text(cand.parent.name) + " " + norm_text(cand.parent.parent.name)
            haystack = stem_n + " " + dir_n
            art_hit = bool(norm_arts and any(a in haystack for a in norm_arts))
            alb_hit = bool(norm_alb and len(norm_alb) >= 2 and norm_alb in dir_n)
            score = (2 if art_hit else 0) + (2 if alb_hit else 0)
            if score > best_score:
                best_score = score
                best_path = cand
        if best_path is not None and best_score >= 2:
            return best_path

        # Pass 2: verify embedded tags on candidate files (never blindly return cands[0])
        for cand in uniq_cands[:10]:
            tag = self.read_tags(cand)
            if tag is None:
                continue
            tag_alb = norm_text(tag.album)
            tag_art = norm_text(tag.artist)
            alb_ok = bool(
                norm_alb
                and tag_alb
                and (norm_alb == tag_alb or norm_alb in tag_alb or tag_alb in norm_alb)
            )
            art_ok = bool(norm_arts and tag_art and any(a in tag_art for a in norm_arts))
            if alb_ok or art_ok:
                return cand
        return None

    def read_tags(self, path: Path) -> TagSnippet | None:
        """Read basic audio tags (without decoding image) with caching."""
        if path in self._tag_cache:
            return self._tag_cache[path]
        try:
            tag = TinyTag.get(path, image=False)
            snippet = TagSnippet(
                title=(tag.title or "").strip(),
                artist=(tag.artist or "").strip(),
                album=(tag.album or "").strip(),
            )
        except Exception:
            snippet = None
        self._tag_cache[path] = snippet
        return snippet


class CoverVault:
    """Deduplicated embedded album art extractor with WebP compression and color analysis."""

    def __init__(self, library: LibraryIndex, max_size: int = 340, quality: int = 80) -> None:
        self.library = library
        self.max_size = max_size
        self.quality = quality
        self._path_to_id: dict[Path, str | None] = {}
        self._hash_to_id: dict[str, str] = {}
        self.entries: dict[str, dict[str, Any]] = {}
        self.files_tried = 0
        self.files_with_cover = 0

    def _read_embedded_bytes(self, path: Path) -> bytes | None:
        try:
            tag = TinyTag.get(path, image=True)
            img = tag.images.any if tag.images else None
            if img and img.data:
                return img.data
        except Exception:
            return None
        return None

    def get_cover_id(self, path: Path | None, allow_sibling_fallback: bool = False) -> str | None:
        """Extract and register embedded cover for a file path, returning its deduplicated ID."""
        if path is None or not path.is_file():
            return None
        if path in self._path_to_id:
            return self._path_to_id[path]

        self.files_tried += 1
        raw = self._read_embedded_bytes(path)
        if raw is None and allow_sibling_fallback:
            parent_res = path.parent.resolve()
            if parent_res not in self.library.root_set:
                for sib in self.library.dir_files.get(path.parent, ())[:6]:
                    if sib == path:
                        continue
                    raw = self._read_embedded_bytes(sib)
                    if raw is not None:
                        break
                if raw is None:
                    for name in (
                        "cover.jpg",
                        "cover.png",
                        "cover.jpeg",
                        "cover.webp",
                        "folder.jpg",
                        "folder.png",
                        "front.jpg",
                        "front.png",
                    ):
                        cand = path.parent / name
                        if cand.is_file():
                            try:
                                raw = cand.read_bytes()
                                break
                            except OSError:
                                pass

        if raw is None:
            self._path_to_id[path] = None
            return None

        self.files_with_cover += 1
        digest = hashlib.sha256(raw).hexdigest()[:12]
        if digest in self._hash_to_id:
            cid = self._hash_to_id[digest]
            self._path_to_id[path] = cid
            return cid

        try:
            with Image.open(io.BytesIO(raw)) as im:
                im = im.convert("RGB")
                palette = extract_palette(im)
                w, h = im.size
                if w > 0 and h > 0:
                    ratio = max(w, h) / min(w, h)
                    if ratio <= 1.18 and w != h:
                        side = min(w, h)
                        left = (w - side) // 2
                        top = (h - side) // 2
                        im = im.crop((left, top, left + side, top + side))
                im.thumbnail((self.max_size, self.max_size), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="WEBP", quality=self.quality, method=4)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            self._path_to_id[path] = None
            return None

        cid = f"c{len(self.entries) + 1:03d}"
        self._hash_to_id[digest] = cid
        self._path_to_id[path] = cid
        self.entries[cid] = {
            "uri": f"data:image/webp;base64,{b64}",
            **palette,
        }
        return cid
