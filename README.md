# x-tractor

**Download videos from X (Twitter) without X Premium.**

X lets anyone watch a video, but actually saving it is locked behind an X Premium subscription (or third-party apps pushing you to sign in). x-tractor skips all of that: give it a post's URL and it saves the video for you — no account, no login, no API keys, no Premium.

Created by **Zeekz**.

## Features

- **No X Premium, no account** — works on any public post
- **Zero dependencies** — pure Python standard library; no `pip install`, no virtualenv
- **Interactive menu** — just launch it and press `1` / `2` / `3` (single URL, bulk links, quit)
- **Best quality automatically** — picks the highest resolution mp4 the post offers
- **Multi-video posts** — saves every video attached to a post
- **Flexible input** — CLI args, stdin pipe, or paste raw text with URLs buried in it (`x.com` and `twitter.com` both fine)
- **Audio-only mode** — `--audio-only` extracts an mp3 (uses your system `ffmpeg`)
- **Format inspector** — `--list-formats` shows available qualities before downloading
- **Never skips** — always downloads fresh and overwrites any existing copy

## Usage

### Interactive mode

```bash
python3 xtractor.py
```

Shows the menu:

```
[1]  Download a single URL
[2]  Download multiple links
[3]  Quit
```

### Command line

```bash
# Download one or more posts
python3 xtractor.py https://x.com/user/status/1234567890123456789

# Several at once
python3 xtractor.py <url1> <url2> <url3>

# Pipe links in (e.g. from a file or clipboard)
pbpaste | python3 xtractor.py

# Save somewhere other than ./downloads
python3 xtractor.py -o ~/Videos https://x.com/user/status/1234567890123456789

# Audio only (mp3)
python3 xtractor.py --audio-only https://x.com/user/status/1234567890123456789

# See which qualities a post has
python3 xtractor.py --list-formats https://x.com/user/status/1234567890123456789
```

| Flag | Description |
| --- | --- |
| `-o`, `--output DIR` | Output directory (default: `downloads/` next to the script) |
| `--audio-only` | Save an mp3 instead of mp4 (requires `ffmpeg` in PATH) |
| `--list-formats` | List the video variants available for each URL and exit |

Videos are saved as `<username> - <video id> [<post text>].mp4`.

## How it works

1. Pulls the tweet ID out of the post URL
2. Obtains X's public guest token (the same one the embeddable timeline uses — no login involved)
3. Queries the public tweet-result endpoint for the post's media metadata
4. Reads the available mp4 variants straight from the response and downloads the highest-resolution one (these files already contain both video and audio)
5. Writes it to the output folder with a progress bar

## Requirements

- **Python 3.9+** — that's it. No third-party packages.
- **`ffmpeg`** — optional, only needed for `--audio-only`

## Notes and limitations

- Public posts only — protected, NSFW/login-gated tweets will report an error instead of downloading
- Subject to X's rate limits; if you hammer it, wait a bit and try again
- x-tractor talks to X's web endpoints directly. If X changes them, the constants at the top of `xtractor.py` (query ID, feature flags) may need a small update
- Downloads the videos attached to the linked post itself (quoted-post videos and image-only posts are not handled)
- The mp4 is downloaded **as-is** at full original quality — no re-encoding, no quality loss

## Disclaimer

Built for personal use — saving clips you're allowed to save. Respect creators' copyright and X's Terms of Service; please don't redistribute other people's videos without permission.

---

Made by **Zeekz** · [github.com/Zeeekz](https://github.com/Zeeekz)
