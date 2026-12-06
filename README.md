# lingq-yt (`lingq-youtube-batch`)

> [!IMPORTANT]
> **LingQ Paid Membership:** Batch importing requires an active **paid LingQ membership** (free accounts are capped at a small number of imported lessons and will return HTTP `402`/`403`).

Security-Hardened, `O(1)` streaming YouTube-to-LingQ batch CLI with deterministic title-first language locking, structured `state.jsonl` recovery, and hardcoded YouTube/LingQ rate budgets.

## Security & External Data Directory

- **Zero Chromium/DPAPI Decryption:** Never reads Chrome/Brave/Edge `Cookies` databases or Windows DPAPI keys.
- **Out-of-Repo Data & Secrets:** All runtime files (`state.jsonl`, `results.csv`, `report.md`, `rate_history.json`, `lingq_api_key.txt`, `cookies.txt`) are stored outside the Git repository in:
  - Windows: `%APPDATA%\lingq-yt\`
  - macOS/Linux: `~/.config/lingq-yt/`
- **Auth Modes:** `none` (default), `cookies-file` (`--cookies-file` for a burner profile's Netscape `cookies.txt`), `firefox-isolated` (`--firefox-profile <name>`).

## LingQ API Guidelines

- **Private-only lessons:** All imports force `isProtected=true` and `shared=false`.
- **Rate pacing:** Minimum `4.0` s spacing between LingQ `POST` requests, `12/hr` and `35/session` YouTube subtitle caps, `25.0` s + random jitter between videos, and immediate halt on HTTP `401`/`402`/`403`.

## Installation & Usage

```powershell
python -m pip install -e .[dev]
```

```powershell
# 1. Extract canonical YouTube URLs from a raw Markdown history dump
lingq-yt extract raw_history.md -o urls.txt

# 2. Import with title-first language locking and rate budgets
lingq-yt import urls.txt --resume

# 3. Open imported lessons in capped batches of 10 tabs
lingq-yt open --max-tabs 10 --browser brave

# 4. Mark imported lessons completed (safe default: markKnown=false)
lingq-yt complete --dry-run
lingq-yt complete --limit 5

# 5. Generate results.csv and report.md
lingq-yt report
```
