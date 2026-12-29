"""Strict dataclass schemas and error taxonomy for lingq-yt."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    """Explicit error taxonomy with retryability metadata."""

    ERR_RATE_LIMITED_429 = "ERR_RATE_LIMITED_429"
    ERR_TIMEOUT = "ERR_TIMEOUT"
    ERR_LINGQ_RATE_LIMITED = "ERR_LINGQ_RATE_LIMITED"
    ERR_SUBTITLE_LANG_MISMATCH = "ERR_SUBTITLE_LANG_MISMATCH"
    ERR_SUBTITLE_FETCH_FAILED = "ERR_SUBTITLE_FETCH_FAILED"
    ERR_NO_CAPTIONS = "ERR_NO_CAPTIONS"
    ERR_MUSIC_VIDEO = "ERR_MUSIC_VIDEO"
    ERR_UNAVAILABLE = "ERR_UNAVAILABLE"
    ERR_UNSUPPORTED_LANG = "ERR_UNSUPPORTED_LANG"
    ERR_LINGQ_AUTH_OR_QUOTA = "ERR_LINGQ_AUTH_OR_QUOTA"
    ERR_LINGQ_BAD_REQUEST = "ERR_LINGQ_BAD_REQUEST"
    ERR_INVALID_LESSON_URL = "ERR_INVALID_LESSON_URL"
    ERR_LESSON_NOT_FOUND = "ERR_LESSON_NOT_FOUND"
    ERR_LINGQ_COMPLETE_REJECTED = "ERR_LINGQ_COMPLETE_REJECTED"

    @property
    def retryable(self) -> bool:
        return self in {
            ErrorCode.ERR_RATE_LIMITED_429,
            ErrorCode.ERR_TIMEOUT,
            ErrorCode.ERR_LINGQ_RATE_LIMITED,
            ErrorCode.ERR_SUBTITLE_LANG_MISMATCH,
            ErrorCode.ERR_SUBTITLE_FETCH_FAILED,
        }


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class VideoRecord:
    """Persistent state record for a single YouTube video."""

    video_id: str
    url: str
    title: str = ""
    channel: str = ""
    detected_lang: str = ""
    target_lingq_lang: str = ""
    lang_confidence: str = "low"
    lang_lock_reason: str = ""
    subtitle_track_lang: str = ""
    status: str = "PENDING"
    error_code: str | None = None
    error_detail: str | None = None
    retryable: bool = True
    attempts: int = 0
    extractor_used: str = ""
    lingq_lesson_url: str | None = None
    opened_at: str | None = None
    completed_at: str | None = None
    completed_mark_known: bool | None = None
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        if not self.updated_at:
            self.updated_at = utc_now_iso()
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VideoRecord:
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)


@dataclass
class ImportResult:
    """Result of a single LingQ import attempt."""

    success: bool
    lesson_url: str | None = None
    error_code: ErrorCode | None = None
    error_detail: str | None = None
