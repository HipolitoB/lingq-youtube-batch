"""Text pre-processing and chunking utilities for .txt LingQ imports."""

from __future__ import annotations

import re

TIMESTAMP_RE = re.compile(
    r"^\s*(?:\[\s*)?\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?(?:\s*\])?\s*[-–—]?\s*"
)


def preprocess_text(
    raw_text: str,
    *,
    strip_timestamps: bool = True,
    strip_empty_lines: bool = True,
) -> str:
    """Normalize line breaks and optionally strip timestamps and blank lines."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in normalized.split("\n"):
        cleaned = TIMESTAMP_RE.sub("", line) if strip_timestamps else line
        cleaned = cleaned.strip() if strip_empty_lines else cleaned.rstrip()
        if strip_empty_lines and not cleaned:
            continue
        lines.append(cleaned)
    return "\n".join(lines).strip()


def chunk_text(
    title: str,
    text: str,
    *,
    max_chars: int = 12000,
) -> list[tuple[str, str]]:
    """Split text into sequential parts under max_chars at line/sentence boundaries."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if max_chars <= 0 or len(cleaned) <= max_chars:
        return [(title, cleaned)]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in cleaned.split("\n"):
        add_len = len(line) + (1 if current else 0)
        if current and current_len + add_len > max_chars:
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        elif len(line) > max_chars:
            if current:
                chunks.append("\n".join(current))
                current = []
                current_len = 0
            for start in range(0, len(line), max_chars):
                chunks.append(line[start : start + max_chars])
        else:
            current.append(line)
            current_len += add_len

    if current:
        chunks.append("\n".join(current))

    if len(chunks) == 1:
        return [(title, chunks[0])]
    return [(f"{title} (Part {idx})", part) for idx, part in enumerate(chunks, start=1)]
