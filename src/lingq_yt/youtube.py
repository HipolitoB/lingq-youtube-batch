"""Targeted YouTube metadata & subtitle fetcher with track-mismatch guard."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

from .auth import AuthConfig, AuthMode
from .language import (
    NON_LINGQ_FALLBACK_MAP,
    LanguageLock,
    apply_lingq_fallback,
    detect_title_language,
    map_yt_lang_to_lingq,
)
from .lingq import SUPPORTED_LINGQ_LANGS
from .models import ErrorCode
from .rate_guard import SUBPROCESS_TIMEOUT_SEC

INNERTUBE_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
INNERTUBE_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 14) gzip",
}
MAX_SUBTITLE_BYTES = 512 * 1024  # 512 KB cap

_MUSIC_TITLE_RE = re.compile(
    r"(\[mv\]|\bofficial\s*(music\s*)?video\b|\baudio\s*oficial\b|\bcm\s*vivo\b|\blyrics\b|\bdrum\s*solo\b)",
    re.IGNORECASE,
)


class RateLimited429(Exception):
    """Raised when YouTube returns HTTP 429."""


class SubtitleFetchError(Exception):
    """Raised when yt-dlp fails to fetch subtitles despite tracks existing."""


def _detect_js_runtime() -> str | None:
    """Return the first available JS runtime name supported by yt-dlp."""
    for runtime in ("deno", "node", "bun"):
        if shutil.which(runtime):
            return runtime
    return None


def fetch_player_info_ytdlp(video_id: str) -> dict[str, Any]:
    """Fallback metadata/captions lookup via yt-dlp --dump-single-json."""
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--dump-single-json",
        "--skip-download",
        "--no-warnings",
    ]
    js_runtime = _detect_js_runtime()
    if js_runtime:
        cmd.extend(["--js-runtimes", js_runtime])
    cmd.append(f"https://www.youtube.com/watch?v={video_id}")

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return {"playabilityStatus": {"status": "ERROR", "reason": "yt-dlp metadata timed out"}}
    if proc.returncode != 0:
        err_low = (proc.stderr or "").lower()
        if "429" in err_low or "too many requests" in err_low:
            raise RateLimited429("yt-dlp metadata fallback hit HTTP 429")
        return {
            "playabilityStatus": {"status": "ERROR", "reason": (proc.stderr or "yt-dlp failed")[:200]},
        }
    info = json.loads(proc.stdout or "{}")
    tracks: list[dict[str, Any]] = []
    for code in (info.get("subtitles") or {}).keys():
        tracks.append({"languageCode": code})
    for code in (info.get("automatic_captions") or {}).keys():
        tracks.append({"languageCode": code, "kind": "asr"})
    thumbs = [{"url": info["thumbnail"]}] if info.get("thumbnail") else []
    categories = info.get("categories") or []
    return {
        "playabilityStatus": {"status": "OK"},
        "videoDetails": {
            "title": info.get("title") or "",
            "author": info.get("uploader") or info.get("channel") or "",
            "thumbnail": {"thumbnails": thumbs},
        },
        "microformat": {
            "playerMicroformatRenderer": {
                "category": categories[0] if categories else "",
                "defaultAudioLanguage": info.get("language") or "",
            }
        },
        "captions": {"playerCaptionsTracklistRenderer": {"captionTracks": tracks}},
    }


def fetch_player_info(session: requests.Session, video_id: str) -> dict[str, Any]:
    """Fetch videoDetails and captionTracks from YouTube InnerTube ANDROID client."""
    payload = {
        "videoId": video_id,
        "context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38"}},
    }
    resp: requests.Response | None = None
    for attempt in range(2):
        try:
            resp = session.post(INNERTUBE_URL, headers=INNERTUBE_HEADERS, json=payload, timeout=20)
            break
        except requests.RequestException:
            if attempt == 0:
                time.sleep(1.5)
                continue
            return fetch_player_info_ytdlp(video_id)
    assert resp is not None
    if resp.status_code == 429 or "<title>Sorry...</title>" in resp.text:
        time.sleep(2.0)
        return fetch_player_info_ytdlp(video_id)
    resp.raise_for_status()
    return resp.json()


def is_music_video(yt: dict[str, Any]) -> bool:
    """Detect music videos / Topic tracks."""
    micro = (yt.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    if (micro.get("category") or "").lower() == "music":
        return True
    details = yt.get("videoDetails") or {}
    if details.get("musicVideoType"):
        return True
    if (details.get("author") or "").endswith(" - Topic"):
        return True
    return bool(_MUSIC_TITLE_RE.search(details.get("title") or ""))


def sub_langs_for(lang: str) -> str:
    """Expand LingQ language code to yt-dlp --sub-langs list."""
    if lang == "zh":
        return "zh,zh-Hans,zh-Hant,zh-CN,zh-TW,zh-HK"
    if lang == "zh-t":
        return "zh-Hant,zh-TW,zh-HK,zh"
    if lang == "he":
        return "he,iw"
    if lang == "tl":
        return "tl,fil"
    return lang


def check_track_mismatch(
    lock: LanguageLock,
    caption_tracks: list[dict[str, Any]],
) -> tuple[bool, str | None]:
    """Phase B: Abort if lang_confidence=='high' and only 'en' captions exist."""
    avail = [map_yt_lang_to_lingq(t.get("languageCode", "")) for t in caption_tracks]
    if lock.detected_lang in avail:
        return False, lock.detected_lang
    if lock.detected_lang == "zh" and any(v in avail for v in ("zh-t", "hk")):
        return False, next(v for v in ("zh-t", "hk") if v in avail)
    if lock.confidence == "high" and avail == ["en"]:
        return True, "en"
    if lock.confidence == "high":
        return True, (avail[0] if avail else None)
    return False, (avail[0] if avail else None)


def fetch_subtitles_ytdlp(
    video_id: str,
    lang: str,
    auth: AuthConfig,
) -> tuple[str, str, bytes, str] | None:
    """Fetch bounded subtitles into TemporaryDirectory() using yt-dlp."""
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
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
            sub_langs_for(lang),
            "--sub-format",
            "ttml/vtt/srt",
            "--no-warnings",
            "-o",
            out_tpl,
        ]
        if auth.mode == AuthMode.COOKIES_FILE and auth.cookies_file:
            cmd.extend(["--cookies", str(auth.cookies_file)])
        elif auth.mode == AuthMode.FIREFOX_ISOLATED and auth.firefox_profile:
            cmd.extend(["--cookies-from-browser", f"firefox:{auth.firefox_profile}"])
        js_runtime = _detect_js_runtime()
        if js_runtime:
            cmd.extend(["--js-runtimes", js_runtime])
        cmd.append(yt_url)

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            raise SubtitleFetchError(f"yt-dlp timed out after {SUBPROCESS_TIMEOUT_SEC}s")
        if proc.returncode != 0:
            err_low = (proc.stderr or "").lower()
            if "429" in err_low or "too many requests" in err_low:
                raise RateLimited429("yt-dlp hit HTTP 429")
            detail = (proc.stderr or proc.stdout or f"yt-dlp exited {proc.returncode}").strip()
            raise SubtitleFetchError(detail[:300])

        for ext, mime in (("ttml", "application/ttml+xml"), ("vtt", "text/vtt"), ("srt", "application/x-subrip")):
            files = list(Path(tmpdir).glob(f"{video_id}*.{ext}"))
            if files:
                raw = files[0].read_bytes()[:MAX_SUBTITLE_BYTES]
                if raw.strip():
                    return (f"subs.{ext}", mime, raw, f"ytdlp:{auth.mode.value}:{ext}")
    return None


def resolve_language_for_player(yt: dict[str, Any], forced_lang: str | None = None) -> LanguageLock | None:
    """Resolve LanguageLock from title/channel first, then player metadata."""
    if forced_lang:
        return LanguageLock(
            detected_lang=forced_lang,
            target_lingq_lang=forced_lang,
            confidence="high",
            reason="cli_override",
        )
    details = yt.get("videoDetails") or {}
    micro = (yt.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    default_audio = micro.get("defaultAudioLanguage") or details.get("defaultAudioLanguage")
    lock = detect_title_language(
        title=details.get("title") or "",
        channel=details.get("author") or "",
        default_audio_lang=default_audio,
    )
    if lock:
        return lock

    # Fallback to captionTracks when title/channel lacks enough signal.
    tracks = ((yt.get("captions") or {}).get("playerCaptionsTracklistRenderer", {}) or {}).get("captionTracks") or []
    ordered = sorted(tracks, key=lambda t: 1 if t.get("kind") == "asr" else 0)
    for track in ordered:
        raw_code = track.get("languageCode") or ""
        mapped = map_yt_lang_to_lingq(raw_code)
        if mapped in SUPPORTED_LINGQ_LANGS or mapped in NON_LINGQ_FALLBACK_MAP:
            target, fb = apply_lingq_fallback(mapped)
            return LanguageLock(
                detected_lang=mapped,
                target_lingq_lang=target,
                confidence="low",
                reason=f"captionTracks={raw_code}",
                fallback_note=fb,
            )
    return None
