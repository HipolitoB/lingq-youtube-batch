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


def test_complete_lesson_default_and_mark_known_and_403_halt() -> None:
    mock_sess = MagicMock()
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"nextLesson": {"id": 48184279}, "avatar": {"credits": 1}, "is_updated": False}
    mock_sess.post.return_value = ok_resp

    client = LingQClient("test_token_123456", session=mock_sess)
    res_default = client.complete_lesson("ru", "48183698")
    assert res_default.success is True
    args, kwargs = mock_sess.post.call_args
    assert args[0] == "https://www.lingq.com/api/v3/ru/lessons/48183698/complete/"
    assert kwargs["json"] == {"markKnown": False}

    # Avoid waiting 4s in unit test
    client._last_post_ts = 0.0
    res_known = client.complete_lesson("ru", "48183698", mark_known=True)
    assert res_known.success is True
    _, kwargs2 = mock_sess.post.call_args
    assert kwargs2["json"] == {"markKnown": True}

    # HTTP 200 with unexpected body should return ERR_LINGQ_COMPLETE_REJECTED
    bad_resp = MagicMock()
    bad_resp.status_code = 200
    bad_resp.json.return_value = {"unexpected": True}
    mock_sess.post.return_value = bad_resp
    client._last_post_ts = 0.0
    res_bad = client.complete_lesson("ru", "48183698")
    assert res_bad.success is False
    assert res_bad.error_code is not None
    assert res_bad.error_code.value == "ERR_LINGQ_COMPLETE_REJECTED"

    err_resp = MagicMock()
    err_resp.status_code = 401
    mock_sess.post.return_value = err_resp
    client._last_post_ts = 0.0
    with pytest.raises(LingQAuthOrQuotaError):
        client.complete_lesson("ru", "48183698")


def test_cli_complete_idempotency_lang_filter_and_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lingq_yt.cli import main
    from lingq_yt.models import VideoRecord
    from lingq_yt.store import StateStore

    store = StateStore(tmp_path)
    store.append(VideoRecord(
        video_id="vid_zh_1",
        url="https://www.youtube.com/watch?v=vid_zh_1",
        target_lingq_lang="zh",
        status="IMPORTED",
        lingq_lesson_url="https://www.lingq.com/en/learn/zh/web/lesson/111111",
    ))
    store.append(VideoRecord(
        video_id="vid_ru_done",
        url="https://www.youtube.com/watch?v=vid_ru_done",
        target_lingq_lang="ru",
        status="IMPORTED",
        lingq_lesson_url="https://www.lingq.com/en/learn/ru/web/lesson/222222",
        completed_at="2026-12-06T19:00:00Z",
    ))
    store.append(VideoRecord(
        video_id="vid_ru_2",
        url="https://www.youtube.com/watch?v=vid_ru_2",
        target_lingq_lang="ru",
        status="IMPORTED",
        lingq_lesson_url="https://www.lingq.com/en/learn/ru/web/lesson/333333",
    ))

    called: list[tuple[str, str, bool]] = []

    def fake_complete(self: LingQClient, lang: str, lesson_id: str, mark_known: bool = False):
        from lingq_yt.models import ImportResult
        called.append((lang, lesson_id, mark_known))
        return ImportResult(success=True)

    monkeypatch.setattr(LingQClient, "complete_lesson", fake_complete)

    # Dry-run makes zero network calls
    rc = main(["--work-dir", str(tmp_path), "complete", "--dry-run"])
    assert rc == 0
    assert called == []

    # Filter by --lang zh
    rc = main(["--work-dir", str(tmp_path), "complete", "--lang", "zh", "--lingq-api-key", "tok_1234567890"])
    assert rc == 0
    assert called == [("zh", "111111", False)]

    # Re-running skips already-completed vid_zh_1 and vid_ru_done, completes only vid_ru_2
    called.clear()
    rc = main(["--work-dir", str(tmp_path), "complete", "--lingq-api-key", "tok_1234567890"])
    assert rc == 0
    assert called == [("ru", "333333", False)]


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


