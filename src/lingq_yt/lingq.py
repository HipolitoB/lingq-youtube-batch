"""Private-only, idempotent LingQ v3 API client with indexing backoff."""

from __future__ import annotations

import time
from typing import Any

import requests

from .models import ErrorCode, ImportResult

LINGQ_IMPORT_URL = "https://www.lingq.com/api/v3/{lang}/lessons/import/"
LINGQ_LESSONS_URL = "https://www.lingq.com/api/v3/{lang}/lessons/"
LINGQ_COMPLETE_URL = "https://www.lingq.com/api/v3/{lang}/lessons/{lesson_id}/complete/"
LINGQ_LESSON_STATS_URL = "https://www.lingq.com/api/v2/{lang}/lesson-stats/{lesson_id}/"
LINGQ_PROGRESS_URL = "https://www.lingq.com/api/v2/{lang}/progress/{lesson_id}/"
LINGQ_LESSON_WORDS_URL = "https://www.lingq.com/api/v3/{lang}/lessons/{lesson_id}/words/"
LINGQ_KNOWN_WORDS_URL = "https://www.lingq.com/api/v2/{lang}/known-words/"
MIN_LINGQ_POST_DELAY_SEC = 4.0
LINGQ_REQUEST_TIMEOUT_SEC = 30.0
MAX_LINGQ_RETRIES = 3
LINGQ_BACKOFF_SCHEDULE_SEC = (15, 30, 60)
USER_AGENT = "lingq-youtube-batch/1.0 (personal-study-importer)"

SUPPORTED_LINGQ_LANGS: set[str] = {
    "ar", "be", "bg", "ca", "cs", "da", "de", "el", "en", "eo", "es", "fi",
    "fr", "ga", "gu", "he", "hi", "hk", "hr", "hu", "hy", "id", "is", "it",
    "ja", "ka", "km", "ko", "la", "mk", "ms", "nl", "no", "pa", "pl", "pt",
    "ro", "ru", "sk", "sl", "sr", "sv", "sw", "th", "tl", "tr", "uk", "ur",
    "vi", "zh", "zh-t",
}


class LingQAuthOrQuotaError(Exception):
    """Raised on HTTP 401/402/403 to halt batch immediately."""


