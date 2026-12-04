#!/usr/bin/env python3
"""Extract unique normalized YouTube watch URLs from raw_links.md into urls.txt."""

from __future__ import annotations

import re
from pathlib import Path

RAW_PATH = Path(__file__).with_name("raw_links.md")
OUT_PATH = Path(__file__).with_name("urls.txt")
YT_RE = re.compile(r"https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})")


def main() -> int:
    text = RAW_PATH.read_text(encoding="utf-8")
    matches = YT_RE.findall(text)
    seen: set[str] = set()
    unique_urls: list[str] = []
    for vid in matches:
        if vid not in seen:
            seen.add(vid)
            unique_urls.append(f"https://www.youtube.com/watch?v={vid}")
    OUT_PATH.write_text("\n".join(unique_urls) + "\n", encoding="utf-8")
    print(f"Total matches: {len(matches)} | Unique video IDs: {len(unique_urls)} -> {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