def test_caption_tracks_fallback_and_recheck_errors(tmp_path: Path, monkeypatch) -> None:
    from lingq_yt.youtube import _detect_js_runtime, resolve_language_for_player

    yt = {
        "videoDetails": {"title": "hair cut", "author": "Unknown"},
        "captions": {
            "playerCaptionsTracklistRenderer": {
                "captionTracks": [
                    {"languageCode": "es", "kind": "asr"},
                    {"languageCode": "en"},
                ]
            }
        },
    }
    lock = resolve_language_for_player(yt)
    assert lock is not None
    assert lock.detected_lang == "en"
    assert lock.target_lingq_lang == "en"
    assert lock.confidence == "low"
    assert lock.reason == "captionTracks=en"

    assert ErrorCode.ERR_SUBTITLE_FETCH_FAILED.retryable is True

    store = StateStore(tmp_path)
    store.append(VideoRecord(video_id="imp1", url="https://www.youtube.com/watch?v=imp1", status="IMPORTED", retryable=False))
    store.append(
        VideoRecord(
            video_id="skip1",
            url="https://www.youtube.com/watch?v=skip1",
            status="SKIPPED",
            error_code=ErrorCode.ERR_NO_CAPTIONS.value,
            retryable=False,
        )
    )
    assert store.should_skip_on_resume("imp1") is True
    assert store.should_skip_on_resume("skip1") is True
    assert store.should_skip_on_resume("imp1", recheck_errors=True) is True
    assert store.should_skip_on_resume("skip1", recheck_errors=True) is False

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/node" if name == "node" else None)
    assert _detect_js_runtime() == "node"
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert _detect_js_runtime() is None


def test_rate_guard_reset_and_persisted_cooldown(tmp_path: Path) -> None:
    hist = tmp_path / "rate_history.json"
    guard = RateGuard(hist)
    guard.record_429()
    assert guard.consecutive_429 == 1
    guard.record_youtube_ok()
    assert guard.consecutive_429 == 0
    guard.record_429()
    assert guard.consecutive_429 == 1

    with pytest.raises(CircuitBreakerOpen):
        guard.record_429()

    reloaded = RateGuard(hist)
    with pytest.raises(CircuitBreakerOpen):
        reloaded.check_budget()


def test_innertube_429_ytdlp_fallback_and_lingq_hardening(monkeypatch) -> None:
    from unittest.mock import MagicMock
    from lingq_yt.lingq import LingQClient
    from lingq_yt.youtube import fetch_player_info

    sess = MagicMock()
    resp_429 = MagicMock()
    resp_429.status_code = 429
    resp_429.text = "Too Many Requests"
    sess.post.return_value = resp_429

    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(
        "lingq_yt.youtube.fetch_player_info_ytdlp",
        lambda vid: {"playabilityStatus": {"status": "OK"}, "videoDetails": {"title": f"Title {vid}"}},
    )
    info = fetch_player_info(sess, "abc123def45")
    assert info["videoDetails"]["title"] == "Title abc123def45"

    # Transient ConnectionError (e.g. RemoteDisconnected) retries once then succeeds
    import requests as _req
    ok_yt = MagicMock()
    ok_yt.status_code = 200
    ok_yt.text = "{}"
    ok_yt.json.return_value = {"playabilityStatus": {"status": "OK"}, "videoDetails": {"title": "Recovered"}}
    sess.post.side_effect = [_req.ConnectionError("RemoteDisconnected"), ok_yt]
    info2 = fetch_player_info(sess, "abc123def45")
    assert info2["videoDetails"]["title"] == "Recovered"

    # LingQ HTTP 400 -> ERR_LINGQ_BAD_REQUEST (not ERR_NO_CAPTIONS)
    lingq_sess = MagicMock()
    bad_resp = MagicMock()
    bad_resp.status_code = 400
    bad_resp.text = "Invalid field"
    lingq_sess.post.return_value = bad_resp
    client = LingQClient("test-key", session=lingq_sess)
    res = client.import_lesson("en", "abc123def45", "Test", None, "subs.vtt", "text/vtt", b"WEBVTT")
    assert not res.success
    assert res.error_code == ErrorCode.ERR_LINGQ_BAD_REQUEST

    # complete_lesson paces pre-completion PATCH/POST/known-words calls
    pace_calls = 0
    monkeypatch.setattr(client, "_pace_post", lambda: (_ for _ in ()).throw(StopIteration()) if False else None)

    def _count_pace() -> None:
        nonlocal pace_calls
        pace_calls += 1

    monkeypatch.setattr(client, "_pace_post", _count_pace)
    get_resp = MagicMock()
    get_resp.status_code = 200
    get_resp.json.side_effect = [{"lessonDuration": 60}, {"words": {"101": {"status": "new"}}}]
    lingq_sess.get.return_value = get_resp

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"nextLesson": 999}
    lingq_sess.patch.return_value = ok_resp
    lingq_sess.post.return_value = ok_resp

    comp = client.complete_lesson("en", "12345", mark_known=True)
    assert comp.success
    assert pace_calls == 4  # patch stats + post progress + post known-words + post complete


