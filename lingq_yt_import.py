#!/usr/bin/env python3
"""Batch YouTube-to-LingQ importer replicating LingQ Importer v3.0.0 logic."""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import getpass
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

try:
    import requests
except ImportError:
    print(
        "Missing dependency 'requests'. Install it with:\n  python -m pip install requests",
        file=sys.stderr,
    )
    sys.exit(1)

INNERTUBE_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
INNERTUBE_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 14) gzip",
}
LINGQ_IMPORT_URL = "https://www.lingq.com/api/v3/{lang}/lessons/import/"
API_KEY_FILE = Path(__file__).with_name("lingq_api_key.txt")
YT_API_KEY_FILE = Path(__file__).with_name("youtube_api_key.txt")
YT_DATA_API_URL = "https://www.googleapis.com/youtube/v3/videos"
BRAVE_PATHS = (
    Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / r"BraveSoftware\Brave-Browser\Application\brave.exe",
)
PUNCT_RE = re.compile(r"[.!?]")
RESULTS_FILE = Path("results.csv")
MANUAL_REPORT_FILE = Path("manual_import_report.txt")
VIDEO_TIMEOUT_SECONDS = 180
RATE_LIMIT_BACKOFFS = (60,)


class RateLimited(Exception):
    """Raised when YouTube returns HTTP 429 rate limiting."""


def is_youtube_url(url_or_id: str) -> bool:
    """Return True if the input is a YouTube URL (watch, shorts, live, youtu.be) or 11-char ID."""
    text = url_or_id.strip()
    if not text:
        return False
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return True
    parsed = urllib.parse.urlparse(text)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        return parse_video_id(text) is not None
    return False


def parse_video_id(url_or_id: str) -> str | None:
    """Extract a YouTube video ID from watch, youtu.be, shorts, or live URLs."""
    text = url_or_id.strip()
    if not text:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    parsed = urllib.parse.urlparse(text)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "youtu.be":
        part = parsed.path.strip("/").split("/")[0]
        return part or None
    if host.endswith("youtube.com"):
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return qs["v"][0]
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed"}:
            return parts[1]
    return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    parsed = urllib.parse.urlparse(text)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host == "youtu.be":
        part = parsed.path.strip("/").split("/")[0]
        return part or None
    if host.endswith("youtube.com"):
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return qs["v"][0]
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed"}:
            return parts[1]
    return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None


def expand_inputs(inputs: list[str]) -> list[str]:
    """Expand positional URLs and @file.txt references into a deduplicated URL list."""
    urls: list[str] = []
    seen: set[str] = set()
    for item in inputs:
        if item.startswith("@"):
            path = Path(item[1:])
            if not path.is_file():
                raise FileNotFoundError(f"Input file not found: {path}")
            lines = path.read_text(encoding="utf-8").splitlines()
            candidates = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
        else:
            candidates = [item.strip()]
        for c in candidates:
            if c not in seen:
                seen.add(c)
                urls.append(c)
    return urls


def load_api_key() -> str | None:
    """Load LingQ API key from LINGQ_API_KEY env var or sibling lingq_api_key.txt."""
    env_key = os.environ.get("LINGQ_API_KEY", "").strip()
    if env_key:
        return env_key
    if API_KEY_FILE.is_file():
        file_key = API_KEY_FILE.read_text(encoding="utf-8").strip()
        if file_key:
            return file_key
    return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None


def load_youtube_api_key(cli_key: str | None = None) -> str | None:
    """Load optional YouTube Data API v3 key from CLI, env, or youtube_api_key.txt."""
    if cli_key and cli_key.strip():
        return cli_key.strip()
    env_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if env_key:
        return env_key
    if YT_API_KEY_FILE.is_file():
        file_key = YT_API_KEY_FILE.read_text(encoding="utf-8").strip()
        if file_key:
            return file_key
    return None


def fetch_youtube_api_metadata(
    session: requests.Session,
    video_id: str,
    yt_api_key: str,
) -> dict[str, Any] | None:
    """Fetch snippet metadata (title, author, defaultAudioLanguage, thumbnail) via YouTube Data API v3."""
    try:
        resp = session.get(
            YT_DATA_API_URL,
            params={"part": "snippet", "id": video_id, "key": yt_api_key},
            timeout=15,
        )
        if not resp.ok:
            return None
        items = (resp.json() or {}).get("items") or []
        if not items:
            return None
        snippet = items[0].get("snippet") or {}
        thumbs = snippet.get("thumbnails") or {}
        best_thumb = None
        for q in ("maxres", "standard", "high", "medium", "default"):
            if q in thumbs and thumbs[q].get("url"):
                best_thumb = thumbs[q]["url"]
                break
        return {
            "title": snippet.get("title"),
            "author": snippet.get("channelTitle"),
            "shortDescription": snippet.get("description", ""),
            "defaultAudioLanguage": snippet.get("defaultAudioLanguage"),
            "image": best_thumb,
        }
    except requests.RequestException:
        return None


