"""O(1) line-by-line streaming extractor for YouTube URLs and Markdown history dumps."""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Iterator

_YT_URL_RE = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/[^\s\)\]>\"']+|youtu\.be/[A-Za-z0-9_-]{11}[^\s\)\]>\"']*)"
)
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def parse_video_id(url_or_id: str) -> str | None:
    """Extract an 11-character YouTube video ID from a URL or bare ID."""
    text = url_or_id.strip()
    if not text:
        return None
    if _BARE_ID_RE.fullmatch(text):
        return text
    parsed = urllib.parse.urlparse(text)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "youtu.be":
        part = parsed.path.strip("/").split("/")[0]
        return part if _BARE_ID_RE.fullmatch(part) else None
    if host == "youtube.com" or host.endswith(".youtube.com"):
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            vid = qs["v"][0]
            return vid if _BARE_ID_RE.fullmatch(vid) else None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed"}:
            vid = parts[1]
            return vid if _BARE_ID_RE.fullmatch(vid) else None
    return None


def is_youtube_url(url_or_id: str) -> bool:
    """Return True if the input is a valid YouTube URL or 11-character video ID."""
    return parse_video_id(url_or_id) is not None


def canonical_url(video_id: str) -> str:
    """Return canonical YouTube watch URL without tracking parameters."""
    return f"https://www.youtube.com/watch?v={video_id}"


def iter_youtube_urls(inputs: list[str]) -> Iterator[str]:
    """Stream canonical, deduplicated YouTube URLs from CLI args, @files, or Markdown dumps."""
    seen: set[str] = set()
    for item in inputs:
        raw = item.strip()
        if not raw:
            continue
        if raw.startswith("@") or Path(raw).is_file():
            path = Path(raw[1:] if raw.startswith("@") else raw)
            if not path.is_file():
                raise FileNotFoundError(f"Input file not found: {path}")
            with path.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    for match in _YT_URL_RE.findall(stripped):
                        vid = parse_video_id(match)
                        if vid and vid not in seen:
                            seen.add(vid)
                            yield canonical_url(vid)
                    if _BARE_ID_RE.fullmatch(stripped) and stripped not in seen:
                        seen.add(stripped)
                        yield canonical_url(stripped)
        else:
            matches = _YT_URL_RE.findall(raw)
            if matches:
                for match in matches:
                    vid = parse_video_id(match)
                    if vid and vid not in seen:
                        seen.add(vid)
                        yield canonical_url(vid)
            else:
                vid = parse_video_id(raw)
                if vid and vid not in seen:
                    seen.add(vid)
                    yield canonical_url(vid)
