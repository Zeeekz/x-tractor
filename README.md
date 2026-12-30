# x-tractor

**Download videos from X (Twitter) without X Premium.**

X lets anyone watch a video, but actually saving it is locked behind an X Premium subscription (or third-party apps nagging you to sign in). x-tractor skips all of that: give it a post's URL and it saves the video for you — no account, no login, no API keys, no Premium.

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
- **Multi-video posts** — saves every video attached to a post
- **Flexible input** — CLI args, stdin pipe, or paste raw text with URLs buried in it (`x.com` and `twitter.com` both fine)
- **Audio-only mode** — `--audio-only` extracts an mp3 (uses your system `ffmpeg`)
- **Format inspector** — `--list-formats` shows available qualities before downloading
- **Never skips** — always downloads fresh and overwrites any existing copy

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
```

| Flag | Description |
| --- | --- |
| `-o`, `--output DIR` | Output directory (default: `downloads/` next to the script) |
| `--quality HEIGHT` | Cap video height, e.g. `720` or `1080p` (default: best available) |
| `--audio-only` | Save an mp3 instead of mp4 (requires `ffmpeg` in PATH) |
| `--list-formats` | List the video variants available for each URL and exit |

## Output

Videos are saved to `downloads/` (next to the script) as:

```
<username> - <video id> [<post text>].mp4
```

The mp4 is saved **as-is** at full original quality — no re-encoding, no quality loss. Re-running the same URL downloads it again and overwrites the old file.

## How it works

1. Pulls the tweet ID out of the post URL
2. Obtains X's public guest token (the same one the embeddable timeline uses — no login involved)
3. Queries the public tweet-result endpoint for the post's media metadata
4. Reads the available mp4 variants straight from the response and downloads the highest-resolution one (these files already contain both video and audio)
5. Writes it to the output folder with a progress bar

## Notes and limitations

- Public posts only — protected, NSFW/login-gated tweets will report an error instead of downloading
- Subject to X's rate limits; if you hammer it, wait a bit and try again
- x-tractor talks to X's web endpoints directly. If X changes them, the constants at the top of `xtractor.py` (query ID, feature flags) may need a small update
- Downloads the videos attached to the linked post itself (quoted-post videos and image-only posts are not handled)

## Disclaimer

Built for personal use — saving clips you're allowed to save. Respect creators' copyright and X's Terms of Service; please don't redistribute other people's videos without permission.

---

Made by **Zeekz** · [github.com/Zeeekz](https://github.com/Zeeekz)