def open_in_browser(url: str) -> bool:
    """Open url in Brave (if installed on Windows) or OS default browser immediately."""
    if not url.startswith("https://www.lingq.com"):
        return False
    try:
        system = platform.system()
        if system == "Windows":
            for brave_exe in BRAVE_PATHS:
                if brave_exe.is_file():
                    subprocess.Popen([str(brave_exe), url])
                    return True
            os.startfile(url)  # type: ignore[attr-defined]
        elif system == "Darwin":
            subprocess.Popen(["open", url])
        else:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return webbrowser.open(url)


NON_LINGQ_FALLBACK_MAP: dict[str, tuple[str, str]] = {
    "eu": ("es", "Basque -> Spanish"),
    "gl": ("pt", "Galician -> Portuguese"),
    "ast": ("es", "Asturian -> Spanish"),
    "oc": ("fr", "Occitan -> French"),
    "co": ("it", "Corsican -> Italian"),
    "scn": ("it", "Sicilian -> Italian"),
    "yi": ("he", "Yiddish -> Hebrew"),
    "az": ("tr", "Azerbaijani -> Turkish"),
    "kk": ("ru", "Kazakh -> Russian"),
    "uz": ("tr", "Uzbek -> Turkish"),
}


def apply_lingq_fallback(lang: str) -> tuple[str, str | None]:
    """Map unsupported languages to their closest LingQ language, returning (target_lang, note)."""
    if lang in NON_LINGQ_FALLBACK_MAP:
        target, reason = NON_LINGQ_FALLBACK_MAP[lang]
        return target, f"fallback: {reason}"
    return lang, None


def map_yt_lang_to_lingq(yt_lang: str) -> str:
    """Map a YouTube caption languageCode to LingQ's language code."""
    if yt_lang in {"yue-Hant", "yue-HK", "yue"}:
        return "hk"
    if yt_lang in {"zh-Hant", "zh-HK", "zh-TW"}:
        return "zh-t"
    if yt_lang in {"zh-Hans", "zh-CN"}:
        return "zh"
    base = yt_lang.split("-")[0].lower()
    if base == "iw":
        return "he"
    if base == "fil":
        return "tl"
    return base


def normalize_lingq_lang(lang: str) -> str:
    """Normalize user-supplied LingQ language code."""
    low = lang.strip().lower()
    if low == "hrv":
        return "hr"
    if low == "srp":
        return "sr"
    return low


def fetch_player_info(session: requests.Session, video_id: str) -> dict[str, Any]:
    """Call YouTube InnerTube ANDROID player endpoint for metadata and caption tracks."""
    payload = {
        "videoId": video_id,
        "context": {
            "client": {
                "clientName": "ANDROID",
                "clientVersion": "20.10.38",
            }
        },
    }
    resp = session.post(INNERTUBE_URL, headers=INNERTUBE_HEADERS, json=payload, timeout=20)
    if resp.status_code == 429 or "<title>Sorry...</title>" in resp.text:
        raise RateLimited("YouTube player endpoint returned HTTP 429")
    resp.raise_for_status()
    return resp.json()


def json3_has_punctuation(json3_text: str) -> bool:
    """Require >= 20 punctuation marks ([.!?]) and >= 5% density across events."""
    try:
        data = json.loads(json3_text)
    except json.JSONDecodeError:
        return False
    events = data.get("events") or []
    if not events:
        return False
    punctuation_count = 0
    for event in events:
        if event.get("aAppend"):
            continue
        for seg in event.get("segs") or []:
            text = seg.get("utf8") or ""
            punctuation_count += len(PUNCT_RE.findall(text))
    density = punctuation_count / len(events)
    return punctuation_count >= 20 and density >= 0.05


def is_valid_ttml(ttml_text: str) -> bool:
    """Validate TTML XML has a <tt> root or <p> elements."""
    if not ttml_text or not ttml_text.strip():
        return False
    try:
        root = ET.fromstring(ttml_text)
    except ET.ParseError:
        return False
    tag_name = root.tag.split("}")[-1].lower()
    if tag_name == "tt":
        return True
    for elem in root.iter():
        if elem.tag.split("}")[-1].lower() == "p":
            return True
    return False


