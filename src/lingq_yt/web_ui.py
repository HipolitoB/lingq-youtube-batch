"""Local HTTP bridge serving the vanilla JS .txt -> LingQ batch importer UI."""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import requests

from .auth import default_data_dir, load_auth_config
from .language import detect_title_language
from .lingq import SUPPORTED_LINGQ_LANGS, LingQAuthOrQuotaError, LingQClient
from .text_chunker import chunk_text, preprocess_text

_BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent))
WEB_DIR = _BASE_DIR / "web"
LINGQ_KNOWN_WORDS_URL = "https://www.lingq.com/api/v2/{lang}/known-words/"


def fetch_known_words_count(api_key: str, lang: str, session: requests.Session | None = None) -> int:
    """Query LingQ v2 known-words count for a target language."""
    if lang not in SUPPORTED_LINGQ_LANGS:
        raise ValueError(f"Unsupported LingQ language code: {lang}")
    sess = session or requests.Session()
    resp = sess.get(
        LINGQ_KNOWN_WORDS_URL.format(lang=lang),
        headers={"Authorization": f"Token {api_key}"},
        timeout=20,
    )
    if resp.status_code in (401, 402, 403):
        raise LingQAuthOrQuotaError(f"HTTP {resp.status_code} from LingQ known-words endpoint")
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and "count" in data:
        return int(data["count"])
    if isinstance(data, list):
        return len(data)
    return 0


def handle_import_txt(payload: dict[str, Any], api_key: str | None) -> tuple[int, dict[str, Any]]:
    """Process and optionally upload a .txt payload to LingQ."""
    title = str(payload.get("title") or "Untitled").strip()
    raw_text = str(payload.get("text") or "")
    lang = str(payload.get("language") or "en").strip()
    collection_raw = payload.get("collection_id")
    collection = int(collection_raw) if str(collection_raw or "").strip().isdigit() else None
    chunk_size = int(payload.get("chunk_size") or 12000)
    strip_ts = bool(payload.get("strip_timestamps", True))
    dry_run = bool(payload.get("dry_run", False))

    if lang not in SUPPORTED_LINGQ_LANGS:
        return HTTPStatus.BAD_REQUEST, {"error": f"Unsupported language '{lang}'"}

    cleaned = preprocess_text(raw_text, strip_timestamps=strip_ts, strip_empty_lines=True)
    parts = chunk_text(title, cleaned, max_chars=chunk_size)
    if not parts:
        return HTTPStatus.BAD_REQUEST, {"error": "Text is empty after preprocessing"}

    if dry_run:
        return HTTPStatus.OK, {
            "status": "dry_run",
            "language": lang,
            "parts": [{"title": p_title, "chars": len(p_body)} for p_title, p_body in parts],
        }

    if not api_key:
        return HTTPStatus.UNAUTHORIZED, {"error": "LINGQ_API_KEY is not configured"}

    client = LingQClient(api_key=api_key)
    uploaded: list[dict[str, Any]] = []
    for idx, (part_title, part_body) in enumerate(parts, start=1):
        res = client.import_lesson(
            lang=lang,
            video_id=f"txt-{idx}",
            title=part_title,
            image_url=None,
            sub_filename=f"{part_title[:40]}.txt",
            sub_mime="text/plain",
            sub_bytes=part_body.encode("utf-8"),
            collection=collection,
        )
        uploaded.append({"title": part_title, "ok": res.ok, "lesson_id": res.lesson_id, "error": res.error_message})
    return HTTPStatus.OK, {"status": "uploaded", "language": lang, "results": uploaded}


class _UIHandler(BaseHTTPRequestHandler):
    api_key: str | None = None

    def _send_json(self, code: int, data: dict[str, Any]) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/known-words":
            qs = urllib.parse.parse_qs(parsed.query)
            lang = (qs.get("language") or ["en"])[0]
            if not self.api_key:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "LINGQ_API_KEY not configured"})
                return
            try:
                count = fetch_known_words_count(self.api_key, lang)
                self._send_json(HTTPStatus.OK, {"language": lang, "known_words": count})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return

        rel = "index.html" if parsed.path in ("/", "") else parsed.path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype = "text/html; charset=utf-8"
        if target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8") or "{}")
        if self.path == "/api/detect-language":
            sample = f"{payload.get('title', '')} {str(payload.get('text', ''))[:200]}"
            lock = detect_title_language(sample)
            self._send_json(HTTPStatus.OK, {"language": lock.target_lingq_lang if lock else "en"})
            return
        if self.path == "/api/import-txt":
            code, body = handle_import_txt(payload, self.api_key)
            self._send_json(code, body)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def log_message(self, format: str, *args: Any) -> None:
        return


def serve_ui(port: int = 8787, data_dir: Path | None = None) -> None:
    cfg = load_auth_config(data_dir or default_data_dir())
    _UIHandler.api_key = os.environ.get("LINGQ_API_KEY") or cfg.lingq_api_key
    server = ThreadingHTTPServer(("127.0.0.1", port), _UIHandler)
    print(f"lingq-yt UI running at http://127.0.0.1:{port}/")
    server.serve_forever()
