"""Unified CLI entry point for lingq-yt."""

from __future__ import annotations

import argparse
import concurrent.futures
import logging
import os
import platform
import re
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import requests

from .auth import default_data_dir, load_auth_config
from .lingq import LingQAuthOrQuotaError, LingQClient
from .models import ErrorCode, VideoRecord, utc_now_iso
from .parser import iter_youtube_urls, parse_video_id
from .rate_guard import (
    EXIT_CODE_RATE_BUDGET,
    MIN_INTER_VIDEO_DELAY_SEC,
    PER_VIDEO_HARD_TIMEOUT_SEC,
    CircuitBreakerOpen,
    RateBudgetExceeded,
    RateGuard,
)
from .security import RedactingFilter, redact_text
from .store import StateStore
from .youtube import (
    RateLimited429,
    SubtitleFetchError,
    check_track_mismatch,
    fetch_player_info,
    fetch_subtitles_direct,
    fetch_subtitles_ytdlp,
    is_music_video,
    resolve_language_for_player,
)


def _open_urls_paced(urls: list[str], browser: str = "default", tab_delay: float = 0.8) -> None:
    """Open URLs in bounded batches using subprocess.Popen or OS default."""
    if not urls:
        return
    system = platform.system()
    if system == "Windows" and browser == "brave":
        for p in (
            Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"),
            Path(os.environ.get("LOCALAPPDATA", "")) / r"BraveSoftware\Brave-Browser\Application\brave.exe",
        ):
            if p.is_file():
                subprocess.Popen([str(p), *urls])
                return
    for u in urls:
        if system == "Windows":
            os.startfile(u)  # type: ignore[attr-defined]
        elif system == "Darwin":
            subprocess.Popen(["open", u])
        else:
            subprocess.Popen(["xdg-open", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(tab_delay)


def _cmd_extract(args: argparse.Namespace) -> int:
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with out_path.open("w", encoding="utf-8") as f:
        for url in iter_youtube_urls(args.inputs):
            f.write(url + "\n")
            count += 1
    print(f"Extracted {count} unique YouTube URLs -> {redact_text(str(out_path))}")
    return 0


def _cmd_import(args: argparse.Namespace, data_dir: Path) -> int:
    auth = load_auth_config(
        data_dir=data_dir,
        auth_mode=args.auth_mode,
        cookies_file=Path(args.cookies_file) if args.cookies_file else None,
        firefox_profile=args.firefox_profile,
        lingq_api_key=args.lingq_api_key,
        yt_api_key=args.yt_api_key,
        allow_insecure_local_secrets=args.allow_insecure_local_secrets,
    )
    if not args.dry_run and not auth.lingq_api_key:
        print("LingQ API key required (set LINGQ_API_KEY or save in external config dir).", file=sys.stderr)
        return 2

    store = StateStore(data_dir)
    guard = RateGuard(data_dir / "rate_history.json", min_delay=args.delay)
    session = requests.Session()
    client = LingQClient(auth.lingq_api_key, session=session) if auth.lingq_api_key else None

    processed = 0
    imported_count = 0
    skipped_count = 0
    error_count = 0
    for url in iter_youtube_urls(args.inputs):
        vid = parse_video_id(url)
        if not vid:
            continue
        if args.resume and store.should_skip_on_resume(vid, recheck_errors=getattr(args, "recheck_errors", False)):
            continue
        if args.max_videos is not None and processed >= args.max_videos:
            break

        try:
            guard.check_budget()
        except RateBudgetExceeded as exc:
            print(redact_text(str(exc)), flush=True)
            store.export_views()
            return EXIT_CODE_RATE_BUDGET

        rec = VideoRecord(video_id=vid, url=url, attempts=1)
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                yt = pool.submit(fetch_player_info, session, vid).result(timeout=PER_VIDEO_HARD_TIMEOUT_SEC)
        except (concurrent.futures.TimeoutError, requests.RequestException) as exc:
            rec.status = "ERROR"
            rec.error_code = ErrorCode.ERR_TIMEOUT.value
            rec.error_detail = str(exc)[:200] if isinstance(exc, requests.RequestException) else None
            rec.retryable = True
            store.append(rec)
            error_count += 1
            print(f"[{vid}] ERROR: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_metadata_checks()
            continue
        except RateLimited429:
            rec.status = "ERROR"
            rec.error_code = ErrorCode.ERR_RATE_LIMITED_429.value
            rec.retryable = True
            store.append(rec)
            error_count += 1
            print(f"[{vid}] ERROR: {rec.error_code}", flush=True)
            try:
                guard.record_429()
            except CircuitBreakerOpen as cb:
                print(redact_text(str(cb)), flush=True)
                store.export_views()
                return EXIT_CODE_RATE_BUDGET
            processed += 1
            guard.wait_between_videos()
            continue

        details = yt.get("videoDetails") or {}
        play = yt.get("playabilityStatus") or {}
        if not details or play.get("status") not in {None, "OK"}:
            rec.status = "SKIPPED"
            rec.error_code = ErrorCode.ERR_UNAVAILABLE.value
            rec.error_detail = play.get("reason") or play.get("status")
            rec.retryable = False
            store.append(rec)
            skipped_count += 1
            print(f"[{vid}] SKIPPED: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_metadata_checks()
            continue

        rec.title = details.get("title") or ""
        rec.channel = details.get("author") or ""
        if is_music_video(yt):
            rec.status = "SKIPPED"
            rec.error_code = ErrorCode.ERR_MUSIC_VIDEO.value
            rec.retryable = False
            store.append(rec)
            skipped_count += 1
            print(f"[{vid}] SKIPPED: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_metadata_checks()
            continue

        renderer = (yt.get("captions") or {}).get("playerCaptionsTracklistRenderer", {}) or {}
        tracks = renderer.get("captionTracks") or []
        if not tracks:
            rec.status = "SKIPPED"
            rec.error_code = ErrorCode.ERR_NO_CAPTIONS.value
            rec.retryable = False
            store.append(rec)
            skipped_count += 1
            print(f"[{vid}] SKIPPED: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_metadata_checks()
            continue

        lock = resolve_language_for_player(yt, args.lang)
        if not lock:
            rec.status = "SKIPPED"
            rec.error_code = ErrorCode.ERR_UNSUPPORTED_LANG.value
            rec.retryable = False
            store.append(rec)
            skipped_count += 1
            print(f"[{vid}] SKIPPED: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_metadata_checks()
            continue

        rec.detected_lang = lock.detected_lang
        rec.target_lingq_lang = lock.target_lingq_lang
        rec.lang_confidence = lock.confidence
        rec.lang_lock_reason = lock.reason

        mismatch, found_track = check_track_mismatch(lock, tracks)
        if mismatch:
            rec.status = "ERROR"
            rec.error_code = ErrorCode.ERR_SUBTITLE_LANG_MISMATCH.value
            rec.subtitle_track_lang = found_track or ""
            rec.retryable = True
            store.append(rec)
            error_count += 1
            print(f"[{vid}] ERROR: {rec.error_code} ({rec.detected_lang} vs {rec.subtitle_track_lang})", flush=True)
            processed += 1
            guard.wait_between_metadata_checks()
            continue

        rec.subtitle_track_lang = found_track or lock.detected_lang
        try:
            subs = fetch_subtitles_direct(session, tracks, rec.subtitle_track_lang)
            if not subs:
                subs = fetch_subtitles_ytdlp(vid, rec.subtitle_track_lang, auth)
            guard.record_request()
        except RateLimited429:
            rec.status = "ERROR"
            rec.error_code = ErrorCode.ERR_RATE_LIMITED_429.value
            rec.retryable = True
            store.append(rec)
            error_count += 1
            print(f"[{vid}] ERROR: {rec.error_code}", flush=True)
            try:
                guard.record_429()
            except CircuitBreakerOpen as cb:
                print(redact_text(str(cb)), flush=True)
                store.export_views()
                return EXIT_CODE_RATE_BUDGET
            processed += 1
            guard.wait_between_videos()
            continue
        except SubtitleFetchError as exc:
            guard.record_request()
            rec.status = "ERROR"
            rec.error_code = ErrorCode.ERR_SUBTITLE_FETCH_FAILED.value
            rec.error_detail = str(exc)
            rec.retryable = True
            store.append(rec)
            error_count += 1
            print(f"[{vid}] ERROR: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_videos()
            continue

        if not subs:
            rec.status = "ERROR"
            rec.error_code = ErrorCode.ERR_SUBTITLE_FETCH_FAILED.value
            rec.error_detail = "yt-dlp produced no subtitle file"
            rec.retryable = True
            store.append(rec)
            error_count += 1
            print(f"[{vid}] ERROR: {rec.error_code}", flush=True)
            processed += 1
            guard.wait_between_videos()
            continue

        sub_name, sub_mime, sub_bytes, extractor = subs
        rec.extractor_used = extractor

        if args.dry_run:
            rec.status = "DRY_RUN"
            rec.retryable = True
            store.append(rec)
            print(f"[{vid}] {rec.target_lingq_lang} ({rec.lang_lock_reason}) -> DRY_RUN", flush=True)
        else:
            assert client is not None
            thumbs = (details.get("thumbnail") or {}).get("thumbnails") or []
            img = thumbs[-1].get("url") if thumbs else None
            try:
                res = client.import_lesson(
                    lang=rec.target_lingq_lang,
                    video_id=vid,
                    title=rec.title,
                    image_url=img,
                    sub_filename=sub_name,
                    sub_mime=sub_mime,
                    sub_bytes=sub_bytes,
                    collection=args.course,
                    collection_title=args.course_title,
                    level=args.level,
                    tags=args.tags,
                )
            except LingQAuthOrQuotaError as exc:
                rec.status = "ERROR"
                rec.error_code = ErrorCode.ERR_LINGQ_AUTH_OR_QUOTA.value
                rec.error_detail = str(exc)
                rec.retryable = False
                store.append(rec)
                store.export_views()
                print(redact_text(str(exc)), file=sys.stderr)
                return 4

            if (
                not res.success
                and res.error_code == ErrorCode.ERR_LINGQ_BAD_REQUEST
                and rec.extractor_used.startswith("innertube:direct:")
            ):
                try:
                    fb_subs = fetch_subtitles_ytdlp(vid, rec.subtitle_track_lang, auth)
                except (RateLimited429, SubtitleFetchError):
                    fb_subs = None
                if fb_subs:
                    sub_name, sub_mime, sub_bytes, extractor = fb_subs
                    rec.extractor_used = extractor
                    res = client.import_lesson(
                        lang=rec.target_lingq_lang,
                        video_id=vid,
                        title=rec.title,
                        image_url=img,
                        sub_filename=sub_name,
                        sub_mime=sub_mime,
                        sub_bytes=sub_bytes,
                        collection=args.course,
                        collection_title=args.course_title,
                        level=args.level,
                        tags=args.tags,
                    )

            if res.success:
                rec.status = "IMPORTED"
                rec.lingq_lesson_url = res.lesson_url
                rec.retryable = False
                if getattr(args, "complete", False) and rec.lingq_lesson_url:
                    m_lid = re.search(r"/lesson/(\d+)", rec.lingq_lesson_url)
                    if m_lid:
                        try:
                            comp_res = client.complete_lesson(
                                lang=rec.target_lingq_lang,
                                lesson_id=m_lid.group(1),
                                mark_known=bool(getattr(args, "mark_known", False)),
                            )
                            if comp_res.success:
                                rec.completed_at = utc_now_iso()
                                rec.completed_mark_known = bool(getattr(args, "mark_known", False))
                        except LingQAuthOrQuotaError as exc:
                            store.append(rec)
                            store.export_views()
                            print(redact_text(str(exc)), file=sys.stderr)
                            return 4
                store.append(rec)
                imported_count += 1
                comp_tag = " [COMPLETED]" if rec.completed_at else ""
                print(f"[{vid}] {rec.target_lingq_lang} -> {res.lesson_url}{comp_tag}", flush=True)
            else:
                rec.status = "ERROR"
                rec.error_code = res.error_code.value if res.error_code else None
                rec.error_detail = res.error_detail
                rec.retryable = res.error_code.retryable if res.error_code else True
                store.append(rec)
                error_count += 1
                detail = f" ({redact_text(rec.error_detail).splitlines()[0][:200]})" if rec.error_detail else ""
                print(f"[{vid}] ERROR: {rec.error_code}{detail}", flush=True)

        processed += 1
        guard.wait_between_videos()

    store.export_views()
    print(f"Done: {imported_count} imported, {skipped_count} skipped, {error_count} error(s) (processed {processed}).", flush=True)
    return 0


def _cmd_open(args: argparse.Namespace, data_dir: Path) -> int:
    store = StateStore(data_dir)
    to_open: list[VideoRecord] = []
    for rec in store.iter_latest_records():
        if rec.status == "IMPORTED" and rec.lingq_lesson_url and not rec.opened_at:
            to_open.append(rec)
            if len(to_open) >= args.max_tabs:
                break
    _open_urls_paced([r.lingq_lesson_url for r in to_open if r.lingq_lesson_url], args.browser, args.tab_delay)
    now = utc_now_iso()
    for r in to_open:
        r.opened_at = now
        store.append(r)
    print(f"Opened {len(to_open)} lesson(s) in {args.browser}.")
    return 0


def _cmd_report(data_dir: Path) -> int:
    store = StateStore(data_dir)
    imp, non_imp = store.export_views()
    print(f"Report generated: {imp} imported, {non_imp} non-imported.")
    return 0


def _cmd_complete(args: argparse.Namespace, data_dir: Path) -> int:
    if args.mark_known:
        print(
            "WARNING: --mark-known is enabled. Remaining unseen blue words in each completed lesson "
            "will be permanently marked as Known in LingQ.",
            file=sys.stderr,
        )

    client: LingQClient | None = None
    if not args.dry_run:
        auth = load_auth_config(
            data_dir=data_dir,
            auth_mode="none",
            lingq_api_key=args.lingq_api_key,
            allow_insecure_local_secrets=args.allow_insecure_local_secrets,
        )
        if not auth.lingq_api_key:
            print("LingQ API key required (set LINGQ_API_KEY or save in external config dir).", file=sys.stderr)
            return 2
        client = LingQClient(auth.lingq_api_key, session=requests.Session())

    store = StateStore(data_dir)
    processed = 0
    completed_count = 0

    for rec in store.iter_latest_records():
        if rec.status != "IMPORTED" or not rec.lingq_lesson_url:
            continue
        if rec.completed_at and not args.force:
            continue
        lang = rec.target_lingq_lang or rec.detected_lang
        if args.lang and lang != args.lang:
            continue
        if args.video_id and rec.video_id != args.video_id:
            continue
        if args.limit is not None and processed >= args.limit:
            break

        m = re.search(r"/lesson/(\d+)", rec.lingq_lesson_url)
        if not m:
            print(f"[{rec.video_id}] ERR_INVALID_LESSON_URL: {rec.lingq_lesson_url}", file=sys.stderr)
            if not args.dry_run:
                rec.error_code = ErrorCode.ERR_INVALID_LESSON_URL.value
                rec.error_detail = f"Could not parse lesson_id from {rec.lingq_lesson_url}"
                rec.retryable = False
                store.append(rec)
            processed += 1
            continue

        lesson_id = m.group(1)
        if args.dry_run:
            print(
                f"[DRY-RUN] [{rec.video_id}] POST /api/v3/{lang}/lessons/{lesson_id}/complete/ "
                f"markKnown={bool(args.mark_known)}"
            )
            processed += 1
            continue

        assert client is not None
        try:
            res = client.complete_lesson(lang=lang, lesson_id=lesson_id, mark_known=bool(args.mark_known))
        except LingQAuthOrQuotaError as exc:
            print(f"HALTING: {exc}", file=sys.stderr)
            store.export_views()
            return 2

        if res.success:
            rec.completed_at = utc_now_iso()
            rec.completed_mark_known = bool(args.mark_known)
            store.append(rec)
            completed_count += 1
            print(f"[{rec.video_id}] completed ({lang}/lesson/{lesson_id}, markKnown={bool(args.mark_known)})", flush=True)
        else:
            rec.error_code = res.error_code.value if res.error_code else None
            rec.error_detail = res.error_detail
            rec.retryable = res.error_code.retryable if res.error_code else False
            store.append(rec)
            print(f"[{rec.video_id}] {rec.error_code}: {rec.error_detail}", file=sys.stderr)

        processed += 1

    if not args.dry_run:
        store.export_views()
        print(f"Completed {completed_count} lesson(s) (processed {processed}).")
    else:
        print(f"Dry-run complete: {processed} lesson(s) would be marked completed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.getLogger().addFilter(RedactingFilter())
    parser = argparse.ArgumentParser(prog="lingq-yt", description="OpSec-hardened YouTube-to-LingQ batch CLI.")
    parser.add_argument("--work-dir", help="Override external data directory (default: OS config dir).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser("extract", help="Extract canonical YouTube URLs from text/Markdown.")
    p_ext.add_argument("inputs", nargs="+")
    p_ext.add_argument("-o", "--output", required=True)

    p_imp = sub.add_parser("import", help="Import YouTube videos into LingQ.")
    p_imp.add_argument("inputs", nargs="+")
    p_imp.add_argument("--lang")
    p_imp.add_argument("--course", type=int)
    p_imp.add_argument("--course-title")
    p_imp.add_argument("--level", type=int)
    p_imp.add_argument("--tags")
    p_imp.add_argument("--delay", type=float, default=MIN_INTER_VIDEO_DELAY_SEC)
    p_imp.add_argument("--max", type=int, dest="max_videos")
    p_imp.add_argument("--resume", action="store_true")
    p_imp.add_argument(
        "--recheck-errors",
        action="store_true",
        help="With --resume, retry previously skipped/errored non-imported videos.",
    )
    p_imp.add_argument(
        "--complete",
        action="store_true",
        help="Automatically mark each newly imported lesson as completed.",
    )
    p_imp.add_argument(
        "--mark-known",
        action="store_true",
        help="With --complete, also mark unseen blue words as Known in LingQ.",
    )
    p_imp.add_argument("--dry-run", action="store_true")
    p_imp.add_argument("--auth-mode", default="none", choices=["none", "cookies-file", "firefox-isolated"])
    p_imp.add_argument("--cookies-file")
    p_imp.add_argument("--firefox-profile")
    p_imp.add_argument("--lingq-api-key")
    p_imp.add_argument("--yt-api-key")
    p_imp.add_argument("--allow-insecure-local-secrets", action="store_true")

    p_open = sub.add_parser("open", help="Open unopened imported LingQ lessons in capped batches.")
    p_open.add_argument("--max-tabs", type=int, default=10)
    p_open.add_argument("--tab-delay", type=float, default=0.8)
    p_open.add_argument("--browser", default="default", choices=["default", "brave", "chrome", "firefox"])

    sub.add_parser("report", help="Generate results.csv and report.md from state.jsonl.")

    p_comp = sub.add_parser("compact", help="Compact state.jsonl to latest record per video.")
    p_mig = sub.add_parser("migrate", help="Migrate legacy results.csv into state.jsonl.")
    p_mig.add_argument("csv_path")

    p_done = sub.add_parser("complete", help="Mark imported LingQ lessons as completed.")
    p_done.add_argument("--lang", help="Only complete lessons in this target LingQ language.")
    p_done.add_argument("--video-id", help="Only complete the lesson for this YouTube video ID.")
    p_done.add_argument("--mark-known", action="store_true", help="Mark remaining blue words as Known (default: false).")
    p_done.add_argument("--limit", type=int, help="Maximum number of lessons to complete in this run.")
    p_done.add_argument("--dry-run", action="store_true", help="Print matching lessons without calling LingQ API.")
    p_done.add_argument("--force", action="store_true", help="Re-complete lessons even if completed_at is already set.")
    p_done.add_argument("--lingq-api-key")
    p_done.add_argument("--allow-insecure-local-secrets", action="store_true")

    p_ui = sub.add_parser("ui", help="Start the local vanilla JS .txt -> LingQ batch importer UI.")
    p_ui.add_argument("--port", type=int, default=8787)

    args = parser.parse_args(argv)
    data_dir = Path(args.work_dir) if args.work_dir else default_data_dir()

    if args.command == "extract":
        return _cmd_extract(args)
    if args.command == "import":
        return _cmd_import(args, data_dir)
    if args.command == "open":
        return _cmd_open(args, data_dir)
    if args.command == "report":
        return _cmd_report(data_dir)
    if args.command == "compact":
        n = StateStore(data_dir).compact()
        print(f"Compacted state.jsonl ({n} records).")
        return 0
    if args.command == "migrate":
        n = StateStore(data_dir).migrate_results_csv(Path(args.csv_path))
        print(f"Migrated {n} records.")
        return 0
    if args.command == "complete":
        return _cmd_complete(args, data_dir)
    if args.command == "ui":
        from .web_ui import serve_ui

        serve_ui(port=args.port)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