def clean_caption_url(base_url: str) -> str:
    """Strip fmt=srv3 query parameter matching extension behavior."""
    return base_url.replace("&fmt=srv3", "").replace("fmt=srv3&", "")


def has_subtitles(yt: dict[str, Any]) -> bool:
    """Return True if the YouTube player payload contains at least one caption track."""
    tracks = (
        (yt.get("captions") or {})
        .get("playerCaptionsTracklistRenderer", {})
        .get("captionTracks")
        or []
    )
    return len(tracks) > 0


def _detect_script_clue(text: str) -> str | None:
    """Infer a likely LingQ language code from Unicode script clues in title/description."""
    if not text:
        return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None
    if re.search(r"[\u3040-\u309f\u30a0-\u30ff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af\u1100-\u11ff]", text):
        return "ko"
    if re.search(r"[\u0590-\u05ff]", text):
        return "he"
    if re.search(r"[\u0600-\u06ff]", text):
        return "ar"
    if re.search(r"[\u0370-\u03ff]", text):
        return "el"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"
    if re.search(r"[\u10a0-\u10ff]", text):
        return "ka"
    if re.search(r"[\u0530-\u058f]", text):
        return "hy"
    if re.search(r"[\u0e00-\u0e7f]", text):
        return "th"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None


def detect_language_from_clues(
    yt: dict[str, Any],
    renderer: dict[str, Any],
) -> str | None:
    """Detect the video's spoken language from ASR tracks, audioTracks, and general metadata clues."""
    caption_tracks = renderer.get("captionTracks") or []
    if not caption_tracks:
        return None
    sorted_all = sorted(caption_tracks, key=lambda t: t.get("kind") == "asr")
    avail_codes = {map_yt_lang_to_lingq(t.get("languageCode", "")) for t in caption_tracks}
    details = yt.get("videoDetails") or {}

    # 1. Strong non-Latin script / diacritic clue in video title / channel author
    title_clue = _detect_script_clue(f"{details.get('title', '')} {details.get('author', '')}")
    if title_clue:
        if title_clue in avail_codes:
            return title_clue
        if title_clue == "zh":
            for zh_var in ("zh-t", "hk"):
                if zh_var in avail_codes:
                    return zh_var

    # 2. Original audio track -> linked default/primary caption track
    audio_tracks = renderer.get("audioTracks") or []
    default_audio_idx = renderer.get("defaultAudioTrackIndex")
    if isinstance(default_audio_idx, int) and 0 <= default_audio_idx < len(audio_tracks):
        audio_track = audio_tracks[default_audio_idx] or {}
        cap_idx = audio_track.get("defaultCaptionTrackIndex")
        if isinstance(cap_idx, int) and 0 <= cap_idx < len(caption_tracks):
            return map_yt_lang_to_lingq(caption_tracks[cap_idx].get("languageCode", ""))
        cap_indices = audio_track.get("captionTrackIndices") or []
        if cap_indices and isinstance(cap_indices[0], int) and 0 <= cap_indices[0] < len(caption_tracks):
            return map_yt_lang_to_lingq(caption_tracks[cap_indices[0]].get("languageCode", ""))

    # 3. True ASR track (vssId starting with "a.")
    vss_asr = [t for t in caption_tracks if (t.get("vssId") or "").startswith("a.")]
    if vss_asr:
        return map_yt_lang_to_lingq(vss_asr[0].get("languageCode", ""))

    # 4. General clues: microformat defaultAudioLanguage or script in description
    micro = (yt.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    audio_lang = micro.get("defaultAudioLanguage") or details.get("defaultAudioLanguage")
    if audio_lang:
        mapped = map_yt_lang_to_lingq(str(audio_lang))
        if mapped in avail_codes:
            return mapped

    desc_clue = _detect_script_clue(details.get("shortDescription", ""))
    if desc_clue and desc_clue in avail_codes:
        return desc_clue

    # 5. Fallback to first manual (or first available) track
    return map_yt_lang_to_lingq(sorted_all[0].get("languageCode", ""))


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None
    sorted_all = sorted(caption_tracks, key=lambda t: t.get("kind") == "asr")
    avail_codes = {map_yt_lang_to_lingq(t.get("languageCode", "")) for t in caption_tracks}
    details = yt.get("videoDetails") or {}

    # 1. Strong non-Latin script clue in video title / channel author (e.g., 小Lin说 -> zh)
    title_clue = _detect_script_clue(f"{details.get('title', '')} {details.get('author', '')}")
    if title_clue:
        if title_clue in avail_codes:
            return title_clue
        if title_clue == "zh":
            for zh_var in ("zh-t", "hk"):
                if zh_var in avail_codes:
                    return zh_var

    # 2. Original audio track -> linked default/primary caption track
    audio_tracks = renderer.get("audioTracks") or []
    default_audio_idx = renderer.get("defaultAudioTrackIndex")
    if isinstance(default_audio_idx, int) and 0 <= default_audio_idx < len(audio_tracks):
        audio_track = audio_tracks[default_audio_idx] or {}
        cap_idx = audio_track.get("defaultCaptionTrackIndex")
        if isinstance(cap_idx, int) and 0 <= cap_idx < len(caption_tracks):
            return map_yt_lang_to_lingq(caption_tracks[cap_idx].get("languageCode", ""))
        cap_indices = audio_track.get("captionTrackIndices") or []
        if cap_indices and isinstance(cap_indices[0], int) and 0 <= cap_indices[0] < len(caption_tracks):
            return map_yt_lang_to_lingq(caption_tracks[cap_indices[0]].get("languageCode", ""))

    # 2. True ASR track (vssId starting with "a.")
    vss_asr = [t for t in caption_tracks if (t.get("vssId") or "").startswith("a.")]
    if vss_asr:
        return map_yt_lang_to_lingq(vss_asr[0].get("languageCode", ""))

    # 3. General clues: microformat defaultAudioLanguage or script in title/description
    micro = (yt.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    audio_lang = micro.get("defaultAudioLanguage") or (yt.get("videoDetails") or {}).get("defaultAudioLanguage")
    if audio_lang:
        mapped = map_yt_lang_to_lingq(str(audio_lang))
        if mapped in avail_codes:
            return mapped

    details = yt.get("videoDetails") or {}
    clue_lang = _detect_script_clue(f"{details.get('title', '')} {details.get('shortDescription', '')}")
    if clue_lang and clue_lang in avail_codes:
        return clue_lang

    # 4. Fallback to first manual (or first available) track
    return map_yt_lang_to_lingq(sorted_all[0].get("languageCode", ""))


def pick_tracks(
    renderer: dict[str, Any],
    target_lang: str | None,
    yt: dict[str, Any] | None = None,
) -> tuple[str | None, list[dict[str, Any]]]:
    """Select matching caption tracks sorted with manual tracks before ASR."""
    caption_tracks = renderer.get("captionTracks") or []
    if not caption_tracks:
        return None, []
    sorted_all = sorted(caption_tracks, key=lambda t: t.get("kind") == "asr")
    if target_lang:
        norm_target = normalize_lingq_lang(target_lang)
        matched = [t for t in sorted_all if map_yt_lang_to_lingq(t.get("languageCode", "")) == norm_target]
        return norm_target, matched
    detected = detect_language_from_clues(yt or {}, renderer)
    if not detected:
        return None, []
    matched = [t for t in sorted_all if map_yt_lang_to_lingq(t.get("languageCode", "")) == detected]
    return detected, matched


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None, []
    sorted_all = sorted(caption_tracks, key=lambda t: t.get("kind") == "asr")
    if target_lang:
        norm_target = normalize_lingq_lang(target_lang)
        matched = [t for t in sorted_all if map_yt_lang_to_lingq(t.get("languageCode", "")) == norm_target]
        return norm_target, matched
    detected = detect_language_from_clues(yt or {}, renderer)
    if not detected:
        return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None, []
    matched = [t for t in sorted_all if map_yt_lang_to_lingq(t.get("languageCode", "")) == detected]
    return detected, matched


def fetch_subtitles(
    session: requests.Session,
    tracks: list[dict[str, Any]],
) -> tuple[str, str, bytes, str] | None:
    """Fetch best usable subtitles (json3 with punctuation for ASR, else ttml).

    Returns (filename, mime_type, raw_bytes, track_label) or None.
    """
    if not tracks:
        return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None

    primary = tracks[0]
    is_asr = primary.get("kind") == "asr"
    base_url = clean_caption_url(primary.get("baseUrl", ""))
    if not base_url:
        return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None

    if is_asr:
        json3_url = f"{base_url}&fmt=json3&xosf="
        try:
            r = session.get(json3_url, timeout=20)
            if r.status_code == 429 or "<title>Sorry...</title>" in r.text:
                raise RateLimited("YouTube caption endpoint returned HTTP 429 (json3)")
            if r.ok and r.text.strip() and json3_has_punctuation(r.text):
                return ("subs.json3", "application/json", r.text.encode("utf-8"), "asr-json3")
        except requests.RequestException:
            pass

        # Fallback: check if a manual track exists in the sorted list
        manual_tracks = [t for t in tracks if t.get("kind") != "asr"]
        if manual_tracks:
            primary = manual_tracks[0]
            is_asr = False
            base_url = clean_caption_url(primary.get("baseUrl", ""))

    ttml_url = f"{base_url}&fmt=ttml"
    try:
        r = session.get(ttml_url, timeout=20)
        if r.status_code == 429 or "<title>Sorry...</title>" in r.text:
            raise RateLimited("YouTube caption endpoint returned HTTP 429 (ttml)")
        if r.ok and is_valid_ttml(r.text):
            label = "asr-ttml" if is_asr else "manual-ttml"
            return ("subs.ttml", "application/ttml+xml", r.text.encode("utf-8"), label)
    except requests.RequestException:
        pass

    return None


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    cookies_browser: str = "brave",
) -> tuple[str, str, bytes, str] | None:
    """Fetch subtitles using yt-dlp (with browser cookies when configured)."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    lang_candidates = [lang]
    if lang == "he":
        lang_candidates.append("iw")
    elif lang == "tl":
        lang_candidates.append("fil")
    elif lang == "zh-t":
        lang_candidates.extend(["zh-Hant", "zh-TW", "zh-HK"])
    elif lang == "zh":
        lang_candidates.extend(["zh-Hans", "zh-CN"])

    with tempfile.TemporaryDirectory() as tmpdir:
        out_tpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            ",".join(lang_candidates),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if cookies_browser and cookies_browser.lower() != "none":
            cmd.extend(["--cookies-from-browser", cookies_browser])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None

        if proc.returncode != 0:
            return None

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp-{cookies_browser}-{ext}")
    return None


def upload_to_lingq(
    session: requests.Session,
    api_key: str,
    lang: str,
    video_id: str,
    title: str,
    image_url: str | None,
    sub_filename: str,
    sub_mime: str,
    sub_bytes: bytes,
    args: argparse.Namespace,
) -> tuple[bool, str]:
    """Upload lesson + subtitles to LingQ v3 import API with retries on 429/5xx."""
    url = LINGQ_IMPORT_URL.format(lang=lang)
    headers = {"Authorization": f"Token {api_key}"}
    data: dict[str, Any] = {
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": title[:120] if title else f"YouTube {video_id}",
        "source": "Chrome",
        "save": "true",
    }
    if image_url:
        data["external_image"] = image_url
    if args.level is not None:
        data["level"] = str(args.level)
    if args.tags:
        data["tags"] = ",".join(t.strip() for t in args.tags.split(",") if t.strip())
    if args.course is not None:
        data["collection"] = str(args.course)
    elif args.course_title:
        data["collection_title"] = args.course_title

    files = {"file": (sub_filename, sub_bytes, sub_mime)}

    last_err = ""
    for attempt in range(1, 4):
        try:
            resp = session.post(url, headers=headers, data=data, files=files, timeout=30)
            if resp.status_code in {429, 500, 502, 503, 504}:
                retry_after = float(resp.headers.get("Retry-After", 2 ** attempt))
                last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
                if attempt < 3:
                    time.sleep(min(retry_after, 15.0))
                    continue
                return False, last_err
            if 200 <= resp.status_code < 300:
                payload = resp.json()
                lesson_url = payload.get("lessonURL") or payload.get("url") or json.dumps(payload)
                return True, str(lesson_url)
            return False, f"HTTP {resp.status_code}: {resp.text[:400]}"
        except requests.RequestException as exc:
            last_err = str(exc)
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
    return False, last_err


def process_video(
    session: requests.Session,
    raw_input: str,
    api_key: str | None,
    args: argparse.Namespace,
) -> dict[str, str]:
    """Process one YouTube URL end-to-end and return a result record."""
    if not is_youtube_url(raw_input):
        return {"id": raw_input, "title": "", "lang": "", "track": "", "status": "SKIP (not a YouTube URL)"}
    video_id = parse_video_id(raw_input)
    if not video_id:
        return {"id": raw_input, "title": "", "lang": "", "track": "", "status": "SKIP (invalid URL)"}

    try:
        yt = fetch_player_info(session, video_id)
    except requests.RequestException as exc:
        return {"id": video_id, "title": "", "lang": "", "track": "", "status": f"ERROR (player fetch: {exc})"}

    video_details = yt.get("videoDetails") or {}
    if not video_details:
        playability = (yt.get("playabilityStatus") or {}).get("reason") or "no videoDetails"
        return {"id": video_id, "title": "", "lang": "", "track": "", "status": f"SKIP ({playability})"}

    title = video_details.get("title") or f"YouTube {video_id}"
    thumbs = (video_details.get("thumbnail") or {}).get("thumbnails") or []
    image_url = thumbs[-1].get("url") if thumbs else None

    yt_api_key = getattr(args, "yt_api_key", None)
    if yt_api_key:
        api_meta = fetch_youtube_api_metadata(session, video_id, yt_api_key)
        if api_meta:
            if api_meta.get("title"):
                title = api_meta["title"]
                video_details["title"] = api_meta["title"]
            if api_meta.get("author"):
                video_details["author"] = api_meta["author"]
            if api_meta.get("shortDescription"):
                video_details["shortDescription"] = api_meta["shortDescription"]
            if api_meta.get("defaultAudioLanguage"):
                video_details["defaultAudioLanguage"] = api_meta["defaultAudioLanguage"]
            if api_meta.get("image"):
                image_url = api_meta["image"]
            yt["videoDetails"] = video_details

    if not has_subtitles(yt):
        return {"id": video_id, "title": title, "lang": "", "track": "", "status": "SKIP (no subtitles)"}

    renderer = (yt.get("captions") or {}).get("playerCaptionsTracklistRenderer", {}) or {}
    caption_tracks = renderer.get("captionTracks") or []

    lang, matched_tracks = pick_tracks(renderer, args.lang, yt=yt)
    if not matched_tracks or not lang:
        avail = ", ".join(sorted({t.get("languageCode", "?") for t in caption_tracks}))
        return {"id": video_id, "title": title, "lang": args.lang or "", "track": "", "status": f"SKIP (no matching track; available: {avail})"}

    subs = None
    cookies_browser = getattr(args, "cookies_browser", "brave")
    upload_lang, _fallback_note = apply_lingq_fallback(lang)
    if getattr(args, "ytdlp", True):
        subs = fetch_subtitles_ytdlp(video_id, lang, cookies_browser=cookies_browser)
    if not subs:
        try:
            subs = fetch_subtitles(session, matched_tracks)
        except RateLimited:
            subs = fetch_subtitles_ytdlp(video_id, lang, cookies_browser=cookies_browser)
            if not subs:
                raise
    if not subs:
        return {"id": video_id, "title": title, "lang": upload_lang, "track": "", "status": "SKIP (empty/invalid subtitles)"}

    sub_filename, sub_mime, sub_bytes, track_label = subs

    if args.dry_run:
        out_dir = Path("out")
        out_dir.mkdir(parents=True, exist_ok=True)
        ext = sub_filename.split(".")[-1]
        out_path = out_dir / f"{video_id}.{ext}"
        out_path.write_bytes(sub_bytes)
        return {
            "id": video_id,
            "title": title,
            "lang": lang,
            "track": track_label,
            "status": f"DRY-RUN saved {out_path}",
        }

    assert api_key is not None
    ok, info = upload_to_lingq(
        session=session,
        api_key=api_key,
        lang=upload_lang,
        video_id=video_id,
        title=title,
        image_url=image_url,
        sub_filename=sub_filename,
        sub_mime=sub_mime,
        sub_bytes=sub_bytes,
        args=args,
    )
    if ok:
        if args.open:
            open_in_browser(info)
        return {"id": video_id, "title": title, "lang": upload_lang, "track": track_label, "status": info}
    return {"id": video_id, "title": title, "lang": upload_lang, "track": track_label, "status": f"ERROR ({info})"}


def load_previous_results(path: Path = RESULTS_FILE) -> dict[str, dict[str, str]]:
    """Load prior results.csv keyed by video ID."""
    if not path.is_file():
        return {}
    by_id: dict[str, dict[str, str]] = {}
    with path.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            vid = (row.get("id") or "").strip()
            if vid:
                by_id[vid] = row
    return by_id


def is_already_done(rec: dict[str, str]) -> bool:
    """Return True if a prior result indicates no retry is needed."""
    status = rec.get("status") or ""
    return status.startswith("https://") or status == "SKIP (no subtitles)"


def filter_resume_urls(
    urls: list[str],
    prev_by_id: dict[str, dict[str, str]],
) -> tuple[list[str], int]:
    """Filter out URLs already imported or confirmed to have no subtitles."""
    pending: list[str] = []
    skipped_done = 0
    for u in urls:
        vid = parse_video_id(u) or u
        prev = prev_by_id.get(vid)
        if prev and is_already_done(prev):
            skipped_done += 1
        else:
            pending.append(u)
    return pending, skipped_done


def merge_results(
    urls: list[str],
    prev_by_id: dict[str, dict[str, str]],
    new_by_id: dict[str, dict[str, str]],
) -> list[dict[str, str]]:
    """Merge previous and new result rows preserving the input URL order."""
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    for u in urls:
        vid = parse_video_id(u) or u
        if vid in seen:
            continue
        seen.add(vid)
        if vid in new_by_id:
            merged.append(new_by_id[vid])
        elif vid in prev_by_id:
            merged.append(prev_by_id[vid])
    for vid, row in prev_by_id.items():
        if vid not in seen:
            merged.append(row)
    return merged


def write_results_csv(rows: list[dict[str, str]], path: Path = RESULTS_FILE) -> None:
    """Persist results table to CSV."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "title", "lang", "track", "status"])
        writer.writeheader()
        writer.writerows(rows)


def write_manual_report(rows: list[dict[str, str]], path: Path = MANUAL_REPORT_FILE) -> int:
    """Write a report log of all videos not imported so the user can add them manually."""
    pending = [r for r in rows if not (r.get("status") or "").startswith("https://")]
    lines = [
        "# Manual Import Report",
        f"# Total not imported: {len(pending)}",
        "",
    ]
    for r in pending:
        vid = r.get("id", "")
        url = f"https://www.youtube.com/watch?v={vid}" if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else vid
        lang = r.get("lang") or "-"
        title = r.get("title") or "-"
        status = r.get("status") or "-"
        lines.append(f"{url} | {lang} | {status} | {title}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(pending)


def prompt_user_data(args: argparse.Namespace, api_key: str | None) -> str | None:
    """Interactive prompter for the user to enter their API key, URLs/file, language, and options."""
    print("=== LingQ YouTube Batch Importer Setup ===")
    if not args.dry_run and not api_key:
        print("Get your LingQ API key at: https://www.lingq.com/accounts/apikey/")
        entered = getpass.getpass("Enter your LingQ API key (input hidden): ").strip()
        if entered:
            api_key = entered
            save_choice = input(f"Save key locally to {API_KEY_FILE.name} (gitignored)? [y/N]: ").strip().lower()
            if save_choice in {"y", "yes"}:
                API_KEY_FILE.write_text(api_key, encoding="utf-8")
                print(f"Saved API key to {API_KEY_FILE.name}.")

    if not args.inputs:
        raw_src = input("Enter YouTube URL(s) or @file.txt (e.g. @urls.txt): ").strip()
        if raw_src:
            args.inputs = [tok for tok in re.split(r"[\s,]+", raw_src) if tok]

    if not args.lang:
        lang_in = input("Target LingQ language code (leave blank for auto-detect): ").strip()
        if lang_in:
            args.lang = lang_in

    if not args.course and not args.course_title:
        course_in = input("Course title (leave blank for default/none): ").strip()
        if course_in:
            args.course_title = course_in

    return api_key


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch export YouTube videos to LingQ.")
    parser.add_argument("inputs", nargs="*", help="YouTube URLs or @file.txt containing one URL per line.")
    parser.add_argument("--prompt", action="store_true", help="Run interactive setup prompter for API key and inputs.")
    parser.add_argument("--lang", help="Target LingQ language code (e.g., es, fr, ja). Auto-detected if omitted.")
    parser.add_argument("--course", type=int, help="Target LingQ collection/course ID.")
    parser.add_argument("--course-title", help="Target LingQ collection/course title.")
    parser.add_argument("--level", type=int, help="Lesson difficulty level integer.")
    parser.add_argument("--tags", help="Comma-separated list of tags.")
    parser.add_argument("--delay", type=float, default=20.0, help="Delay in seconds between videos (default: 20.0).")
    parser.add_argument("--yt-api-key", help="Optional YouTube Data API v3 key (or set YOUTUBE_API_KEY / youtube_api_key.txt).")
    parser.add_argument("--ytdlp", action="store_true", default=True, help="Use yt-dlp with browser cookies as primary subtitle fetcher (default: enabled).")
    parser.add_argument("--no-ytdlp", action="store_false", dest="ytdlp", help="Disable yt-dlp and use direct timedtext API first.")
    parser.add_argument("--cookies-browser", default="brave", help="Browser for yt-dlp --cookies-from-browser (default: brave; 'none' to disable).")
    parser.add_argument("--open", action="store_true", help="Open each imported lesson in the OS default browser immediately after import.")
    parser.add_argument("--resume", action="store_true", help="Skip videos already imported or marked no-subtitles in results.csv.")
    parser.add_argument("--max", type=int, dest="max_videos", help="Process at most N pending videos in this run.")
    parser.add_argument("--dry-run", action="store_true", help="Fetch subtitles and save to ./out/<id>.<ext> without uploading.")
    args = parser.parse_args()

    api_key = load_api_key()
    args.yt_api_key = load_youtube_api_key(getattr(args, "yt_api_key", None))
    if args.prompt or not args.inputs or (not args.dry_run and not api_key and sys.stdin.isatty()):
        api_key = prompt_user_data(args, api_key)

    if not args.inputs:
        print("No YouTube URLs or @file.txt provided. Run with --prompt or pass URLs.", file=sys.stderr)
        return 2

    if not args.dry_run and not api_key:
        print(
            "LingQ API key not found.\n"
            "1. Get your API key at: https://www.lingq.com/accounts/apikey/\n"
            f"2. Set LINGQ_API_KEY in your environment OR save it to:\n   {API_KEY_FILE}",
            file=sys.stderr,
        )
        return 2

    all_urls = expand_inputs(args.inputs)
    prev_by_id = load_previous_results() if args.resume else {}
    urls_to_run = all_urls
    if args.resume:
        urls_to_run, skipped_done = filter_resume_urls(all_urls, prev_by_id)
        print(f"Resume: skipping {skipped_done} already done; {len(urls_to_run)} remaining.", flush=True)

    if args.max_videos is not None and args.max_videos >= 0:
        urls_to_run = urls_to_run[: args.max_videos]

    session = requests.Session()
    new_by_id: dict[str, dict[str, str]] = {}

    for idx, u in enumerate(urls_to_run):
        vid = parse_video_id(u) or u
        rec: dict[str, str] | None = None
        deadline = time.monotonic() + VIDEO_TIMEOUT_SECONDS
        for rl_attempt in range(len(RATE_LIMIT_BACKOFFS) + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                rec = {
                    "id": vid,
                    "title": "",
                    "lang": "",
                    "track": "",
                    "status": f"SKIP (timeout >{VIDEO_TIMEOUT_SECONDS}s)",
                }
                break
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(process_video, session, u, api_key, args)
                    rec = fut.result(timeout=remaining)
                break
            except concurrent.futures.TimeoutError:
                rec = {
                    "id": vid,
                    "title": "",
                    "lang": "",
                    "track": "",
                    "status": f"SKIP (timeout >{VIDEO_TIMEOUT_SECONDS}s)",
                }
                break
            except RateLimited as exc:
                remaining_after = deadline - time.monotonic()
                if rl_attempt < len(RATE_LIMIT_BACKOFFS) and remaining_after > RATE_LIMIT_BACKOFFS[rl_attempt]:
                    wait_s = RATE_LIMIT_BACKOFFS[rl_attempt]
                    print(
                        f"[{idx + 1}/{len(urls_to_run)}] {vid} -> {exc}; waiting {wait_s}s before retry...",
                        flush=True,
                    )
                    time.sleep(wait_s)
                else:
                    rec = {
                        "id": vid,
                        "title": "",
                        "lang": "",
                        "track": "",
                        "status": f"SKIP (rate-limited >{VIDEO_TIMEOUT_SECONDS}s)",
                    }
                    break

        assert rec is not None
        new_by_id[rec["id"]] = rec
        print(
            f"[{idx + 1}/{len(urls_to_run)}] {rec['id']} | {rec['lang'] or '-'} | {rec['track'] or '-'} | {rec['title'][:50]} -> {rec['status']}",
            flush=True,
        )
        merged = merge_results(all_urls, prev_by_id, new_by_id)
        write_results_csv(merged)
        if idx < len(urls_to_run) - 1 and args.delay > 0:
            time.sleep(args.delay)

    final_rows = merge_results(all_urls, prev_by_id, new_by_id)
    write_results_csv(final_rows)
    manual_count = write_manual_report(final_rows)
    print(f"\nSummary written to {RESULTS_FILE} | Manual report ({manual_count} items) written to {MANUAL_REPORT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
