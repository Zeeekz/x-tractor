#!/usr/bin/env python3
"""Download videos and images from X/Twitter posts."""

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
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

__version__ = "1.1.0"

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
DEFAULT_TEMPLATE = "{username} - {id} [{title}]"
TEMPLATE_FIELDS = ("username", "id", "title", "date")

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
    print(paint(245, "  X / Twitter media downloader"))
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


def format_wait(seconds: int) -> str:
    seconds = max(int(seconds), 0)
    if seconds >= 3600:
        hours, rem = divmod(seconds, 3600)
        minutes = rem // 60
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    if seconds >= 60:
        minutes, secs = divmod(seconds, 60)
        return f"{minutes}m {secs}s"
    return f"{seconds}s"


def rate_limit_message(headers, now=None) -> str:
    message = "rate limited by X — wait a bit and try again"
    reset = headers.get("x-rate-limit-reset") if headers else None
    if reset:
        try:
            wait = int(float(reset)) - int(now if now is not None else time.time())
        except (TypeError, ValueError):
            return message
        if wait > 0:
            return f"rate limited by X — try again in {format_wait(wait)}"
    return message


class XClient:
    def __init__(self, proxy=None, cookie=None):
        self.cookies = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.cookies)]
        if proxy:
            handlers.append(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
        self.opener = urllib.request.build_opener(*handlers)
        self._guest_token = None
        self.cookie = cookie.strip() if cookie else None
        self.csrf_token = None
        if self.cookie:
            match = re.search(r"(?:^|;\s*)ct0=([^;]+)", self.cookie)
            if match:
                self.csrf_token = match.group(1).strip()
        self.authenticated = bool(self.cookie)

    def _open(self, url, data=None, headers=None):
        merged = dict(REQUEST_HEADERS)
        if self.authenticated:
            merged["Cookie"] = self.cookie
            merged["X-Twitter-Auth-Type"] = "OAuth2Session"
            merged["X-Twitter-Active-User"] = "yes"
            if self.csrf_token:
                merged["X-CSRF-Token"] = self.csrf_token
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
                message = rate_limit_message(exc.headers)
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
            headers = {} if self.authenticated else {"X-Guest-Token": self.guest_token()}
            try:
                response = self._open(url, headers=headers)
                return self._read_json(response)
            except XError as exc:
                if (
                    attempt == 0
                    and not self.authenticated
                    and exc.status in (401, 403)
                ):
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


def tweet_date(legacy: dict) -> str:
    raw = legacy.get("created_at")
    if not raw:
        return ""
    try:
        return datetime.strptime(raw, "%a %b %d %H:%M:%S %z %Y").strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _unwrap_result(result: dict) -> dict:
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
        return result


def _extract_media(result: dict, default_id: str):
    legacy = result.get("legacy") or {}
    if not legacy:
        raise XError("tweet not found (deleted or removed)")
    user = (
        (((result.get("core") or {}).get("user_results") or {}).get("result") or {}).get(
            "legacy"
        )
        or {}
    )
    author = user.get("screen_name") or default_id
    name = user.get("name") or ""
    title = clean_title(legacy.get("full_text") or legacy.get("text") or "")
    date = tweet_date(legacy)

    entities = legacy.get("extended_entities") or legacy.get("entities") or {}
    videos = []
    images = []
    for media in entities.get("media") or []:
        media_type = media.get("type")
        if media_type in ("video", "animated_gif"):
            formats = video_formats((media.get("video_info") or {}).get("variants") or [])
            if not formats:
                continue
            videos.append(
                {
                    "id": media.get("id_str") or default_id,
                    "type": media_type,
                    "formats": formats,
                    "author": author,
                    "title": title,
                    "date": date,
                }
            )
        elif media_type == "photo":
            url = media.get("media_url_https") or media.get("media_url")
            if not url:
                continue
            best = (0, 0)
            best_area = -1
            for size in (media.get("sizes") or {}).values():
                width = int(size.get("w") or 0)
                height = int(size.get("h") or 0)
                if width * height > best_area:
                    best_area = width * height
                    best = (width, height)
            ext = Path(urllib.parse.urlparse(url).path).suffix.lstrip(".").lower()
            images.append(
                {
                    "id": media.get("id_str") or default_id,
                    "url": url,
                    "width": best[0],
                    "height": best[1],
                    "ext": ext or "jpg",
                    "author": author,
                    "title": title,
                    "date": date,
                }
            )
    return author, name, title, date, videos, images


def parse_tweet_payload(payload: dict, tweet_id: str) -> dict:
    result = ((payload.get("data") or {}).get("tweetResult") or {}).get("result")
    if not result:
        errors = payload.get("errors") or []
        if errors:
            detail = ", ".join(str(e.get("message", "")) for e in errors)
            raise XError(f"X API error: {detail}")
        raise XError("tweet not found (deleted or removed)")

    result = _unwrap_result(result)
    author, name, title, date, videos, images = _extract_media(result, tweet_id)

    legacy = result.get("legacy") or {}
    quoted = result.get("quoted_status_result") or legacy.get("quoted_status_result")
    quoted_result = (quoted or {}).get("result") if isinstance(quoted, dict) else None
    if quoted_result:
        try:
            _, _, _, _, quoted_videos, quoted_images = _extract_media(
                _unwrap_result(quoted_result), tweet_id
            )
        except XError:
            quoted_videos, quoted_images = [], []
        videos.extend(quoted_videos)
        images.extend(quoted_images)

    if not videos and not images:
        raise XError("no video or image could be found in this tweet")

    return {
        "id": tweet_id,
        "screen_name": author,
        "name": name,
        "title": title,
        "date": date,
        "videos": videos,
        "images": images,
    }


def parse_jobs(value: str) -> int:
    try:
        jobs = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("jobs must be a positive integer")
    if jobs < 1:
        raise argparse.ArgumentTypeError("jobs must be at least 1")
    return jobs


def validate_template(template: str) -> str:
    try:
        template.format_map({field: "x" for field in TEMPLATE_FIELDS})
    except (KeyError, ValueError, IndexError):
        allowed = ", ".join("{" + field + "}" for field in TEMPLATE_FIELDS)
        raise argparse.ArgumentTypeError(
            f"invalid template — allowed placeholders: {allowed}"
        ) from None
    return template


def render_template(template: str, username: str, media_id: str, title: str, date: str) -> Path:
    values = {
        "username": username or "",
        "id": str(media_id),
        "title": title or "",
        "date": date or "",
    }
    try:
        rendered = template.format_map(values)
    except (KeyError, ValueError, IndexError):
        rendered = DEFAULT_TEMPLATE.format_map(values)
    rendered = re.sub(r"\[\s*\]", "", rendered)
    rendered = re.sub(r"\s+", " ", rendered).strip()
    parts = []
    for part in re.split(r"[\\/]+", rendered):
        part = re.sub(r'[<>:"|?*\x00-\x1f]', " ", part)
        part = re.sub(r"\s+", " ", part).strip(" .")
        if part:
            parts.append(part)
    if not parts:
        fallback = f"{values['username']} - {values['id']}".strip(" -")
        parts = [re.sub(r'[<>:"|?*\x00-\x1f]', " ", fallback or values["id"])]
    return Path(*parts)


def tweet_formats_summary(tweet: dict) -> dict:
    return {
        "videos": [
            {
                "id": video["id"],
                "type": video["type"],
                "author": video.get("author") or tweet.get("screen_name", ""),
                "title": video.get("title") if "title" in video else tweet.get("title", ""),
                "formats": [
                    {
                        "id": fmt["id"],
                        "ext": "mp4",
                        "width": fmt["width"],
                        "height": fmt["height"],
                        "bitrate": fmt["bitrate"],
                    }
                    for fmt in video["formats"]
                ],
            }
            for video in tweet.get("videos", [])
        ],
        "images": [
            {
                "id": image["id"],
                "ext": image["ext"],
                "width": image["width"],
                "height": image["height"],
                "url": image["url"],
                "author": image.get("author") or tweet.get("screen_name", ""),
                "title": image.get("title") if "title" in image else tweet.get("title", ""),
            }
            for image in tweet.get("images", [])
        ],
    }


def build_client(args) -> XClient:
    return XClient(
        proxy=getattr(args, "proxy", None), cookie=getattr(args, "cookie", None)
    )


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


def download_to(
    url: str,
    dest: Path,
    label: str,
    proxy=None,
    show_progress: bool = True,
    quiet: bool = False,
) -> None:
    part = dest.with_name(dest.name + ".part")
    headers = {"User-Agent": REQUEST_HEADERS["User-Agent"]}
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    else:
        opener = urllib.request.build_opener()
    last_error = None
    for attempt in range(1, 4):
        try:
            request = urllib.request.Request(url, headers=headers)
            with opener.open(request, timeout=30) as response, open(part, "wb") as out:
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
                    if show_progress and now - state["last_print"] >= 0.15:
                        state["last_print"] = now
                        print_progress(state, label, downloaded, total)
                if show_progress:
                    print_progress(state, label, downloaded, total)
            os.replace(part, dest)
            if show_progress:
                print("\r" + " " * 96 + "\r", end="")
            return
        except Exception as exc:
            last_error = exc
            if show_progress:
                print("\r" + " " * 96 + "\r", end="")
            if part.exists():
                part.unlink()
            if attempt < 3:
                if not quiet:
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


def list_formats(urls: list[str], args=None) -> int:
    client = build_client(args) if args is not None else XClient()
    json_mode = bool(getattr(args, "json", False)) if args is not None else False
    results = []
    rc = 0
    for url in urls:
        entry = {"url": url, "ok": False, "videos": [], "images": [], "error": None}
        if not json_mode:
            print(f"\n{url}")
        try:
            tweet_id = extract_tweet_id(url)
            tweet = parse_tweet_payload(client.fetch_tweet(tweet_id), tweet_id)
        except XError as exc:
            rc = 1
            entry["error"] = str(exc)
            results.append(entry)
            if not json_mode:
                print(f"  failed: {exc}")
            continue
        entry.update(ok=True, **tweet_formats_summary(tweet))
        results.append(entry)
        if json_mode:
            continue
        for video in tweet["videos"]:
            print(f"  video: {video.get('title') or video['id']}")
            if video.get("author") and video["author"] != tweet["screen_name"]:
                print(f"    author: @{video['author']}")
            print(f"    {'id':<14}{'ext':<6}{'res':<12}{'bitrate':<12}note")
            for fmt in video["formats"]:
                res = f"{fmt['width']}x{fmt['height']}" if fmt["width"] else "-"
                bitrate = f"{fmt['bitrate'] // 1000} kbps" if fmt["bitrate"] else "-"
                print(f"    {fmt['id']:<14}{'mp4':<6}{res:<12}{bitrate:<12}")
        for image in tweet["images"]:
            print(f"  image: {image.get('title') or image['id']}")
            if image.get("author") and image["author"] != tweet["screen_name"]:
                print(f"    author: @{image['author']}")
            res = f"{image['width']}x{image['height']}" if image["width"] else "-"
            print(f"    {'id':<20}{'ext':<6}{'res':<12}")
            print(f"    {image['id']:<20}{image['ext']:<6}{res:<12}")
    if json_mode:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    return rc


def run_batch(urls: list[str], args) -> int:
    outdir = args.output.expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    client = build_client(args)
    json_mode = bool(getattr(args, "json", False))
    skip_existing = bool(getattr(args, "skip_existing", False))
    proxy = getattr(args, "proxy", None)
    quality = getattr(args, "quality", None)
    audio_only = bool(getattr(args, "audio_only", False))
    template = getattr(args, "template", DEFAULT_TEMPLATE)
    jobs = getattr(args, "jobs", 1)

    downloaded_files = []
    skipped_files = []
    failed_urls = []
    errors = []
    tasks = []

    def fail(url, message):
        if url not in failed_urls:
            failed_urls.append(url)
        errors.append({"url": url, "error": message})
        if not json_mode:
            print(f"  failed: {message}")

    for i, url in enumerate(urls, 1):
        if not json_mode:
            print(f"[{i}/{len(urls)}] {url}")
        try:
            tweet_id = extract_tweet_id(url)
            tweet = parse_tweet_payload(client.fetch_tweet(tweet_id), tweet_id)
        except XError as exc:
            fail(url, str(exc))
            continue
        media_items = [("video", video) for video in tweet["videos"]]
        if not audio_only:
            media_items += [("image", image) for image in tweet["images"]]
        if not media_items:
            fail(url, "no video could be found in this tweet (--audio-only skips images)")
            continue
        for kind, media in media_items:
            username = media.get("author") or tweet["screen_name"]
            title = media.get("title") if "title" in media else tweet.get("title", "")
            date = media.get("date") or tweet.get("date", "")
            base = render_template(template, username, media["id"], title, date)
            if kind == "video":
                ext = "mp3" if audio_only else "mp4"
            else:
                ext = media["ext"]
            dest = outdir / base.parent / f"{base.name}.{ext}"
            tasks.append(
                {
                    "url": url,
                    "kind": kind,
                    "media": media,
                    "dest": dest,
                    "label": base.name,
                }
            )

    parallel = jobs > 1 and len(tasks) > 1
    show_progress = not json_mode and not parallel

    def process(task):
        dest = task["dest"]
        if skip_existing and dest.exists() and dest.stat().st_size > 0:
            return "skipped"
        dest.parent.mkdir(parents=True, exist_ok=True)
        media = task["media"]
        if task["kind"] == "video":
            best = pick_format(media["formats"], quality)
            if audio_only:
                with tempfile.TemporaryDirectory(dir=outdir) as tmpdir:
                    tmp = Path(tmpdir) / "video.mp4"
                    download_to(
                        best["url"],
                        tmp,
                        task["label"],
                        proxy=proxy,
                        show_progress=show_progress,
                        quiet=json_mode,
                    )
                    convert_to_mp3(tmp, dest)
            else:
                download_to(
                    best["url"],
                    dest,
                    task["label"],
                    proxy=proxy,
                    show_progress=show_progress,
                    quiet=json_mode,
                )
        else:
            download_to(
                media["url"],
                dest,
                task["label"],
                proxy=proxy,
                show_progress=show_progress,
                quiet=json_mode,
            )
        return "downloaded"

    def record(task, status):
        dest = task["dest"]
        if status == "downloaded":
            downloaded_files.append(str(dest))
            if not json_mode:
                print(f"  saved: {dest}")
        elif status == "skipped":
            skipped_files.append(str(dest))
            if not json_mode:
                print(f"  skipped (exists): {dest}")

    def handle_failure(task, exc):
        fail(task["url"], f"{task['label']}: {exc}")

    if parallel:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(process, task): task for task in tasks}
            for future in as_completed(futures):
                task = futures[future]
                try:
                    status = future.result()
                except Exception as exc:
                    handle_failure(task, exc)
                else:
                    record(task, status)
    else:
        for task in tasks:
            try:
                status = process(task)
            except Exception as exc:
                handle_failure(task, exc)
            else:
                record(task, status)

    if json_mode:
        summary = {
            "downloaded": len(downloaded_files),
            "skipped": len(skipped_files),
            "failed": len(failed_urls),
            "files": downloaded_files,
            "skipped_files": skipped_files,
            "failed_urls": failed_urls,
            "errors": errors,
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print()
        parts = [f"{len(downloaded_files)} downloaded"]
        if skipped_files:
            parts.append(f"{len(skipped_files)} skipped")
        parts.append(f"{len(failed_urls)} failed")
        print(f"Done: {', '.join(parts)}.")
        if failed_urls:
            print("Failed URLs:")
            for url in failed_urls:
                print(f"  {url}")
    return 1 if failed_urls else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Download videos and images from X/Twitter post URLs.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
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
        help="extract audio as mp3 only (requires ffmpeg in PATH)",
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
    parser.add_argument(
        "-j",
        "--jobs",
        type=parse_jobs,
        default=4,
        metavar="N",
        help="number of parallel downloads (default: 4)",
    )
    parser.add_argument(
        "--template",
        type=validate_template,
        default=DEFAULT_TEMPLATE,
        metavar="TEMPLATE",
        help=(
            "filename template (default: %(default)s); "
            "placeholders: {username}, {id}, {title}, {date}"
        ),
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="skip files that already exist instead of overwriting them",
    )
    parser.add_argument(
        "--proxy",
        metavar="URL",
        help="HTTP(S) proxy URL, e.g. http://127.0.0.1:8080",
    )
    parser.add_argument(
        "--cookie",
        metavar="STRING",
        help="X cookies for login-gated posts, e.g. 'auth_token=...; ct0=...'",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="machine-readable JSON output (with --list-formats or downloads)",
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
        return list_formats(urls, args)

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
