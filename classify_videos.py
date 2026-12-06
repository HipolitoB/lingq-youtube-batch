#!/usr/bin/env python3
"""Audit and classify YouTube links by language, music-video status, and subtitle availability."""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import requests

import lingq_yt_import as imp

OUT_REPORT = Path("classified_report.txt")
MUSIC_TITLE_RE = re.compile(
    r"(\[mv\]|\bofficial\s*(music\s*)?video\b|\baudio\s*oficial\b|\bcm\s*vivo\b|\blyrics\b|\bdrum\s*solo\b)",
    re.IGNORECASE,
)


def is_music_video(yt: dict[str, Any]) -> bool:
    """Detect whether a YouTube video is a music video / topic track."""
    micro = (yt.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    if (micro.get("category") or "").lower() == "music":
        return True
    details = yt.get("videoDetails") or {}
    if details.get("musicVideoType"):
        return True
    author = details.get("author") or ""
    if author.endswith(" - Topic"):
        return True
    title = details.get("title") or ""
    if MUSIC_TITLE_RE.search(title):
        return True
    return False


def classify_all(urls: list[str]) -> dict[str, list[dict[str, str]]]:
    """Fetch player metadata for all URLs and classify into buckets."""
    session = requests.Session()
    buckets: dict[str, list[dict[str, str]]] = defaultdict(list)

    for idx, u in enumerate(urls, 1):
        vid = imp.parse_video_id(u) or u
        url = f"https://www.youtube.com/watch?v={vid}"
        try:
            yt = imp.fetch_player_info(session, vid)
        except Exception as exc:
            buckets["FETCH_ERROR"].append({"id": vid, "url": url, "lang": "-", "title": "", "reason": str(exc)})
            continue

        play = yt.get("playabilityStatus") or {}
        details = yt.get("videoDetails") or {}
        if not details or play.get("status") not in {None, "OK"}:
            reason = play.get("reason") or play.get("status") or "Unavailable"
            buckets["UNAVAILABLE_OR_REMOVED"].append({"id": vid, "url": url, "lang": "-", "title": details.get("title", ""), "reason": reason})
            continue

        title = details.get("title") or f"YouTube {vid}"
        renderer = (yt.get("captions") or {}).get("playerCaptionsTracklistRenderer", {}) or {}
        has_subs = imp.has_subtitles(yt)
        raw_lang = imp.detect_language_from_clues(yt, renderer) if has_subs else (imp._detect_script_clue(f"{title} {details.get('author', '')}") or "-")
        lang, fb_note = imp.apply_lingq_fallback(raw_lang) if raw_lang != "-" else ("-", None)
        music = is_music_video(yt)

        if fb_note:
            buckets["LANGUAGE_FALLBACK_MAPPINGS"].append({"id": vid, "url": url, "lang": f"{raw_lang}->{lang}", "title": title, "reason": fb_note})

        if music:
            buckets["MUSIC_VIDEO"].append({"id": vid, "url": url, "lang": lang or "-", "title": title, "reason": "Music category/clue"})
        elif not has_subs:
            buckets["NO_SUBTITLES"].append({"id": vid, "url": url, "lang": lang or "-", "title": title, "reason": "No captionTracks"})
        else:
            buckets["READY_WITH_SUBTITLES"].append({"id": vid, "url": url, "lang": lang or "-", "title": title, "reason": "OK"})

        if idx % 25 == 0 or idx == len(urls):
            print(f"[{idx}/{len(urls)}] classified...", flush=True)

    return buckets


def write_report(buckets: dict[str, list[dict[str, str]]], path: Path = OUT_REPORT) -> None:
    """Write classified_report.txt grouped by error/classification."""
    lines: list[str] = [
        "# Classified YouTube Video Report",
        "",
        "## LANGUAGE_FALLBACK_POLICY",
        "Languages without a dedicated LingQ section are mapped to their closest linguistic/geographic LingQ language:",
        *(f"- {src} -> {dst} ({desc})" for src, (dst, desc) in imp.NON_LINGQ_FALLBACK_MAP.items()),
        "",
    ]
    order = ["LANGUAGE_FALLBACK_MAPPINGS", "MUSIC_VIDEO", "NO_SUBTITLES", "UNAVAILABLE_OR_REMOVED", "FETCH_ERROR", "READY_WITH_SUBTITLES"]
    for key in order:
        items = buckets.get(key, [])
        lines.append(f"## {key} ({len(items)})")
        if key == "READY_WITH_SUBTITLES":
            lang_counts = Counter(i["lang"] for i in items)
            lines.append("Languages: " + ", ".join(f"{k}={v}" for k, v in lang_counts.most_common()))
        for it in items:
            lines.append(f"{it['url']} | {it['lang']} | {it['reason']} | {it['title']}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Classify YouTube URLs by language, music status, and subtitles.")
    parser.add_argument("inputs", nargs="*", default=["@urls.txt"], help="YouTube URLs or @file.txt (default: @urls.txt).")
    args = parser.parse_args()
    urls = imp.expand_inputs(args.inputs)
    buckets = classify_all(urls)
    write_report(buckets)
    for k, v in buckets.items():
        print(f"{k}: {len(v)}")
    print(f"Report written to {OUT_REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
