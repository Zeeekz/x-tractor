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

![Downloading a post](screenshots/download.png)

![Listing available formats](screenshots/formats.png)

## Features

- **No X Premium, no account** — works on any public post
- **Zero dependencies** — pure Python standard library; no `pip install`, no virtualenv
- **Interactive menu** — just launch it and press `1` / `2` / `3` (single URL, bulk links, quit)
- **Quality control** — grabs the best available by default, or cap it with `--quality 720`
- **Multi-video and image posts** — saves every video and photo attached to a post
- **Quoted posts** — also grabs media from the quoted post, credited to its author
- **Parallel downloads** — multi-link runs download up to 4 files at once with `--jobs`
- **Filename templates** — customize output paths with `--template` (supports subfolders)
- **Skip existing** — `--skip-existing` leaves already-downloaded files alone
- **Flexible input** — CLI args, stdin pipe, or paste raw text with URLs buried in it (`x.com` and `twitter.com` both fine)
- **Audio-only mode** — `--audio-only` extracts an mp3 (uses your system `ffmpeg`)
- **Format inspector** — `--list-formats` shows available qualities before downloading
- **Proxy and cookies** — `--proxy` for restricted networks, `--cookie` for login-gated posts
- **Scriptable** — `--json` outputs machine-readable results; `--version` reports the version
- **Smart rate-limit messages** — when X says 429, it tells you how long to wait

## Download & install

You only need **Python 3.9+** — nothing else to install. (`ffmpeg` is optional, needed only for `--audio-only`.)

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

### Option 3 — manual download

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
[3]  Quit
```

- Press `1` and paste a post URL
- Press `2` and paste as many links as you like (one per line, blank line to start)
- Press `3` to quit

After each download it drops back to the menu so you can keep going.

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
```

| Flag | Description |
| --- | --- |
| `-o`, `--output DIR` | Output directory (default: `downloads/` next to the script) |
| `--quality HEIGHT` | Cap video height, e.g. `720` or `1080p` (default: best available) |
| `--audio-only` | Save an mp3 instead of mp4 (requires `ffmpeg` in PATH) |
| `--list-formats` | List the video and image variants available for each URL and exit |
| `-j`, `--jobs N` | Parallel downloads for multi-link runs (default: `4`) |
| `--template TEMPLATE` | Filename template using `{username}`, `{id}`, `{title}`, `{date}`; `/` creates subfolders |
| `--skip-existing` | Skip files that already exist instead of overwriting them |
| `--proxy URL` | Send API and download requests through an HTTP(S) proxy |
| `--cookie STRING` | X cookies (`auth_token=...; ct0=...`) for login-gated posts |
| `--json` | Machine-readable JSON output (works with `--list-formats` and downloads) |
| `--version` | Print the version and exit |

## Output

Videos and images are saved to `downloads/` (next to the script) using the default template:

```
<username> - <media id> [<post text>].mp4
<username> - <media id> [<post text>].jpg
```

Videos are saved **as-is** at full original quality — no re-encoding, no quality loss. Images are saved at the largest available size.

Use `--template` to change the layout (the file extension is added automatically). Available placeholders:

| Placeholder | Value |
| --- | --- |
| `{username}` | Author's screen name (the quoted author for quoted-post media) |
| `{id}` | Media ID |
| `{title}` | Post text, cleaned for filenames |
| `{date}` | Post date, `YYYY-MM-DD` |

Re-running the same URL downloads it again and overwrites the old file, unless you pass `--skip-existing`.

## How it works

1. Pulls the tweet ID out of the post URL
2. Obtains X's public guest token (the same one the embeddable timeline uses — no login involved), or uses your `--cookie` when provided
3. Queries the public tweet-result endpoint for the post's media metadata, including media on quoted posts
4. Reads the available mp4 variants and photo sizes straight from the response; video files already contain both audio and video
5. Downloads everything to the output folder — with a progress bar for single files, or in parallel for batches

## Notes and limitations

- Public posts work out of the box — protected or NSFW/login-gated tweets need `--cookie` with your own X cookies
- Subject to X's rate limits; 429 errors include a suggested wait time
- X-Tractor talks to X's web endpoints directly. If X changes them, the constants at the top of `xtractor.py` (query ID, feature flags) may need a small update
- Retweets are unwrapped; media on quoted posts is included
- `--audio-only` applies to videos only — photos are skipped in that mode

## Development

Tests use only the standard library:

```bash
python3 -m unittest discover -s tests -v
```

CI runs the same tests on Python 3.9 and 3.12 via GitHub Actions.

## Disclaimer

Built for personal use — saving clips you're allowed to save. Respect creators' copyright and X's Terms of Service; please don't redistribute other people's videos without permission.

---

Made by **Zeekz** · [github.com/Zeeekz](https://github.com/Zeeekz)