class LingQClient:
    """Idempotent, private-only LingQ v3 client."""

    def __init__(self, api_key: str, session: requests.Session | None = None) -> None:
        self.api_key = api_key
        self.session = session or requests.Session()
        self._last_post_ts = 0.0

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Token {self.api_key}",
            "User-Agent": USER_AGENT,
        }

    def _pace_post(self) -> None:
        elapsed = time.monotonic() - self._last_post_ts
        if self._last_post_ts > 0 and elapsed < MIN_LINGQ_POST_DELAY_SEC:
            time.sleep(MIN_LINGQ_POST_DELAY_SEC - elapsed)
        self._last_post_ts = time.monotonic()

    def import_lesson(
        self,
        lang: str,
        video_id: str,
        title: str,
        image_url: str | None,
        sub_filename: str,
        sub_mime: str,
        sub_bytes: bytes,
        collection: int | None = None,
        collection_title: str | None = None,
        level: int | None = None,
        tags: str | None = None,
    ) -> ImportResult:
        """Upload a private lesson to LingQ v3 with ToS spacing and retry backoff."""
        if lang not in SUPPORTED_LINGQ_LANGS:
            return ImportResult(
                success=False,
                error_code=ErrorCode.ERR_UNSUPPORTED_LANG,
                error_detail=f"Unsupported LingQ language: {lang}",
            )

        url = LINGQ_IMPORT_URL.format(lang=lang)
        data: dict[str, Any] = {
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "title": (title or f"YouTube {video_id}")[:120],
            "source": "Chrome",
            "save": "true",
            "isProtected": "true",
            "shared": "false",
        }
        if image_url:
            data["external_image"] = image_url
        if level is not None:
            data["level"] = str(level)
        if tags:
            data["tags"] = ",".join(t.strip() for t in tags.split(",") if t.strip())
        if collection is not None:
            data["collection"] = str(collection)
        elif collection_title:
            data["collection_title"] = collection_title

        files = {"file": (sub_filename, sub_bytes, sub_mime)}

        # If mark_known=True, explicitly mark all non-known words in the lesson via /known-words/.
        if mark_known:
            try:
                words_resp = self.session.get(
                    LINGQ_LESSON_WORDS_URL.format(lang=lang, lesson_id=lesson_id),
                    headers=self._headers(),
                    timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                )
                if words_resp.status_code in {401, 402, 403}:
                    raise LingQAuthOrQuotaError(
                        f"LingQ HTTP {words_resp.status_code}: Completing lessons requires an active paid LingQ membership and valid API key."
                    )
                if 200 <= words_resp.status_code < 300:
                    words_map = (words_resp.json() or {}).get("words") or {}
                    if isinstance(words_map, dict):
                        word_ids = [
                            int(wid)
                            for wid, winfo in words_map.items()
                            if str(wid).isdigit() and isinstance(winfo, dict) and winfo.get("status") != "known"
                        ]
                        known_url = LINGQ_KNOWN_WORDS_URL.format(lang=lang)
                        for i in range(0, len(word_ids), 200):
                            kw_resp = self.session.post(
                                known_url,
                                headers=self._headers(),
                                json={"words": word_ids[i : i + 200], "content_id": int(lesson_id)},
                                timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                            )
                            if kw_resp.status_code in {401, 402, 403}:
                                raise LingQAuthOrQuotaError(
                                    f"LingQ HTTP {kw_resp.status_code}: Completing lessons requires an active paid LingQ membership and valid API key."
                                )
            except requests.RequestException:
                pass

        for attempt in range(MAX_LINGQ_RETRIES + 1):
            self._pace_post()
            try:
                resp = self.session.post(
                    url,
                    headers=self._headers(),
                    data=data,
                    files=files,
                    timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                )
            except requests.RequestException as exc:
                if attempt < MAX_LINGQ_RETRIES:
                    time.sleep(LINGQ_BACKOFF_SCHEDULE_SEC[attempt])
                    continue
                return ImportResult(
                    success=False,
                    error_code=ErrorCode.ERR_TIMEOUT,
                    error_detail=str(exc)[:200],
                )

            if resp.status_code in {401, 402, 403}:
                raise LingQAuthOrQuotaError(
                    f"LingQ HTTP {resp.status_code}: Batch imports require an active paid LingQ membership and valid API key."
                )

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < MAX_LINGQ_RETRIES:
                    time.sleep(LINGQ_BACKOFF_SCHEDULE_SEC[attempt])
                    continue
                return ImportResult(
                    success=False,
                    error_code=ErrorCode.ERR_LINGQ_RATE_LIMITED,
                    error_detail=f"HTTP {resp.status_code}",
                )

            if 200 <= resp.status_code < 300:
                payload = resp.json()
                lesson_url = str(payload.get("lessonURL") or payload.get("url") or "")
                return ImportResult(success=True, lesson_url=lesson_url)

            return ImportResult(
                success=False,
                error_code=ErrorCode.ERR_NO_CAPTIONS if resp.status_code == 400 else ErrorCode.ERR_LINGQ_RATE_LIMITED,
                error_detail=f"HTTP {resp.status_code}: {resp.text[:200]}",
            )

        return ImportResult(success=False, error_code=ErrorCode.ERR_LINGQ_RATE_LIMITED)

    def complete_lesson(self, lang: str, lesson_id: str, mark_known: bool = False) -> ImportResult:
        """Mark an imported LingQ lesson as completed via v3 API."""
        if lang not in SUPPORTED_LINGQ_LANGS:
            return ImportResult(
                success=False,
                error_code=ErrorCode.ERR_UNSUPPORTED_LANG,
                error_detail=f"Unsupported LingQ language: {lang}",
            )
        if not lesson_id or not lesson_id.isdigit():
            return ImportResult(
                success=False,
                error_code=ErrorCode.ERR_INVALID_LESSON_URL,
                error_detail=f"Invalid lesson_id: {lesson_id!r}",
            )

        url = LINGQ_COMPLETE_URL.format(lang=lang, lesson_id=lesson_id)
        stats_url = LINGQ_LESSON_STATS_URL.format(lang=lang, lesson_id=lesson_id)
        progress_url = LINGQ_PROGRESS_URL.format(lang=lang, lesson_id=lesson_id)
        payload = {"markKnown": bool(mark_known)}

        # Increment readTimes and readingUsage first so LingQ counts the lesson as read/completed in stats.
        for pre_method, pre_url, pre_body in (
            ("patch", stats_url, {"readTimes": 1.0, "action": "increment", "automatic": False, "app": "Web"}),
            ("post", progress_url, {"readingUsage": 100}),
        ):
            try:
                pre_resp = getattr(self.session, pre_method)(
                    pre_url,
                    headers=self._headers(),
                    json=pre_body,
                    timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                )
                if pre_resp.status_code in {401, 402, 403}:
                    raise LingQAuthOrQuotaError(
                        f"LingQ HTTP {pre_resp.status_code}: Completing lessons requires an active paid LingQ membership and valid API key."
                    )
            except requests.RequestException:
                pass

        # If mark_known=True, explicitly mark all non-known words in the lesson via /known-words/.
        if mark_known:
            try:
                words_resp = self.session.get(
                    LINGQ_LESSON_WORDS_URL.format(lang=lang, lesson_id=lesson_id),
                    headers=self._headers(),
                    timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                )
                if words_resp.status_code in {401, 402, 403}:
                    raise LingQAuthOrQuotaError(
                        f"LingQ HTTP {words_resp.status_code}: Completing lessons requires an active paid LingQ membership and valid API key."
                    )
                if 200 <= words_resp.status_code < 300:
                    words_map = (words_resp.json() or {}).get("words") or {}
                    if isinstance(words_map, dict):
                        word_ids = [
                            int(wid)
                            for wid, winfo in words_map.items()
                            if str(wid).isdigit() and isinstance(winfo, dict) and winfo.get("status") != "known"
                        ]
                        known_url = LINGQ_KNOWN_WORDS_URL.format(lang=lang)
                        for i in range(0, len(word_ids), 200):
                            kw_resp = self.session.post(
                                known_url,
                                headers=self._headers(),
                                json={"words": word_ids[i : i + 200], "content_id": int(lesson_id)},
                                timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                            )
                            if kw_resp.status_code in {401, 402, 403}:
                                raise LingQAuthOrQuotaError(
                                    f"LingQ HTTP {kw_resp.status_code}: Completing lessons requires an active paid LingQ membership and valid API key."
                                )
            except requests.RequestException:
                pass

        for attempt in range(MAX_LINGQ_RETRIES + 1):
            self._pace_post()
            try:
                resp = self.session.post(
                    url,
                    headers=self._headers(),
                    json=payload,
                    timeout=LINGQ_REQUEST_TIMEOUT_SEC,
                )
            except requests.RequestException as exc:
                if attempt < MAX_LINGQ_RETRIES:
                    time.sleep(LINGQ_BACKOFF_SCHEDULE_SEC[attempt])
                    continue
                return ImportResult(
                    success=False,
                    error_code=ErrorCode.ERR_TIMEOUT,
                    error_detail=str(exc)[:200],
                )

            if resp.status_code in {401, 402, 403}:
                raise LingQAuthOrQuotaError(
                    f"LingQ HTTP {resp.status_code}: Completing lessons requires an active paid LingQ membership and valid API key."
                )

            if resp.status_code == 404:
                return ImportResult(
                    success=False,
                    error_code=ErrorCode.ERR_LESSON_NOT_FOUND,
                    error_detail=f"HTTP 404: Lesson {lesson_id} not found",
                )

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < MAX_LINGQ_RETRIES:
                    retry_after = resp.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else LINGQ_BACKOFF_SCHEDULE_SEC[attempt]
                    time.sleep(delay)
                    continue
                return ImportResult(
                    success=False,
                    error_code=ErrorCode.ERR_LINGQ_RATE_LIMITED,
                    error_detail=f"HTTP {resp.status_code}",
                )

            if 200 <= resp.status_code < 300:
                try:
                    body = resp.json()
                except ValueError:
                    body = {}
                if isinstance(body, dict) and ("nextLesson" in body or "avatar" in body or body.get("is_updated") is True):
                    return ImportResult(success=True)
                return ImportResult(
                    success=False,
                    error_code=ErrorCode.ERR_LINGQ_COMPLETE_REJECTED,
                    error_detail=f"Unexpected /complete/ response body: {str(body)[:200]}",
                )

            return ImportResult(
                success=False,
                error_code=ErrorCode.ERR_LINGQ_RATE_LIMITED,
                error_detail=f"HTTP {resp.status_code}: {resp.text[:200]}",
            )

        return ImportResult(success=False, error_code=ErrorCode.ERR_LINGQ_RATE_LIMITED)
