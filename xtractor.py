#!/usr/bin/env python3
"""Download videos from X/Twitter posts."""

import argparse
import gzip
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

for _ca_bundle in ("/etc/ssl/cert.pem", "/etc/pki/tls/certs/ca-bundle.crt"):
    if "SSL_CERT_FILE" not in os.environ and Path(_ca_bundle).exists():
        os.environ["SSL_CERT_FILE"] = _ca_bundle
        break

URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/[^\s<>\"']+",
    re.IGNORECASE,
)
BARE_URL_RE = re.compile(r"^(?:www\.|mobile\.)?(?:x|twitter)\.com/", re.IGNORECASE)
TWITTER_HOST_RE = re.compile(
    r"^https?://(?:www\.|mobile\.)?twitter\.com/", re.IGNORECASE
)
STATUS_ID_RE = re.compile(r"/status(?:es)?/(\d+)")

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTDIR = SCRIPT_DIR / "downloads"
TRAILING_JUNK = ".,;:!?)]}>\"'"

BANNER_LINES = [
    "██╗  ██╗  ████████╗██████╗  █████╗  ██████╗████████╗ ██████╗ ██████╗ ",
    "╚██╗██╔╝  ╚══██╔══╝██╔══██╗██╔══██╗██╔════╝╚══██╔══╝██╔═══██╗██╔══██╗",
    " ╚███╔╝█████╗██║   ██████╔╝███████║██║        ██║   ██║   ██║██████╔╝",
    " ██╔██╗╚════╝██║   ██╔══██╗██╔══██║██║        ██║   ██║   ██║██╔══██╗",
    "██╔╝ ██╗     ██║   ██║  ██║██║  ██║╚██████╗   ██║   ╚██████╔╝██║  ██║",
    "╚═╝  ╚═╝     ╚═╝   ╚═╝  ╚═╝╚═╝  ╚═╝ ╚═════╝   ╚═╝    ╚═════╝ ╚═╝  ╚═╝",
]
BANNER_COLOR_GRADIENT = [51, 45, 39, 63, 99, 163]

BEARER_TOKEN = "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
GUEST_ACTIVATE_URL = "https://api.x.com/1.1/guest/activate.json"
TWEET_RESULT_URL = "https://x.com/i/api/graphql/2ICDjqPd81tulZcYrtpTuQ/TweetResultByRestId"
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-us,en;q=0.5",
    "Sec-Fetch-Mode": "navigate",
    "Authorization": f"Bearer {BEARER_TOKEN}",
    "Accept-Encoding": "identity",
    "Connection": "close",
}
GRAPHQL_FEATURES = {
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "tweetypie_unmention_optimization_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "view_counts_everywhere_api_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": False,
    "tweet_awards_web_tipping_enabled": False,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "longform_notetweets_inline_media_enabled": True,
    "responsive_web_graphql_exclude_directive_enabled": True,
    "verified_phone_label_enabled": False,
    "responsive_web_media_download_video_enabled": False,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
}


class XError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def paint(color_code: int, text: str) -> str:
    return f"\033[38;5;{color_code}m{text}\033[0m"


def print_banner() -> None:
    print()
    for line, color_code in zip(BANNER_LINES, BANNER_COLOR_GRADIENT):
        print(paint(color_code, line))
    print(paint(245, "  X / Twitter video downloader"))
    print()


def extract_urls(text: str) -> list[str]:
    return [m.group(0).rstrip(TRAILING_JUNK) for m in URL_RE.finditer(text)]


def normalize_url(url: str) -> str:
    return TWITTER_HOST_RE.sub("https://x.com/", url)


def collect_urls(args: list[str]) -> list[str]:
    raw = list(args)
    if not raw:
        if sys.stdin.isatty():
            return []
        raw = [sys.stdin.read()]
    urls = []
    for chunk in raw:
        found = extract_urls(chunk)
        if not found:
            for token in chunk.split():
                if BARE_URL_RE.match(token):
                    found.append("https://" + token.rstrip(TRAILING_JUNK))
        urls.extend(found)
    seen = set()
    unique = []
    for url in urls:
        normalized = normalize_url(url)
        if normalized not in seen:
            seen.add(normalized)
            unique.append(normalized)
    return unique


