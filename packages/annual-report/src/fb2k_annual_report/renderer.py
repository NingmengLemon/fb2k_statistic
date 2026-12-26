"""Self-contained interactive HTML & Markdown annual listening report renderer."""
# ruff: noqa: E501, RUF001

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

TEMPLATE_PACKAGE = "fb2k_annual_report.templates"


def _read_template_text(filename: str) -> str:
    return resources.files(TEMPLATE_PACKAGE).joinpath(filename).read_text(encoding="utf-8")


def _safe_json_for_script(data: dict[str, Any]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return raw.replace("</", "<\\/")


def render_markdown_summary(data: dict[str, Any]) -> str:
    ov = data["overview"]
    dev = data["devices"]
    meta = data["meta"]
    spot = data["track_spotlights"]
    ext = data["extremes"]
    rhy = data["rhythm"]
    study = data["study"]
    evo = data["evolution"]

    lines: list[str] = [
        f"# {ov['year']} 年度听歌档案摘要",
        "",
        f"- 统计区间：`{ov['window_start']}` 至 `{ov['window_end']}`（共 {ov['window_days']} 天，UTC+8）",
        f"- 累计收听：**{ov['cumulative_hours']} 小时**（时间并集去重后 **{ov['union_hours']} 小时**，日均 **{ov['daily_avg_hours']} 小时**）",
        f"  - 电脑端 foobar2000：{dev['fb2k']['hours']} 小时（{dev['fb2k']['plays']:,} 次，{dev['fb2k']['days']} 天）",
    ]
    if dev["salt"]["plays"] > 0:
        lines.append(
            f"  - 手机端 Salt Player：{dev['salt']['hours']} 小时（{dev['salt']['plays']:,} 次，{dev['salt']['days']} 天，自 {dev['salt']['start_date']} 起）"
        )
        lines.append(
            f"  - 重叠拆解：跨端同时播放 {ov['cross_device_overlap_hours']} 小时，手机端分钟粒度内重叠 {ov['salt_minute_overlap_hours']} 小时"
        )
    lines.extend(
        [
            f"- 活跃天数：**{ov['active_days']} / {ov['window_days']} 天**（最长连续 **{ov['longest_streak']} 天**：{ov['longest_streak_start']} 至 {ov['longest_streak_end']}）",
            f"- 无声日：{', '.join(ov['silent_days']) if ov['silent_days'] else '无'}",
            f"- 听歌广度：**{ov['unique_tracks']:,}** 首曲目 / **{ov['unique_artists']:,}** 位音乐人 / **{ov['unique_albums']:,}** 张有效专辑",
            f"- 封面提取：已内嵌 **{meta['covers_unique_embedded']}** 张去重高清音频封面（命中 {meta['covers_files_hit']}/{meta['covers_files_tried']} 文件）",
            "",
            "## 年度焦点单曲",
            "",
            f"- **年度代表曲**：《{spot['signature']['title']}》 · {spot['signature']['artist_str']}（{spot['signature']['minutes']} 分钟 · {spot['signature']['plays']} 次 · {spot['signature']['days']} 天）",
            f"- **时长之最**：《{spot['hours_champion']['title']}》 · {spot['hours_champion']['artist_str']}（{spot['hours_champion']['minutes']} 分钟 · {spot['hours_champion']['plays']} 次 · {spot['hours_champion']['days']} 天）",
            f"- **最长情陪伴**：《{spot['days_champion']['title']}》 · {spot['days_champion']['artist_str']}（{spot['days_champion']['days']} 天 · {spot['days_champion']['plays']} 次 · {spot['days_champion']['minutes']} 分钟）",
            "",
            "## Top 10 年度单曲（按时长）",
            "",
            "| # | 曲目 | 音乐人 | 专辑 | 时长(分) | 次数 | 天数 |",
            "| --- | --- | --- | --- | ---: | ---: | ---: |",
        ]
    )
    by_hours = sorted(data["top_tracks"], key=lambda x: (-x["minutes"], -x["plays"]))[:10]
    for idx, t in enumerate(by_hours, 1):
        alb = t["album"] or "-"
        lines.append(
            f"| {idx} | {t['title']} | {t['artist_str']} | {alb} | {t['minutes']} | {t['plays']} | {t['days']} |"
        )

    lines.extend(
        [
            "",
            "## Top 10 年度专辑（已清洗无标签占位）",
            "",
            "| # | 专辑 | 音乐人 | 时长(小时) | 曲目数 | 天数 |",
            "| --- | --- | --- | ---: | ---: | ---: |",
        ]
    )
    for idx, a in enumerate(data["top_albums"][:10], 1):
        lines.append(
            f"| {idx} | {a['album']} | {a['artist']} | {a['hours']} | {a['tracks']} | {a['days']} |"
        )

    lines.extend(
        [
            "",
            "## Top 10 年度音乐人",
            "",
            "| # | 音乐人 | 时长(小时) | 曲目数 | 次数 | 代表曲 |",
            "| --- | --- | ---: | ---: | ---: | --- |",
        ]
    )
    for idx, a in enumerate(data["top_artists"][:10], 1):
        lines.append(
            f"| {idx} | {a['name']} | {a['hours']} | {a['tracks']} | {a['plays']} | {a['top_track']} |"
        )

    lines.extend(
        [
            "",
            "## 节律与高光时刻",
            "",
            f"- 听歌最高峰时段：**{rhy['peak_hour']:02d}:00**；深夜（00:00–05:00）累计 **{rhy['night_hours']} 小时**（{rhy['night_days']} 个夜晚）",
            f"- 年度第一首：`{ext['first_track']['time']}` 《{ext['first_track']['title']}》（{ext['first_track']['artist']}）",
            f"- 最新一首：`{ext['latest_track']['time']}` 《{ext['latest_track']['title']}》（{ext['latest_track']['artist']}）",
            f"- 最沉浸的一天：`{ext['busiest_day']['date']}` 真实并集 **{ext['busiest_day']['hours']} 小时**（双端累计 {ext['busiest_day']['cumulative_hours']} 小时，{ext['busiest_day']['plays']} 次），当日最爱《{ext['busiest_day']['top_title']}》",
            f"- 最深单曲循环：`{ext['deepest_loop']['date']}` 《{ext['deepest_loop']['title']}》单日 **{ext['deepest_loop']['hours']} 小时**",
        ]
    )
    if study["available"]:
        lines.append(
            f"- 专注曲库（`{study['root']}`）：累计 **{study['hours']} 小时**（{study['plays']} 次，{study['days']} 天）"
        )
    lyr = data.get("lyrics") or {}
    if lyr.get("available"):
        top_ly = lyr["top_lyricists"][0]["name"] if lyr.get("top_lyricists") else "-"
        top_cp = lyr["top_composers"][0]["name"] if lyr.get("top_composers") else "-"
        lines.append(
            f"- 歌词档案（由 `lemony-lrc-parser` 解析）：涵盖 **{lyr['tracks_with_lrc']:,}** 首带词曲目"
            f"（双语占比 **{lyr['bilingual_pct']}%**），全年流淌过约 **{lyr['experienced_chars']:,}** 字歌词；"
            f"年度作词 **{top_ly}** / 年度作曲 **{top_cp}**"
        )
    lines.append(
        f"- 音频规格：匹配曲库收听时长中无损格式占 **{evo['audio_dna']['lossless_pct']}%**"
    )
    if meta["cleaned_placeholder_albums"]:
        cleaned_str = ", ".join(
            f"{k}({v})" for k, v in list(meta["cleaned_placeholder_albums"].items())[:8]
        )
        lines.append(f"- 已清洗的手机端父目录占位专辑：{cleaned_str}")
    lines.append("")
    return "\n".join(lines)


def render_html_report(data: dict[str, Any]) -> str:
    """Assemble a self-contained single-file HTML report from package template resources."""
    year = str(data["overview"]["year"])
    html_tpl = _read_template_text("report.html")
    css_text = _read_template_text("report.css")
    js_text = _read_template_text("report.js")
    payload = _safe_json_for_script(data)
    return (
        html_tpl.replace("__YEAR__", year)
        .replace("__STYLE__", css_text)
        .replace("__DATA_JSON__", payload)
        .replace("__SCRIPT__", js_text)
    )


def write_reports(data: dict[str, Any], html_path: Path, md_path: Path | None = None) -> None:
    html_path.parent.mkdir(parents=True, exist_ok=True)
    html_content = render_html_report(data)
    with html_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(html_content)
    if md_path is not None:
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_content = render_markdown_summary(data)
        with md_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(md_content)
