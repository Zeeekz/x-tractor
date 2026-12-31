<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo-light.svg" alt="X-Tractor" width="480">
  </picture>
</h1>

**Download videos and images from X (Twitter) without X Premium.**

X lets anyone watch a video, but actually saving it is locked behind an X Premium subscription (or third-party apps nagging you to sign in). X-Tractor skips all of that: give it a post's URL and it saves the video — and images — for you. No account, no login, no API keys, no Premium.

Created by **Zeekz**.

## Screenshots

![Interactive menu](screenshots/menu.png)

![Session settings](screenshots/settings.png)

![Downloading and converting a post](screenshots/download.png)

![Listing available formats](screenshots/formats.png)

## Features

- **No X Premium, no account** — works on any public post
- **Zero dependencies** — pure Python standard library; no `pip install`, no virtualenv
- **Interactive menu** — single URL, bulk links, users, threads, format listing, input files, and a full settings menu
- **Quality control** — grabs the best available by default, or cap it with `--quality 720`
- **Multi-video and image posts** — saves every video and photo attached to a post
- **Quoted posts** — also grabs media from the quoted post, credited to its author
- **Threads and profiles** — `--thread` grabs media from the whole conversation; `--user @alice` scans recent posts
- **Parallel downloads** — multi-link runs download up to 4 files at once with `--jobs`
- **Filename templates** — customize output paths with `--template` (supports subfolders and media metadata)
- **Media conversion** — `--format mkv` / `mp4` / `webm` / `mov` / `avi` for video, `jpg` / `png` / `webp` for images, or `mp3` for audio (uses `ffmpeg`)
- **HLS streams** — posts without mp4 variants can be saved with `ffmpeg`
- **Filters** — `--videos-only`, `--images-only`, and `--min-size 10MB`
- **Dry run** — `--dry-run` shows what would be downloaded without writing files
- **Resume downloads** — interrupted files keep a `.part` file and resume with HTTP Range
- **Duplicate media detection** — the same media ID is never downloaded twice in one run
- **Skip existing** — `--skip-existing` leaves already-downloaded files alone
- **Flexible input** — CLI args, `--input file.txt`, stdin pipe, or paste raw text with URLs buried in it
- **Run history** — `--manifest history.jsonl` appends machine-readable records of each result
- **Audio-only mode** — `--audio-only` extracts an mp3 (uses your system `ffmpeg`)
- **Format inspector** — `--list-formats` shows available qualities before downloading
- **Proxy and cookies** — `--proxy`, `--cookie`, `--cookie-file`, or `--cookies-from-browser`
- **Scriptable** — `--json` outputs machine-readable results; `--version` reports the version
- **Smart rate limits** — 429 responses retry automatically using the reset header (`--retries`)
- **Installable** — `pipx install .` or `pip install .` via `pyproject.toml`

## Download & install

You only need **Python 3.9+** — nothing else to install. (`ffmpeg` is optional, needed for `--audio-only`, `--format` conversion, and HLS streams.)

### Option 1 — one command (macOS / Linux)

```bash
curl -fsSLO https://raw.githubusercontent.com/Zeeekz/x-tractor/main/xtractor.py
chmod +x xtractor.py
./xtractor.py
```

### Option 2 — clone the repo

```bash
git clone https://github.com/Zeeekz/x-tractor.git
cd x-tractor
./xtractor.py
```

### Option 3 — install the command

```bash
pipx install .
# or: pip install .
xtractor --version
```

### Option 4 — manual download

Click the green **Code** button on GitHub → **Download ZIP**, unzip it, then run:

```bash
python3 xtractor.py
```

On Windows, use `python xtractor.py` instead.

## Usage

### Interactive mode (easiest)

```bash
python3 xtractor.py
```

You get a menu:

```
[1]  Download a single URL
[2]  Download multiple links
[3]  Download a user's recent posts
[4]  Download a whole thread
[5]  List available formats
[6]  Download links from a file
[7]  Settings
[8]  Quit
```

- Press `1`, `2`, or `6` and paste a URL, links (one per line), or a file path
- Press `3` for a user's recent media posts (usually needs cookies)
- Press `4` to download media from a whole conversation thread
- Press `5` to inspect available formats before downloading
- Press `7` to change output folder, quality, `--format` conversion, audio-only, media filters, minimum size, template, skip-existing, dry-run, parallel jobs, proxy, cookies, manifest, JSON, retries, and user limit
- Press `8` to quit

