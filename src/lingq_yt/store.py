"""Streaming append-only JSONL state store and CSV/Markdown view generators."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Iterator

from .models import VideoRecord
from .security import redact_text


class StateStore:
    """Low-memory append-only state.jsonl store with compact in-memory index."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.state_path = data_dir / "state.jsonl"
        self.results_csv_path = data_dir / "results.csv"
        self.report_md_path = data_dir / "report.md"
        # Compact index: video_id -> (status, retryable)
        self.index: dict[str, tuple[str, bool]] = {}
        self.completed_ids: set[str] = set()
        self._load_index()

    def _load_index(self) -> None:
        if not self.state_path.is_file():
            return
        with self.state_path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    vid = obj.get("video_id")
                    if vid:
                        self.index[vid] = (obj.get("status", ""), bool(obj.get("retryable", True)))
                        if obj.get("completed_at"):
                            self.completed_ids.add(vid)
                        else:
                            self.completed_ids.discard(vid)
                except json.JSONDecodeError:
                    continue

    def should_skip_on_resume(self, video_id: str, recheck_errors: bool = False) -> bool:
        """Skip IMPORTED and non-retryable records (unless recheck_errors=True)."""
        entry = self.index.get(video_id)
        if not entry:
            return False
        status, retryable = entry
        if status == "IMPORTED":
            return True
        if recheck_errors:
            return False
        return not retryable

    def append(self, record: VideoRecord) -> None:
        """Atomically append a VideoRecord line to state.jsonl and update compact index."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = record.to_dict()
        if payload.get("error_detail"):
            payload["error_detail"] = redact_text(str(payload["error_detail"]))
        line = json.dumps(payload, ensure_ascii=False)
        with self.state_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.index[record.video_id] = (record.status, record.retryable)
        if record.completed_at:
            self.completed_ids.add(record.video_id)
        else:
            self.completed_ids.discard(record.video_id)

    def iter_latest_records(self) -> Iterator[VideoRecord]:
        """Stream deduplicated latest records without holding all in memory."""
        if not self.state_path.is_file():
            return
        latest_lines: dict[str, str] = {}
        with self.state_path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                    vid = obj.get("video_id")
                    if vid:
                        latest_lines[vid] = s
                except json.JSONDecodeError:
                    continue
        for s in latest_lines.values():
            yield VideoRecord.from_dict(json.loads(s))

    def compact(self) -> int:
        """Deduplicate state.jsonl in-place, keeping only latest record per video_id."""
        if not self.state_path.is_file():
            return 0
        tmp = self.state_path.with_suffix(".jsonl.tmp")
        count = 0
        with tmp.open("w", encoding="utf-8") as out:
            for rec in self.iter_latest_records():
                out.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
                count += 1
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(self.state_path)
        return count

    def export_views(self) -> tuple[int, int]:
        """Stream results.csv and report.md from state.jsonl."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        imported = 0
        completed = 0
        non_imported = 0
        with (
            self.results_csv_path.open("w", newline="", encoding="utf-8") as cf,
            self.report_md_path.open("w", encoding="utf-8") as rf,
        ):
            writer = csv.DictWriter(
                cf,
                fieldnames=["id", "title", "lang", "track", "status", "completed_at"],
            )
            writer.writeheader()
            rf.write("# LingQ YouTube Batch Report\n\n")
            for rec in self.iter_latest_records():
                status_val = rec.lingq_lesson_url if rec.status == "IMPORTED" and rec.lingq_lesson_url else rec.status
                writer.writerow({
                    "id": rec.video_id,
                    "title": rec.title,
                    "lang": rec.target_lingq_lang or rec.detected_lang,
                    "track": rec.extractor_used or rec.subtitle_track_lang,
                    "status": status_val,
                    "completed_at": rec.completed_at or "",
                })
                if rec.status == "IMPORTED":
                    imported += 1
                    if rec.completed_at:
                        completed += 1
                else:
                    non_imported += 1
                    rf.write(
                        f"- `{rec.video_id}` | `{rec.error_code or rec.status}` | "
                        f"lang=`{rec.detected_lang or '-'}` | {rec.url} | {rec.title}\n"
                    )
            rf.write(f"\n**Summary:** {imported} imported ({completed} completed), {non_imported} non-imported.\n")
        return imported, non_imported

    def migrate_results_csv(self, csv_path: Path) -> int:
        """One-time migration from legacy results.csv into state.jsonl."""
        if not csv_path.is_file():
            return 0
        migrated = 0
        with csv_path.open("r", newline="", encoding="utf-8", errors="replace") as f:
            for row in csv.DictReader(f):
                vid = (row.get("id") or "").strip()
                if not vid or vid in self.index:
                    continue
                raw_status = (row.get("status") or "").strip()
                is_ok = raw_status.startswith("https://")
                rec = VideoRecord(
                    video_id=vid,
                    url=f"https://www.youtube.com/watch?v={vid}",
                    title=row.get("title") or "",
                    detected_lang=row.get("lang") or "",
                    target_lingq_lang=row.get("lang") or "",
                    extractor_used=row.get("track") or "",
                    status="IMPORTED" if is_ok else "SKIPPED",
                    error_code=None if is_ok else "ERR_NO_CAPTIONS",
                    error_detail=None if is_ok else raw_status,
                    retryable=not is_ok,
                    lingq_lesson_url=raw_status if is_ok else None,
                )
                self.append(rec)
                migrated += 1
        return migrated