def format_bytes(n: float) -> str:
    if n < 1024:
        return f"{int(n)}B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}"
    return f"{n:.1f}GB"


def extract_tweet_id(url: str) -> str:
    match = STATUS_ID_RE.search(url)
    if not match:
        raise XError("no tweet status ID found in URL")
    return match.group(1)


def _error_detail(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return ""
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if errors:
        return ", ".join(
            str(e.get("message", "")) for e in errors if isinstance(e, dict)
        )
    return ""


class XClient:
    def __init__(self):
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies)
        )
        self._guest_token = None

    def _open(self, url, data=None, headers=None):
        merged = dict(REQUEST_HEADERS)
        if headers:
            merged.update(headers)
        request = urllib.request.Request(
            url, data=data, headers=merged, method="POST" if data is not None else "GET"
        )
        try:
            return self.opener.open(request, timeout=30)
        except urllib.error.HTTPError as exc:
            body = exc.read()
            if exc.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    body = gzip.decompress(body)
                except OSError:
                    pass
            detail = _error_detail(body)
            if exc.code == 404:
                message = "tweet not found (deleted or removed)"
            elif exc.code == 429:
                message = "rate limited by X — wait a bit and try again"
            elif exc.code in (401, 403):
                message = "X refused the request (auth or rate limit)"
            else:
                message = f"X API returned HTTP {exc.code}"
            if detail:
                message += f": {detail}"
            raise XError(message, status=exc.code) from None
        except urllib.error.URLError as exc:
            raise XError(f"network error: {exc.reason}") from None

    def _read_json(self, response):
        raw = response.read()
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))

    def guest_token(self) -> str:
        if not self._guest_token:
            response = self._open(
                GUEST_ACTIVATE_URL,
                data=b"",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            token = self._read_json(response).get("guest_token")
            if not token:
                raise XError("could not retrieve a guest token from X")
            self._guest_token = token
        return self._guest_token

    def fetch_tweet(self, tweet_id: str) -> dict:
        variables = {
            "tweetId": tweet_id,
            "withCommunity": False,
            "includePromotedContent": False,
            "withVoice": False,
        }
        query = urllib.parse.urlencode(
            {
                "variables": json.dumps(variables, separators=(",", ":")),
                "features": json.dumps(GRAPHQL_FEATURES, separators=(",", ":")),
                "fieldToggles": json.dumps(
                    {"withArticleRichContentState": False}, separators=(",", ":")
                ),
            }
        )
        url = f"{TWEET_RESULT_URL}?{query}"
        for attempt in (0, 1):
            try:
                response = self._open(url, headers={"X-Guest-Token": self.guest_token()})
                return self._read_json(response)
            except XError as exc:
                if attempt == 0 and exc.status in (401, 403):
                    self._guest_token = None
                    continue
                raise
        raise XError("X refused the request (auth or rate limit)")


def clean_title(text: str) -> str:
    text = re.sub(r"\s+https?://\S+", "", text)
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"[\\/:*?\"<>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:80]


def video_formats(variants: list) -> list[dict]:
    formats = []
    for variant in variants:
        if variant.get("content_type") != "video/mp4" or not variant.get("url"):
            continue
        match = re.search(r"/(\d{2,4})x(\d{2,4})/", variant["url"])
        width, height = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
        bitrate = int(variant.get("bitrate") or 0)
        formats.append(
            {
                "url": variant["url"],
                "width": width,
                "height": height,
                "bitrate": bitrate,
                "area": width * height,
                "id": f"http-{bitrate // 1000}" if bitrate else "http",
            }
        )
    formats.sort(key=lambda f: (f["area"], f["bitrate"]))
    return formats


def pick_format(formats: list[dict], max_height=None) -> dict:
    if max_height:
        capped = [f for f in formats if f["height"] and f["height"] <= max_height]
        if capped:
            return capped[-1]
    return formats[-1]


def parse_quality(value: str) -> int:
    match = re.fullmatch(r"(\d{3,4})p?", str(value).strip().lower())
    if not match:
        raise argparse.ArgumentTypeError("quality must be a height like 720 or 1080p")
    return int(match.group(1))


def parse_tweet_payload(payload: dict, tweet_id: str) -> dict:
    result = ((payload.get("data") or {}).get("tweetResult") or {}).get("result")
    if not result:
        errors = payload.get("errors") or []
        if errors:
            detail = ", ".join(str(e.get("message", "")) for e in errors)
            raise XError(f"X API error: {detail}")
        raise XError("tweet not found (deleted or removed)")

    while True:
        typename = result.get("__typename")
        if typename == "TweetTombstone" or "tombstone" in result:
            raise XError("tweet is unavailable (deleted or protected)")
        if typename == "TweetUnavailable":
            reason = result.get("reason") or "unavailable"
            if reason in ("Protected", "NsfwLoggedOut", "NsfwViewerHasNoStatedAge"):
                raise XError(f"tweet requires login: {reason}")
            raise XError(f"tweet is unavailable: {reason}")
        if typename == "TweetWithVisibilityResults":
            result = result.get("tweet") or {}
            continue
        legacy = result.get("legacy") or {}
        inner = (legacy.get("retweeted_status_result") or {}).get("result")
        if inner:
            result = inner
            continue
        break

    legacy = result.get("legacy") or {}
    if not legacy:
        raise XError("tweet not found (deleted or removed)")
    user = (
        (((result.get("core") or {}).get("user_results") or {}).get("result") or {}).get(
            "legacy"
        )
        or {}
    )

    entities = legacy.get("extended_entities") or legacy.get("entities") or {}
    videos = []
    for media in entities.get("media") or []:
        if media.get("type") not in ("video", "animated_gif"):
            continue
        formats = video_formats((media.get("video_info") or {}).get("variants") or [])
        if not formats:
            continue
        videos.append(
            {"id": media.get("id_str") or tweet_id, "type": media.get("type"), "formats": formats}
        )
    if not videos:
        raise XError("no video could be found in this tweet")

    raw_text = legacy.get("full_text") or legacy.get("text") or ""
    return {
        "id": tweet_id,
        "screen_name": user.get("screen_name") or tweet_id,
        "name": user.get("name") or "",
        "title": clean_title(raw_text),
        "videos": videos,
    }


def print_progress(state: dict, label: str, downloaded: int, total: int) -> None:
    elapsed = max(time.time() - state["start"], 0.001)
    speed = downloaded / elapsed
    if total:
        line = f"  {label}: {downloaded / total * 100:5.1f}%"
    else:
        line = f"  {label}: {format_bytes(downloaded)}"
    line += f"  {format_bytes(speed)}/s"
    if total:
        eta = (total - downloaded) / max(speed, 1)
        line += f"  ETA {int(eta)}s"
    print("\r" + line.ljust(96), end="", flush=True)


def download_to(url: str, dest: Path, label: str) -> None:
    part = dest.with_name(dest.name + ".part")
    headers = {"User-Agent": REQUEST_HEADERS["User-Agent"]}
    last_error = None
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response, open(part, "wb") as out:
                total = int(response.headers.get("Content-Length") or 0)
                downloaded = 0
                state = {"start": time.time(), "last_print": 0.0}
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    now = time.time()
                    if now - state["last_print"] >= 0.15:
                        state["last_print"] = now
                        print_progress(state, label, downloaded, total)
                print_progress(state, label, downloaded, total)
            os.replace(part, dest)
            print("\r" + " " * 96 + "\r", end="")
            return
        except Exception as exc:
            last_error = exc
            print("\r" + " " * 96 + "\r", end="")
            if part.exists():
                part.unlink()
            if attempt < 3:
                print(f"  retrying ({attempt}/3) after: {exc}")
                time.sleep(1)
        except KeyboardInterrupt:
            if part.exists():
                part.unlink()
            raise
    raise XError(f"download failed: {last_error}")


def convert_to_mp3(src: Path, mp3_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise XError("ffmpeg not found in PATH (needed only for --audio-only)")
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(mp3_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise XError(f"ffmpeg failed: {result.stderr.strip()[:200]}")


def list_formats(urls: list[str]) -> int:
    client = XClient()
    rc = 0
    for url in urls:
        print(f"\n{url}")
        try:
            tweet = parse_tweet_payload(
                client.fetch_tweet(extract_tweet_id(url)), extract_tweet_id(url)
            )
        except XError as exc:
            print(f"  failed: {exc}")
            rc = 1
            continue
        for video in tweet["videos"]:
            print(f"  video: {tweet['title'][:100] or video['id']}")
            print(f"    {'id':<14}{'ext':<6}{'res':<12}{'bitrate':<12}note")
            for f in video["formats"]:
                res = f"{f['width']}x{f['height']}" if f["width"] else "-"
                bitrate = f"{f['bitrate'] // 1000} kbps" if f["bitrate"] else "-"
                print(f"    {f['id']:<14}{'mp4':<6}{res:<12}{bitrate:<12}")
    return rc


def run_batch(urls: list[str], args) -> int:
    outdir = args.output.expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    client = XClient()

    downloaded = 0
    failed = []
    for i, url in enumerate(urls, 1):
        print(f"[{i}/{len(urls)}] {url}")
        try:
            tweet_id = extract_tweet_id(url)
            tweet = parse_tweet_payload(client.fetch_tweet(tweet_id), tweet_id)
            for video in tweet["videos"]:
                best = pick_format(video["formats"], args.quality)
                base = f"{tweet['screen_name']} - {video['id']}"
                if tweet["title"]:
                    base += f" [{tweet['title']}]"
                if args.audio_only:
                    with tempfile.TemporaryDirectory(dir=outdir) as tmpdir:
                        tmp = Path(tmpdir) / "video.mp4"
                        download_to(best["url"], tmp, base)
                        mp3_path = outdir / (base + ".mp3")
                        convert_to_mp3(tmp, mp3_path)
                        print(f"  saved: {mp3_path}")
                else:
                    dest = outdir / (base + ".mp4")
                    download_to(best["url"], dest, base)
                    print(f"  saved: {dest}")
        except XError as exc:
            print(f"  failed: {exc}")
            failed.append(url)
            continue
        downloaded += 1

    print()
    print(f"Done: {downloaded} downloaded, {len(failed)} failed.")
    if failed:
        print("Failed URLs:")
        for url in failed:
            print(f"  {url}")
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Download videos from X/Twitter post URLs.",
    )
    parser.add_argument(
        "urls",
        nargs="*",
        help="X/Twitter URLs (or text containing them); reads stdin if omitted",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTDIR,
        help="output directory (default: downloads/ next to the script)",
    )
    parser.add_argument(
        "--audio-only",
        action="store_true",
        help="extract audio as mp3 only",
    )
    parser.add_argument(
        "--quality",
        metavar="HEIGHT",
        type=parse_quality,
        help="max video height, e.g. 720 or 1080p (default: best available)",
    )
    parser.add_argument(
        "--list-formats",
        action="store_true",
        help="list available formats for each URL and exit",
    )
    args = parser.parse_args(argv)

    if not args.urls and not args.list_formats and sys.stdin.isatty():
        return interactive_loop(args)

    urls = collect_urls(args.urls)
    if not urls:
        print(
            "No X/Twitter URLs found. Pass URLs as arguments or pipe them on stdin.",
            file=sys.stderr,
        )
        return 2

    if args.list_formats:
        return list_formats(urls)

    return run_batch(urls, args)


def interactive_loop(args) -> int:
    print_banner()
    while True:
        print(paint(51, "  [1]") + "  Download a single URL")
        print(paint(51, "  [2]") + "  Download multiple links")
        print(paint(51, "  [3]") + "  Quit")
        print()
        try:
            choice = input(paint(213, "  xtractor > ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if choice == "3":
            print(paint(245, "  Extractor offline."))
            return 0
        if choice == "1":
            try:
                text = input(paint(213, "  Paste URL: "))
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            urls = collect_urls([text])
        elif choice == "2":
            print(paint(245, "  Paste links (one per line, blank line to start):"))
            lines = []
            try:
                while True:
                    line = input()
                    if not line.strip():
                        break
                    lines.append(line)
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            urls = collect_urls(lines)
        else:
            print(paint(244, "  Invalid choice — press 1, 2 or 3."))
            continue

        if not urls:
            print(paint(244, "  No X/Twitter URLs found in that input."))
            continue

        print()
        try:
            run_batch(urls, args)
        except KeyboardInterrupt:
            print("\n" + paint(244, "  Download interrupted."))
        print()


if __name__ == "__main__":
    sys.exit(main())
