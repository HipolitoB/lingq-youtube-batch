"""Offline pytest suite for lingq-yt."""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from lingq_yt.auth import assert_outside_git_repo, default_data_dir, load_auth_config
from lingq_yt.language import detect_title_language
from lingq_yt.lingq import LingQAuthOrQuotaError, LingQClient
from lingq_yt.models import ErrorCode, VideoRecord
from lingq_yt.parser import iter_youtube_urls, parse_video_id
from lingq_yt.rate_guard import (
    MAX_SUBTITLE_REQ_PER_HOUR,
    CircuitBreakerOpen,
    RateBudgetExceeded,
    RateGuard,
)
from lingq_yt.security import redact_text
from lingq_yt.store import StateStore
from lingq_yt.youtube import check_track_mismatch


def test_streaming_parser_dedupe_and_clean(tmp_path: Path) -> None:
    md = tmp_path / "history.md"
    md.write_text(
        "[29:02](https://www.youtube.com/watch?v=zNRvAMJOfAI&t=358s&pp=0gcJCagIAYcqIYzv)"
        "[一口气搞清楚ChatGPT](https://www.youtube.com/watch?v=zNRvAMJOfAI&t=358s)\n"
        "https://youtu.be/uQJF5fcjFbg?t=12\n"
        "https://www.youtube.com/shorts/5Suj0pm4Fko\n",
        encoding="utf-8",
    )
    urls = list(iter_youtube_urls([f"@{md}"]))
    assert urls == [
        "https://www.youtube.com/watch?v=zNRvAMJOfAI",
        "https://www.youtube.com/watch?v=uQJF5fcjFbg",
        "https://www.youtube.com/watch?v=5Suj0pm4Fko",
    ]
    assert parse_video_id("https://vimeo.com/123456") is None


def test_title_first_language_lock_and_mismatch() -> None:
    zh_lock = detect_title_language("一口气了解伊朗经济", "小Lin说")
    assert zh_lock is not None
    assert zh_lock.detected_lang == "zh"
    assert zh_lock.confidence == "high"

    ja_lock = detect_title_language("何故GoogleはOpenAIとAnthropicに追いつけたのか")
    assert ja_lock is not None and ja_lock.detected_lang == "ja"

    he_lock = detect_title_language("מה קורה בלבנון")
    assert he_lock is not None and he_lock.detected_lang == "he"

    eu_lock = detect_title_language("Euskara ikasten", default_audio_lang="eu")
    assert eu_lock is not None and eu_lock.target_lingq_lang == "es"

    mismatch, found = check_track_mismatch(zh_lock, [{"languageCode": "en"}])
    assert mismatch is True
    assert found == "en"


def test_opsec_redaction_and_git_repo_secret_refusal(tmp_path: Path) -> None:
    redacted = redact_text(
        r"Error at C:\Users\alice\secret Token abcdef1234567890abcdef1234567890",
        extra_secrets=("mysecretkey123",),
    )
    assert "alice" not in redacted
    assert "abcdef1234567890" not in redacted

    repo_root = Path(__file__).resolve().parents[1]
    fake_secret = repo_root / "lingq_api_key.txt"
    with pytest.raises(PermissionError):
        assert_outside_git_repo(fake_secret, allow_insecure_local_secrets=False)

    cfg = load_auth_config(tmp_path, auth_mode="none", lingq_api_key="tok_1234567890")
    assert cfg.lingq_api_key == "tok_1234567890"
    assert "lingq-yt" in str(default_data_dir())


def test_rate_guard_hourly_budget_and_circuit_breaker(tmp_path: Path) -> None:
    hist = tmp_path / "rate_history.json"
    now = time.time()
    hist.write_text(json.dumps([now - 10] * MAX_SUBTITLE_REQ_PER_HOUR), encoding="utf-8")
    guard = RateGuard(hist, min_delay=5.0)
    assert guard.min_delay == 25.0  # non-bypassable floor
    with pytest.raises(RateBudgetExceeded):
        guard.check_budget()

    guard2 = RateGuard(tmp_path / "rate2.json")
    guard2.record_429()
    with pytest.raises(CircuitBreakerOpen):
        guard2.record_429()


def test_lingq_private_payload_and_403_halt() -> None:
    mock_sess = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 403
    mock_sess.post.return_value = mock_resp

    client = LingQClient("test_token_123456", session=mock_sess)
    with pytest.raises(LingQAuthOrQuotaError):
        client.import_lesson(
            lang="zh",
            video_id="uQJF5fcjFbg",
            title="Test",
            image_url=None,
            sub_filename="subs.ttml",
            sub_mime="application/ttml+xml",
            sub_bytes=b"<tt><p>hi</p></tt>",
        )
    _, kwargs = mock_sess.post.call_args
    assert kwargs["data"]["isProtected"] == "true"
    assert kwargs["data"]["shared"] == "false"
    assert "lingq-youtube-batch/1.0" in kwargs["headers"]["User-Agent"]


def test_state_store_append_resume_and_compact(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    r1 = VideoRecord(
        video_id="uQJF5fcjFbg",
        url="https://www.youtube.com/watch?v=uQJF5fcjFbg",
        title="Test",
        detected_lang="zh",
        target_lingq_lang="zh",
        status="IMPORTED",
        retryable=False,
        lingq_lesson_url="https://www.lingq.com/en/learn/zh/web/lesson/1",
    )
    r2 = VideoRecord(
        video_id="zNRvAMJOfAI",
        url="https://www.youtube.com/watch?v=zNRvAMJOfAI",
        status="ERROR",
        error_code=ErrorCode.ERR_RATE_LIMITED_429.value,
        retryable=True,
    )
    store.append(r1)
    store.append(r2)
    assert store.should_skip_on_resume("uQJF5fcjFbg") is True
    assert store.should_skip_on_resume("zNRvAMJOfAI") is False
    assert store.compact() == 2
    imp, non_imp = store.export_views()
    assert (imp, non_imp) == (1, 1)