The active format, quality, media filter, and dry-run state are shown under the menu so you always know what mode you're in. Settings persist for the session; `Settings → Reset settings` restores them. After each download it drops back to the menu so you can keep going.

### Command line

```bash
# Download a post
python3 xtractor.py https://x.com/user/status/1234567890123456789

# Several at once
python3 xtractor.py <url1> <url2> <url3>

# Pipe links in (e.g. from a file or your clipboard — pbpaste on macOS)
pbpaste | python3 xtractor.py

# Cap the quality (default is the best available, which can be 4K and huge)
python3 xtractor.py --quality 720 https://x.com/user/status/1234567890123456789

# Save somewhere other than ./downloads
python3 xtractor.py -o ~/Videos https://x.com/user/status/1234567890123456789

# Audio only (mp3)
python3 xtractor.py --audio-only https://x.com/user/status/1234567890123456789

# See which qualities a post has before downloading
python3 xtractor.py --list-formats https://x.com/user/status/1234567890123456789

# Organize downloads into per-user folders with the post date
python3 xtractor.py --template "{username}/{date} - {id}" https://x.com/user/status/1234567890123456789

# Download several links 6 at a time, skipping anything already downloaded
python3 xtractor.py --jobs 6 --skip-existing <url1> <url2> <url3>

# Script-friendly output
python3 xtractor.py --list-formats --json https://x.com/user/status/1234567890123456789

# Route through a proxy, or pass cookies for login-gated posts
python3 xtractor.py --proxy http://127.0.0.1:8080 https://x.com/user/status/1234567890123456789
python3 xtractor.py --cookie "auth_token=...; ct0=..." https://x.com/user/status/1234567890123456789
python3 xtractor.py --cookie-file cookies.txt https://x.com/user/status/1234567890123456789
python3 xtractor.py --cookies-from-browser chrome https://x.com/user/status/1234567890123456789

# Download a whole thread / conversation
python3 xtractor.py --thread https://x.com/user/status/1234567890123456789

# Download recent media posts from a user (usually needs cookies)
python3 xtractor.py --user @alice --limit 20 --cookies-from-browser firefox

# Read URLs from a file and show what would be saved
python3 xtractor.py --input links.txt --dry-run

# Filter media
python3 xtractor.py --videos-only --min-size 5MB https://x.com/user/status/1234567890123456789
python3 xtractor.py --images-only --format png https://x.com/user/status/1234567890123456789

# Convert video to MKV (or mp4, webm, mov, avi)
python3 xtractor.py --format mkv https://x.com/user/status/1234567890123456789

# Save an mp3 (same as --audio-only)
python3 xtractor.py --format mp3 https://x.com/user/status/1234567890123456789

# Record each result in a JSON-lines manifest
python3 xtractor.py --manifest history.jsonl https://x.com/user/status/1234567890123456789
```

| Flag | Description |
| --- | --- |
| `-o`, `--output DIR` | Output directory (default: `downloads/` next to the script) |
| `--quality HEIGHT` | Cap video height, e.g. `720` or `1080p` (default: best available) |
| `--audio-only` | Save an mp3 instead of mp4 (requires `ffmpeg` in PATH) |
| `--format FORMAT` | Convert output: `mp4`, `mkv`, `webm`, `mov`, `avi`, `jpg`, `png`, `webp`, or `mp3` (video formats apply to videos, image formats to images; requires `ffmpeg`) |
| `--list-formats` | List the video and image variants available for each URL and exit |
| `-j`, `--jobs N` | Parallel downloads for multi-link runs (default: `4`) |
| `--template TEMPLATE` | Filename template using `{username}`, `{id}`, `{title}`, `{date}`, `{width}`, `{height}`, `{ext}`, `{type}`; `/` creates subfolders |
| `--skip-existing` | Skip files that already exist instead of overwriting them |
| `--videos-only` | Skip images and download videos only |
| `--images-only` | Skip videos and download images only |
| `--min-size SIZE` | Skip files smaller than `SIZE` (e.g. `500KB`, `10MB`) |
| `--thread` | Also download media from all posts in the conversation |
| `--user USERNAME` | Download media from a user's recent posts (repeatable; usually needs cookies) |
| `--limit N` | Maximum posts to inspect per `--user` (default: `20`) |
| `-i`, `--input FILE` | Read URLs from a file, one per line (can be repeated) |
| `--dry-run` | Show planned output paths without downloading or writing files |
| `--manifest FILE` | Append JSON-lines run history to `FILE` |
| `--proxy URL` | Send API and download requests through an HTTP(S) proxy |
| `--cookie STRING` | X cookies (`auth_token=...; ct0=...`) for login-gated posts |
| `--cookie-file FILE` | Load X cookies from a Netscape `cookies.txt` file |
| `--cookies-from-browser BROWSER` | Load X cookies from a local browser (`firefox`, `chrome`, `chromium`, `brave`, `edge`) |
| `--retries N` | Retries for rate-limited API requests (default: `3`) |
| `--json` | Machine-readable JSON output (works with `--list-formats` and downloads) |
| `--version` | Print the version and exit |