def test_channel_han_does_not_override_latin_title_and_direct_subs(tmp_path: Path) -> None:
    from unittest.mock import MagicMock
    from lingq_yt.youtube import fetch_subtitles_direct, resolve_language_for_player

    # Channel "anava 太郎伏天" must not lock Spanish/Latin titles as Chinese ("zh")
    yt_es = {
        "videoDetails": {
            "title": "Nadie: el cumple de un nene en 2015 por alguna razon:",
            "author": "anava 太郎伏天",
        },
        "captions": {"playerCaptionsTracklistRenderer": {"captionTracks": [{"languageCode": "es"}]}},
    }
    lock_es = resolve_language_for_player(yt_es)
    assert lock_es is not None
    assert lock_es.detected_lang == "es"

    yt_lat = {
        "videoDetails": {"title": "criminal mambo uma musume", "author": "anava 太郎伏天"},
        "captions": {"playerCaptionsTracklistRenderer": {"captionTracks": [{"languageCode": "es"}]}},
    }
    lock_lat = resolve_language_for_player(yt_lat)
    assert lock_lat is not None
    assert lock_lat.detected_lang == "es"

    # Direct captionTracks baseUrl fetch succeeds without yt-dlp
    sess = MagicMock()
    vtt_resp = MagicMock()
    vtt_resp.status_code = 200
    vtt_resp.text = "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHola"
    vtt_resp.content = vtt_resp.text.encode("utf-8")
    sess.get.return_value = vtt_resp
    sub = fetch_subtitles_direct(sess, [{"languageCode": "es", "baseUrl": "https://www.youtube.com/api/timedtext?v=123"}], "es")
    assert sub is not None
    assert sub[0] == "subs.vtt"
    assert sub[3] == "innertube:direct:vtt"

    # Persisted consecutive_429 survives RateGuard reload
    hist = tmp_path / "rate_history.json"
    g1 = RateGuard(hist)
    g1.record_429()
    g2 = RateGuard(hist)
    assert g2.consecutive_429 == 1
    with pytest.raises(CircuitBreakerOpen):
        g2.record_429()

    # Future timestamps from system clock skew do not lock the 12/hr budget
    future_hist = tmp_path / "future_rate_history.json"
    future_ts = [time.time() + 86400.0 for _ in range(12)]
    future_hist.write_text(json.dumps({"timestamps": future_ts, "cooldown_until": time.time() + 86400.0}), encoding="utf-8")
    g3 = RateGuard(future_hist)
    assert g3.timestamps == []
    assert g3.cooldown_until == 0.0
    g3.check_budget()


def test_direct_subs_rewrites_fmt_and_rejects_invalid_payloads() -> None:
    from unittest.mock import MagicMock
    from lingq_yt.youtube import _with_timedtext_fmt, fetch_subtitles_direct

    rewritten = _with_timedtext_fmt(
        "https://www.youtube.com/api/timedtext?v=123&fmt=srv3&xosf=1&lang=es",
        "vtt",
    )
    assert "fmt=vtt" in rewritten
    assert "srv3" not in rewritten
    assert "xosf" not in rewritten

    # Rejects srv3 XML and header-only VTT, accepts valid TTML fallthrough
    sess = MagicMock()
    srv3_resp = MagicMock()
    srv3_resp.status_code = 200
    srv3_resp.text = '<?xml version="1.0"?><timedtext format="3"><body><p>hi</p></body></timedtext>'
    srv3_resp.content = srv3_resp.text.encode("utf-8")

    ttml_resp = MagicMock()
    ttml_resp.status_code = 200
    ttml_resp.text = '<?xml version="1.0"?><tt><body><div><p begin="0s">Hola</p></div></body></tt>'
    ttml_resp.content = ttml_resp.text.encode("utf-8")

    sess.get.side_effect = [srv3_resp, ttml_resp]
    sub = fetch_subtitles_direct(
        sess,
        [{"languageCode": "es", "baseUrl": "https://www.youtube.com/api/timedtext?v=123&fmt=srv3&xosf=1"}],
        "es",
    )
    assert sub is not None
    assert sub[0] == "subs.ttml"
    assert sub[3] == "innertube:direct:ttml"

    # Header-only VTT and HTML both rejected -> returns None
    hdr_only = MagicMock()
    hdr_only.status_code = 200
    hdr_only.text = "WEBVTT\nKind: captions\n\n"
    hdr_only.content = hdr_only.text.encode("utf-8")
    html_resp = MagicMock()
    html_resp.status_code = 200
    html_resp.text = "<html><body>Consent</body></html>"
    html_resp.content = html_resp.text.encode("utf-8")
    sess.get.side_effect = [hdr_only, html_resp]
    assert fetch_subtitles_direct(
        sess,
        [{"languageCode": "es", "baseUrl": "https://www.youtube.com/api/timedtext?v=123&fmt=srv3"}],
        "es",
    ) is None
