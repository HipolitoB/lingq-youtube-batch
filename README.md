# LingQ YouTube Batch Importer

Standalone Python tool that replicates the **LingQ Importer v3.0.0** browser extension pipeline for bulk YouTube-to-LingQ imports without opening YouTube tabs manually.

## Known Issues & Disclaimer

- **Windows Chromium / Brave Cookie Decryption (`Failed to decrypt with DPAPI`):** On Windows, `yt-dlp --cookies-from-browser brave` (and Chrome/Edge) fails both when the browser is open (locked SQLite DB) and on Chromium v127+ due to App-Bound Encryption. Use `--cookies-browser none` or `--cookies-browser firefox` instead.

## Roadmap

- **Cookies file support (`--cookies cookies.txt`):** Allow passing an exported Netscape `cookies.txt` file to `yt-dlp` instead of `--cookies-from-browser`.
- **Local transcription fallback (`faster-whisper`):** Download audio-only via `yt-dlp` and transcribe locally to `.srt`/`.vtt` to bypass YouTube `timedtext` HTTP 429 limits completely.
- **LingQ lesson dedupe:** Query existing LingQ lessons before uploading to avoid duplicate imports.

- **YouTube URL validation (`is_youtube_url`)**: verifies URLs belong to YouTube (`youtube.com`, `youtu.be`, `shorts`, `live`) before fetching.
- **Subtitle pre-check (`has_subtitles`)**: skips videos without captions before attempting any upload.
- **Smart language detection (`detect_language_from_clues`)**: detects the spoken language from `audioTracks` / auto-generated ASR (`a.*`) tracks and metadata/script clues, or accepts an explicit `--lang` override.
- **Interactive prompter (`--prompt` or no arguments)**: securely prompts for your LingQ API key, URLs or `@urls.txt`, target language, and course title.
- **Rate-limit safe (`--delay`, `--resume`, `--max`)**: waits `5.0` s between videos by default, backs off on YouTube HTTP 429, saves progress incrementally to `results.csv`, and resumes cleanly.

## Setup

1. Install dependencies:
   ```powershell
   python -m pip install -r requirements.txt
   ```
2. Get your LingQ API key from [https://www.lingq.com/accounts/apikey/](https://www.lingq.com/accounts/apikey/) and either:
   - Run `python lingq_yt_import.py` with no arguments to use the **interactive prompter**, **or**
   - Set the `LINGQ_API_KEY` environment variable, **or**
   - Save the key in `lingq_api_key.txt` (gitignored).
3. Copy `urls.example.txt` to `urls.txt` and add your YouTube URLs (one per line).

## Usage Examples

- **Interactive prompter (easiest):**
  ```powershell
  python lingq_yt_import.py
  ```
- **Test subtitle extraction without uploading (`--dry-run`):**
  ```powershell
  python lingq_yt_import.py "https://www.youtube.com/watch?v=VIDEO_ID" --dry-run
  ```
- **Import a single video and open the LingQ lesson immediately in your OS default browser:**
  ```powershell
  python lingq_yt_import.py "https://www.youtube.com/watch?v=VIDEO_ID" --open
  ```
- **Extract unique YouTube links from a raw markdown/text paste (`raw_links.md` -> `urls.txt`):**
  ```powershell
  python extract_links.py
  ```
- **Import a batch of videos from `urls.txt` (in PowerShell, quote `'@urls.txt'`):**
  ```powershell
  python lingq_yt_import.py '@urls.txt'
  ```
- **Resume an interrupted or rate-limited batch in chunks (e.g., 40 videos at a time):**
  ```powershell
  python lingq_yt_import.py '@urls.txt' --resume --max 40
  ```
- **Import into a specific language and course:**
  ```powershell
  python lingq_yt_import.py '@urls.txt' --lang ja --course-title "YouTube Imports" --delay 5.0
  ```
- **Export an entire YouTube playlist to `urls.txt` using `yt-dlp`:**
  ```powershell
  yt-dlp --flat-playlist --print url "https://www.youtube.com/playlist?list=..." > urls.txt
  python lingq_yt_import.py '@urls.txt' --lang es
  ```
