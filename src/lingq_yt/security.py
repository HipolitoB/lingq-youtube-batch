"""OpSec output sanitization and secret/path redaction."""

from __future__ import annotations

import logging
import os
import re

_TOKEN_RE = re.compile(
    r"(Token\s+|Bearer\s+|LINGQ_API_KEY=|YOUTUBE_API_KEY=|csrftoken=)([A-Za-z0-9_\-\.]{8,})",
    re.IGNORECASE,
)
_HEX_SECRET_RE = re.compile(r"\b[a-f0-9]{32,64}\b", re.IGNORECASE)
_WIN_USER_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\\s]+", re.IGNORECASE)
_POSIX_USER_RE = re.compile(r"/(?:home|Users)/[^/\s]+")


def redact_text(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Scrub API keys, tokens, cookies, and local user home paths from text."""
    if not text:
        return text
    out = text
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            out = out.replace(secret, "[REDACTED]")
    home = os.path.expanduser("~")
    if home and len(home) > 2:
        out = out.replace(home, "~")
    out = _WIN_USER_RE.sub("~", out)
    out = _POSIX_USER_RE.sub("~", out)
    out = _TOKEN_RE.sub(r"\1[REDACTED]", out)
    out = _HEX_SECRET_RE.sub("[REDACTED]", out)
    return out


class RedactingFilter(logging.Filter):
    """Global logging filter that redacts secrets and user paths."""

    def __init__(self, extra_secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.extra_secrets = extra_secrets

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg, self.extra_secrets)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_text(a, self.extra_secrets) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_text(v, self.extra_secrets) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True