## Output

Videos and images are saved to `downloads/` (next to the script) using the default template:

```
<username> - <media id> [<post text>].mp4
<username> - <media id> [<post text>].jpg
```

Videos are saved **as-is** at full original quality — no re-encoding, no quality loss. Images are saved at the largest available size.

Use `--format` to convert output with `ffmpeg`. Video targets (`mp4`, `mkv`, `webm`, `mov`, `avi`) apply to videos; image targets (`jpg`, `png`, `webp`) apply to images; `mp3` extracts audio. Conversion first tries a lossless remux (`-c copy`) and falls back to re-encoding when the container requires it. Media of the other kind is left in its original format.

Use `--template` to change the layout (the file extension is added automatically). Available placeholders:

| Placeholder | Value |
| --- | --- |
| `{username}` | Author's screen name (the quoted author for quoted-post media) |
| `{id}` | Media ID |
| `{title}` | Post text, cleaned for filenames |
| `{date}` | Post date, `YYYY-MM-DD` |
| `{width}`, `{height}` | Selected video resolution or image dimensions |
| `{ext}` | Final output extension without the dot (after `--format`/`--audio-only`) |
| `{type}` | Media type: `video`, `animated_gif`, or `photo` |

Re-running the same URL downloads it again and overwrites the old file, unless you pass `--skip-existing`.

Partial downloads keep a `.part` file; the next run resumes with an HTTP `Range` request. Duplicate media IDs in the same run are skipped automatically. `--manifest FILE` appends one JSON object per result (timestamp, URL, kind, media ID, destination, status, size/error).

## How it works

1. Pulls the tweet ID out of the post URL (or resolves `--user` / `--thread` sources)
2. Obtains X's public guest token (the same one the embeddable timeline uses — no login involved), or uses your `--cookie` / cookie file / browser cookies when provided
3. Queries X's web GraphQL endpoints for media metadata, including quoted posts, conversation threads, and user timelines
4. Reads available mp4 variants, HLS playlists, and photo sizes from the response; video files already contain both audio and video
5. Downloads everything to the output folder — with resume support and a progress bar for single files, or in parallel for batches — and converts with `ffmpeg` when requested

## Notes and limitations

- Public posts work out of the box — protected or NSFW/login-gated tweets need `--cookie` with your own X cookies
- `--user` scans usually need login cookies: pass `--cookie`, `--cookie-file`, or `--cookies-from-browser`
- `--thread` includes media from all posts in the conversation, including replies
- `--format`, `--audio-only`, and HLS streams require `ffmpeg` in `PATH`
- Subject to X's rate limits; 429 responses automatically retry using the reset header (up to `--retries`, default 3). Longer waits are reported instead of blocking
- Browser cookie decryption supports Firefox everywhere; Chrome-family decryption relies on the system keychain/`openssl` and may not work on every platform (fall back to `--cookie-file`)
- X-Tractor talks to X's web endpoints directly. If X changes them, the constants at the top of `xtractor.py` (query IDs, feature flags) may need a small update
- Retweets are unwrapped; media on quoted posts is included
- `--audio-only` / `--format mp3` apply to videos only — photos are skipped in that mode

## Development

Tests use only the standard library:

```bash
python3 -m unittest discover -s tests -v
```

CI runs the same tests on Python 3.9 and 3.12 via GitHub Actions.

## Disclaimer

Built for personal use — saving clips you're allowed to save. Respect creators' copyright and X's Terms of Service; please don't redistribute other people's videos without permission.

## License

[MIT](LICENSE) © 2026 Zeekz

---

Made by **Zeekz** · [github.com/Zeeekz](https://github.com/Zeeekz)
