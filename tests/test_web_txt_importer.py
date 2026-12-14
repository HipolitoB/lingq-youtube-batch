"""Offline pytest suite for .txt chunking, web UI endpoints, and known-words checks."""

from __future__ import annotations

from unittest.mock import MagicMock

from lingq_yt.text_chunker import chunk_text, preprocess_text
from lingq_yt.web_ui import fetch_known_words_count, handle_import_txt


def test_preprocess_and_chunk_txt() -> None:
    raw = "00:00:01 First sentence.\r\n\r\n[00:00:05] Second sentence.\n"
    cleaned = preprocess_text(raw, strip_timestamps=True, strip_empty_lines=True)
    assert cleaned == "First sentence.\nSecond sentence."

    parts = chunk_text("Daf Yomi", cleaned, max_chars=20)
    assert len(parts) == 2
    assert parts[0][0] == "Daf Yomi (Part 1)"
    assert parts[1][0] == "Daf Yomi (Part 2)"


def test_import_txt_dry_run_and_known_words_delta() -> None:
    code, body = handle_import_txt(
        {
            "title": "Berakhot 2a",
            "text": "00:00:01 Shalom olam\n00:00:04 Torah study",
            "language": "he",
            "chunk_size": 12000,
            "strip_timestamps": True,
            "dry_run": True,
        },
        api_key=None,
    )
    assert code == 200
    assert body["status"] == "dry_run"
    assert body["parts"][0]["title"] == "Berakhot 2a"

    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"count": 48081}
    mock_session.get.return_value = mock_resp

    count = fetch_known_words_count("dummy-token", "he", session=mock_session)
    assert count == 48081
