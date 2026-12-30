# lingq-yt (`lingq-youtube-batch`)

[![CI](https://github.com/HipolitoB/lingq-youtube-batch/actions/workflows/ci.yml/badge.svg)](https://github.com/HipolitoB/lingq-youtube-batch/actions/workflows/ci.yml)

## About

`lingq-yt` is a fast, resumable CLI batch importer that extracts YouTube links (including raw YouTube watch-history Markdown pastes), detects each video's native language from its title and script before subtitle selection, imports private lessons into LingQ, opens lessons in paced browser batches, and marks lessons completed in bulk.

> [!NOTE]
> **Paid LingQ Membership Recommended:** This tool works best with an active **paid LingQ membership**, since free LingQ accounts restrict the number of imported lessons and created LingQs.

## Web UI Preview

![lingq-yt Batch .txt Importer Web UI](assets/web-ui-preview.png)

## Features

- **Title-First Language Detection:** Locks native language from title and channel Unicode scripts (`zh`, `ja`, `ko`, `ru`, `he`, `ar`, `el`, and Latin languages) before downloading captions, and routes languages without dedicated LingQ sections (e.g., `eu -> es`, `gl -> pt`) to their closest supported target language.
- **Low-Memory Resumable Pipeline:** Streams URL lists and watch-history exports line by line into persistent JSONL state with automatic CSV and Markdown audit reports.
- **Adaptive Pacing & Recovery:** Respects YouTube and LingQ server limits with built-in delays, rate-limit circuit breakers, and smart `--resume` skipping.
- **Paced Browser Opener & Bulk Completion:** Opens imported lessons in bounded tab batches (`lingq-yt open`) and completes lessons in bulk (`lingq-yt complete`) with safe defaults.

## Privacy & Safety

- **Local & Private by Default:** API keys, input URL lists, and progress logs live in your OS user configuration folder outside the repository so personal watch history and credentials are never committed to Git.
- **Private LingQ Lessons Only:** Every imported video is created strictly as a private lesson in your own account—never shared to LingQ's public library.
- **No Browser Credential Extraction:** Runs without reading or decrypting your browser's saved passwords or session databases.
- **Non-Destructive Completion:** `lingq-yt complete` preserves unknown (blue) words by default (`markKnown: false`) unless you explicitly pass `--mark-known`.

## How to Use

### Installation

```bash
pip install -e .
```

### Configuration

Set your personal `LINGQ_API_KEY` (and optional `YOUTUBE_API_KEY`) as environment variables, or save them in your OS user configuration directory (`%APPDATA%\lingq-yt\` on Windows, `~/.config/lingq-yt/` on macOS/Linux):

```powershell
$env:LINGQ_API_KEY = "your-lingq-api-token"
```

### Workflow Commands

```powershell
# Launch the local JavaScript .txt -> LingQ Batch Importer UI (http://127.0.0.1:8787/)
lingq-yt ui --port 8787

# Extract and deduplicate YouTube URLs from plain text or watch-history Markdown
lingq-yt extract raw_history.md -o urls.txt

# Classify videos and import private lessons into LingQ
lingq-yt import urls.txt --resume

# Open imported lessons in paced browser tab batches
lingq-yt open --max-tabs 10 --browser brave

# Preview and mark imported lessons completed (preserves blue words by default)
lingq-yt complete --dry-run
lingq-yt complete
# Add --mark-known to mark remaining unseen words as known, or --force to re-run
lingq-yt complete --mark-known --force

# Export results.csv and report.md
lingq-yt report
```

### LingQ Terms of Use Note

Please use your own personal LingQ API key for private study only, in accordance with LingQ's Terms of Service.
