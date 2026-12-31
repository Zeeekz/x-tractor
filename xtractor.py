#!/usr/bin/env python3
"""Download videos and images from X/Twitter posts."""

import argparse
import gzip
import hashlib
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import string
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

__version__ = "2.0.0"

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
TEMPLATE_FIELDS = (
    "username",
    "id",
    "title",
    "date",
    "width",
    "height",
    "ext",
    "type",
)
VIDEO_FORMATS = ("mp4", "mkv", "webm", "mov", "avi")
IMAGE_FORMATS = ("jpg", "png", "webp")
ALL_FORMATS = VIDEO_FORMATS + IMAGE_FORMATS + ("mp3",)
IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "webp", "gif")
X_ALLOWED_DOMAINS = ("x.com", "twitter.com")
MEDIA_ALLOWED_DOMAINS = ("x.com", "twitter.com", "twimg.com")
VIDEO_CODEC_ARGS = {
    "mp4": ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-c:a", "aac", "-b:a", "128k"],
    "mkv": ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-c:a", "aac", "-b:a", "128k"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0", "-c:a", "libopus"],
    "mov": ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-c:a", "aac", "-b:a", "128k"],
    "avi": ["-c:v", "mpeg4", "-q:v", "3", "-c:a", "mp3"],
}
MAX_RATE_LIMIT_WAIT = 120
SETTING_DEFAULTS = {
    "output": DEFAULT_OUTDIR,
    "quality": None,
    "format": None,
    "audio_only": False,
    "videos_only": False,
    "images_only": False,
    "min_size": None,
    "template": DEFAULT_TEMPLATE,
    "skip_existing": False,
    "dry_run": False,
    "jobs": 4,
    "proxy": None,
    "cookie": None,
    "cookie_file": None,
    "cookies_from_browser": None,
    "manifest": None,
    "json": False,
    "retries": 3,
    "limit": 20,
}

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
TWEET_DETAIL_URL = "https://x.com/i/api/graphql/4JZY_uKkLE8UD637ceBc-A/TweetDetail"
USER_TWEETS_URL = "https://x.com/i/api/graphql/WzA5qRx3GmOf6-fkgy4Hxw/UserTweets"
RELAY_PROVIDED_VARS = (
    "__relay_internal__pv__xclientsfeaturesappviewerisloggedinrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentssupplementaryframeenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestranslationgroktranslatedpostenabledrelayprovider",
    "__relay_internal__pv__replydownvoteenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentspostctapostctafetchenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentsgrokanalyzepostrelayprovider",
    "__relay_internal__pv__xclientsfeaturestranslationnoteautotranslationenabledrelayprovider",
    "__relay_internal__pv__brandpartnerlabelenabledrelayprovider",
    "__relay_internal__pv__brandpartnerreviewenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetcomponentsmediavideochaptersfetchenabledrelayprovider",
    "__relay_internal__pv__brandpartnertaggingenabledrelayprovider",
    "__relay_internal__pv__composerv2enabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetliveeventpostcontextliveeventpostcontextenabledrelayprovider",
    "__relay_internal__pv__xclientsfeaturestweetsportspostcontextenabledrelayprovider",
    "__relay_internal__pv__timelineuserbioautotranslationrelayprovider",
)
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


def _is_allowed_host(host, domains) -> bool:
    if not isinstance(host, str) or not host:
        return False
    host = host.lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _is_allowed_media_url(url) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        hostname = parts.hostname
        username = parts.username
        password = parts.password
    except ValueError:
        return False
    if parts.scheme.lower() != "https" or username is not None or password is not None:
        return False
    return _is_allowed_host(hostname, MEDIA_ALLOWED_DOMAINS)


def _require_media_url(url) -> str:
    if not _is_allowed_media_url(url):
        raise XError("refusing media URL outside X/Twitter hosts or without HTTPS")
    return url


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _dig_dict(value, *keys):
    current = value
    for key in keys:
        current = _as_dict(current).get(key)
    return _as_dict(current)


class _RedirectGuard(urllib.request.HTTPRedirectHandler):
    def __init__(self, domains, strip_sensitive: bool = False):
        super().__init__()
        self.domains = domains
        self.strip_sensitive = strip_sensitive

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            parts = urllib.parse.urlsplit(newurl)
            hostname = parts.hostname
        except ValueError:
            raise urllib.error.URLError("refusing malformed redirect") from None
        if parts.scheme.lower() != "https" or not _is_allowed_host(
            hostname, self.domains
        ):
            raise urllib.error.URLError("refusing redirect outside allowed hosts")
        new_request = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_request is not None and self.strip_sensitive:
            old_host = urllib.parse.urlsplit(req.full_url).hostname or ""
            if old_host.lower() != (hostname or "").lower():
                for name in list(new_request.headers):
                    if name.lower() in (
                        "cookie",
                        "x-csrf-token",
                        "x-twitter-auth-type",
                        "x-twitter-active-user",
                    ):
                        del new_request.headers[name]
        return new_request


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


def reset_wait_seconds(headers, now=None) -> int:
    reset = headers.get("x-rate-limit-reset") if headers else None
    if not reset:
        return 0
    try:
        wait = int(float(reset)) - int(now if now is not None else time.time())
    except (TypeError, ValueError, OverflowError):
        return 0
    return wait if wait > 0 else 0


def rate_limit_message(headers, now=None) -> str:
    wait = reset_wait_seconds(headers, now)
    if wait > 0:
        return f"rate limited by X — try again in {format_wait(wait)}"
    return "rate limited by X — wait a bit and try again"


def rate_limit_delay(headers, attempt=0, now=None) -> int:
    wait = reset_wait_seconds(headers, now)
    if wait > 0:
        return wait
    return min(2 ** min(attempt, 5), 30)


def load_cookie_file(path) -> str:
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise XError(f"could not read cookie file: {exc}") from None
    cookies = {}
    now = time.time()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, _path, _secure, expiry, name, value = parts[:7]
        if len(parts) > 7:
            value = "\t".join(parts[6:])
        host = domain.lstrip(".").lower()
        if not (
            host == "x.com"
            or host.endswith(".x.com")
            or host == "twitter.com"
            or host.endswith(".twitter.com")
        ):
            continue
        try:
            expires = float(expiry or 0)
        except ValueError:
            expires = 0
        if expires and expires < now:
            continue
        if name:
            cookies[name] = value
    if not cookies:
        raise XError("no X/Twitter cookies found in cookie file")
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _browser_db_paths(browser: str) -> list[Path]:
    home = Path.home()
    if browser == "firefox":
        if sys.platform == "darwin":
            roots = [home / "Library/Application Support/Firefox/Profiles"]
        elif sys.platform.startswith("win"):
            appdata = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
            roots = [appdata / "Mozilla/Firefox/Profiles"]
        else:
            roots = [
                home / ".mozilla/firefox",
                home / "snap/firefox/common/.mozilla/firefox",
            ]
        paths = []
        for root in roots:
            if root.exists():
                paths.extend(root.glob("*/cookies.sqlite"))
    else:
        names = {
            "chrome": {
                "darwin": ["Google/Chrome"],
                "win": ["Google/Chrome/User Data"],
                "linux": ["google-chrome"],
            },
            "chromium": {
                "darwin": ["Chromium"],
                "win": ["Chromium/User Data"],
                "linux": ["chromium"],
            },
            "brave": {
                "darwin": ["BraveSoftware/Brave-Browser"],
                "win": ["BraveSoftware/Brave-Browser/User Data"],
                "linux": ["BraveSoftware/Brave-Browser"],
            },
            "edge": {
                "darwin": ["Microsoft Edge"],
                "win": ["Microsoft/Edge/User Data"],
                "linux": ["microsoft-edge"],
            },
        }
        if sys.platform == "darwin":
            bases = [
                home / "Library/Application Support" / name
                for name in names[browser]["darwin"]
            ]
        elif sys.platform.startswith("win"):
            local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
            bases = [local / name for name in names[browser]["win"]]
        else:
            bases = [home / ".config" / name for name in names[browser]["linux"]]
        paths = []
        for base in bases:
            if not base.exists():
                continue
            paths.extend(p for p in base.glob("*/Network/Cookies") if p.is_file())
            paths.extend(p for p in base.glob("*/Cookies") if p.is_file())
            direct = base / "Cookies"
            if direct.is_file():
                paths.append(direct)
    unique = {}
    for path in paths:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        unique[str(path)] = (mtime, path)
    return [path for _, path in sorted(unique.values(), key=lambda item: item[0], reverse=True)]


def _read_sqlite_rows(db_path: Path, query: str):
    with tempfile.TemporaryDirectory() as tmpdir:
        copy = Path(tmpdir) / db_path.name
        try:
            shutil.copy2(db_path, copy)
            for suffix in ("-wal", "-shm"):
                side = Path(str(db_path) + suffix)
                if side.exists():
                    shutil.copy2(side, Path(str(copy) + suffix))
        except OSError as exc:
            raise XError(f"could not read browser cookies: {exc}") from None
        try:
            conn = sqlite3.connect(str(copy))
            try:
                return conn.execute(query).fetchall()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise XError(f"could not read browser cookies: {exc}") from None


def _chromium_cookie_key(browser: str):
    if sys.platform == "darwin":
        services = {
            "chrome": "Chrome Safe Storage",
            "chromium": "Chromium Safe Storage",
            "brave": "Brave Safe Storage",
            "edge": "Microsoft Edge Safe Storage",
        }
        try:
            result = subprocess.run(
                ["security", "find-generic-password", "-w", "-s", services[browser]],
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise XError(f"could not access keychain: {exc}") from None
        if result.returncode != 0 or not result.stdout.strip():
            raise XError("could not read browser cookie key; use --cookie-file")
        return result.stdout.strip().encode(), 1003
    if sys.platform.startswith("linux"):
        app = {
            "chrome": "chrome",
            "chromium": "chromium",
            "brave": "brave",
            "edge": "microsoft-edge",
        }.get(browser)
        if app and shutil.which("secret-tool"):
            try:
                result = subprocess.run(
                    ["secret-tool", "lookup", "application", app],
                    capture_output=True,
                    text=True,
                )
            except OSError:
                result = None
            if result is not None and result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip().encode(), 1
        return b"peanuts", 1
    raise XError("could not decrypt browser cookies on this platform; use --cookie-file")


def _decrypt_chromium_cookie(data: bytes, host: str, browser: str) -> str:
    if not data:
        return ""
    if not data.startswith((b"v10", b"v11")):
        raise XError("unsupported encrypted browser cookie format; use --cookie-file")
    password, iterations = _chromium_cookie_key(browser)
    key = hashlib.pbkdf2_hmac("sha1", password, b"saltysalt", iterations, 16)
    try:
        result = subprocess.run(
            [
                "openssl",
                "enc",
                "-d",
                "-aes-128-cbc",
                "-K",
                key.hex(),
                "-iv",
                (b" " * 16).hex(),
                "-nosalt",
            ],
            input=data[3:],
            capture_output=True,
        )
    except OSError as exc:
        raise XError(f"openssl is required to decrypt browser cookies: {exc}") from None
    if result.returncode != 0:
        raise XError("could not decrypt browser cookies; use --cookie-file")
    plain = result.stdout
    host_hash = hashlib.sha256(host.encode("utf-8")).digest()
    if len(plain) > 32 and plain[:32] == host_hash:
        plain = plain[32:]
    return plain.decode("utf-8", "replace")


def cookies_from_browser(browser: str) -> str:
    browser = browser.strip().lower()
    if browser not in ("firefox", "chrome", "chromium", "brave", "edge"):
        raise XError(f"unsupported browser: {browser}")
    paths = _browser_db_paths(browser)
    if not paths:
        raise XError(f"could not find {browser} cookie database")
    now = time.time()
    cookies = {}
    if browser == "firefox":
        rows = _read_sqlite_rows(
            paths[0],
            "SELECT host, name, value, expiry FROM moz_cookies "
            "WHERE host LIKE '%x.com%' OR host LIKE '%twitter.com%'",
        )
        for host, name, value, expiry in rows:
            if not name or value in (None, ""):
                continue
            if not _is_allowed_host(str(host or "").lstrip("."), X_ALLOWED_DOMAINS):
                continue
            try:
                if expiry and float(expiry) < now:
                    continue
            except (TypeError, ValueError, OverflowError):
                pass
            cookies[str(name)] = str(value)
    else:
        rows = _read_sqlite_rows(
            paths[0],
            "SELECT host_key, name, value, encrypted_value, expires_utc FROM cookies "
            "WHERE host_key LIKE '%x.com%' OR host_key LIKE '%twitter.com%'",
        )
        for host, name, value, encrypted, expires in rows:
            if not name:
                continue
            if not _is_allowed_host(str(host or "").lstrip("."), X_ALLOWED_DOMAINS):
                continue
            try:
                if expires and float(expires) / 1_000_000 - 11644473600 < now:
                    continue
            except (TypeError, ValueError, OverflowError):
                pass
            if value:
                cookies[str(name)] = str(value)
            elif encrypted:
                if isinstance(encrypted, str):
                    encrypted = encrypted.encode()
                try:
                    cookies[str(name)] = _decrypt_chromium_cookie(
                        bytes(encrypted), str(host), browser
                    )
                except XError:
                    continue
    if not cookies:
        raise XError(f"no X/Twitter cookies found in {browser}")
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


class XClient:
    def __init__(self, proxy=None, cookie=None, max_retries=3):
        self.cookies = http.cookiejar.CookieJar()
        handlers = [
            urllib.request.HTTPCookieProcessor(self.cookies),
            _RedirectGuard(X_ALLOWED_DOMAINS, strip_sensitive=True),
        ]
        if proxy:
            handlers.append(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
        self.opener = urllib.request.build_opener(*handlers)
        self._guest_token = None
        self.cookie = cookie.strip() if cookie else None
        if self.cookie and re.search(r"[\x00-\x1f\x7f]", self.cookie):
            raise XError("cookie contains invalid control characters")
        self.csrf_token = None
        if self.cookie:
            match = re.search(r"(?:^|;\s*)ct0=([^;]+)", self.cookie)
            if match:
                self.csrf_token = match.group(1).strip()
        self.authenticated = bool(self.cookie)
        self.max_retries = max(int(max_retries), 0)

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
        for attempt in range(self.max_retries + 1):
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
                    except (OSError, EOFError, zlib.error):
                        pass
                if exc.code == 429 and attempt < self.max_retries:
                    delay = rate_limit_delay(exc.headers, attempt)
                    if delay <= MAX_RATE_LIMIT_WAIT:
                        time.sleep(delay)
                        continue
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
        raise XError("X refused the request (auth or rate limit)")

    def _read_json(self, response):
        raw = response.read()
        try:
            if response.headers.get("Content-Encoding", "").lower() == "gzip":
                raw = gzip.decompress(raw)
            payload = json.loads(raw.decode("utf-8"))
        except (OSError, EOFError, zlib.error, ValueError, RecursionError):
            raise XError("invalid response from X") from None
        if not isinstance(payload, dict):
            raise XError("unexpected response from X")
        return payload

    def guest_token(self) -> str:
        if not self._guest_token:
            response = self._open(
                GUEST_ACTIVATE_URL,
                data=b"",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            token = self._read_json(response).get("guest_token")
            if not isinstance(token, str) or not token.strip():
                raise XError("could not retrieve a guest token from X")
            self._guest_token = token.strip()
        return self._guest_token

    def _graphql_get(self, base_url: str, variables: dict, field_toggles=None) -> dict:
        query = urllib.parse.urlencode(
            {
                "variables": json.dumps(variables, separators=(",", ":")),
                "features": json.dumps(GRAPHQL_FEATURES, separators=(",", ":")),
                "fieldToggles": json.dumps(
                    field_toggles or {"withArticleRichContentState": False},
                    separators=(",", ":"),
                ),
            }
        )
        url = f"{base_url}?{query}"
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

    def fetch_tweet(self, tweet_id: str) -> dict:
        variables = {
            "tweetId": tweet_id,
            "withCommunity": False,
            "includePromotedContent": False,
            "withVoice": False,
        }
        return self._graphql_get(TWEET_RESULT_URL, variables)

    def fetch_thread(self, tweet_id: str) -> list[dict]:
        variables = {
            "focalTweetId": tweet_id,
            "cursor": None,
            "rankingMode": "Relevance",
            "withFocalTweet": True,
        }
        for key in RELAY_PROVIDED_VARS:
            variables[key] = False
        payload = self._graphql_get(TWEET_DETAIL_URL, variables)
        results = extract_timeline_results(payload)
        if not results:
            raise XError("no posts could be found in this thread")
        return results

    def fetch_user_tweets(self, username: str, limit: int = 20) -> list[dict]:
        variables = {
            "screenName": username.lstrip("@"),
            "count": max(int(limit), 1),
            "cursor": None,
            "sortByMostLiked": False,
        }
        for key in RELAY_PROVIDED_VARS:
            variables[key] = False
        payload = self._graphql_get(USER_TWEETS_URL, variables)
        results = extract_timeline_results(payload)
        if not results:
            raise XError(
                f"no posts returned for @{username} (try --cookie or --cookies-from-browser)"
            )
        return results[:limit]


def clean_title(text: str) -> str:
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    text = re.sub(r"\s+https?://\S+", "", text)
    text = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", text)
    text = re.sub(r"[\\/:*?\"<>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:80]


def video_formats(variants: list) -> list[dict]:
    formats = []
    if not isinstance(variants, list):
        return formats
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        url = variant.get("url")
        if not _is_allowed_media_url(url):
            continue
        if variant.get("content_type") != "video/mp4":
            continue
        match = re.search(r"/(\d{2,4})x(\d{2,4})/", url)
        width, height = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
        bitrate = max(_as_int(variant.get("bitrate")), 0)
        formats.append(
            {
                "url": url,
                "width": width,
                "height": height,
                "bitrate": bitrate,
                "area": width * height,
                "id": f"http-{bitrate // 1000}" if bitrate else "http",
            }
        )
    formats.sort(key=lambda f: (f["area"], f["bitrate"]))
    if not formats:
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            url = variant.get("url")
            if not _is_allowed_media_url(url):
                continue
            content_type = str(variant.get("content_type") or "").lower()
            path = urllib.parse.urlparse(url).path.lower()
            if "mpegurl" in content_type or path.endswith(".m3u8"):
                formats.append(
                    {
                        "url": url,
                        "width": 0,
                        "height": 0,
                        "bitrate": 0,
                        "area": 0,
                        "id": "hls",
                        "hls": True,
                    }
                )
                break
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
    if not isinstance(raw, str) or not raw:
        return ""
    try:
        return datetime.strptime(raw, "%a %b %d %H:%M:%S %z %Y").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


def _unwrap_result(result: dict) -> dict:
    if not isinstance(result, dict):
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
            inner = result.get("tweet")
            if not isinstance(inner, dict) or not inner:
                raise XError("tweet is unavailable (deleted or protected)")
            result = inner
            continue
        legacy = _as_dict(result.get("legacy"))
        inner = _as_dict(legacy.get("retweeted_status_result")).get("result")
        if inner:
            if not isinstance(inner, dict):
                raise XError("tweet is unavailable (deleted or protected)")
            result = inner
            continue
        return result


def _extract_media(result: dict, default_id: str):
    if not isinstance(result, dict):
        raise XError("tweet not found (deleted or removed)")
    legacy = _as_dict(result.get("legacy"))
    if not legacy:
        raise XError("tweet not found (deleted or removed)")
    user = _dig_dict(result, "core", "user_results", "result", "legacy")
    raw_author = user.get("screen_name")
    if isinstance(raw_author, str) and re.fullmatch(r"[A-Za-z0-9_]+", raw_author):
        author = raw_author
    else:
        author = default_id
    raw_name = user.get("name")
    name = raw_name if isinstance(raw_name, str) else ""
    title = clean_title(legacy.get("full_text") or legacy.get("text") or "")
    date = tweet_date(legacy)

    entities = _as_dict(legacy.get("extended_entities")) or _as_dict(
        legacy.get("entities")
    )
    raw_media = entities.get("media")
    if not isinstance(raw_media, list):
        raw_media = []
    videos = []
    images = []
    for media in raw_media:
        if not isinstance(media, dict):
            continue
        media_type = media.get("type")
        media_id = media.get("id_str")
        media_id = str(media_id) if media_id not in (None, "") else default_id
        if media_type in ("video", "animated_gif"):
            variants = _as_dict(media.get("video_info")).get("variants")
            if not isinstance(variants, list):
                variants = []
            formats = video_formats(variants)
            if not formats:
                continue
            videos.append(
                {
                    "id": media_id,
                    "type": media_type,
                    "formats": formats,
                    "author": author,
                    "title": title,
                    "date": date,
                }
            )
        elif media_type == "photo":
            url = media.get("media_url_https") or media.get("media_url")
            if not _is_allowed_media_url(url):
                continue
            best = (0, 0)
            best_area = -1
            sizes = _as_dict(media.get("sizes"))
            for size in sizes.values():
                if not isinstance(size, dict):
                    continue
                width = max(_as_int(size.get("w")), 0)
                height = max(_as_int(size.get("h")), 0)
                if width * height > best_area:
                    best_area = width * height
                    best = (width, height)
            suffix = Path(urllib.parse.urlparse(url).path).suffix.lstrip(".").lower()
            ext = suffix if suffix in IMAGE_EXTENSIONS else "jpg"
            if ext == "jpeg":
                ext = "jpg"
            images.append(
                {
                    "id": media_id,
                    "url": url,
                    "width": best[0],
                    "height": best[1],
                    "ext": ext,
                    "author": author,
                    "title": title,
                    "date": date,
                }
            )
    return author, name, title, date, videos, images


def _result_key(result: dict):
    if not isinstance(result, dict):
        return None
    rest_id = result.get("rest_id")
    if rest_id:
        return str(rest_id)
    inner = result.get("tweet")
    if isinstance(inner, dict):
        key = _result_key(inner)
        if key:
            return key
    legacy = result.get("legacy") or {}
    if legacy.get("id_str"):
        return str(legacy["id_str"])
    return None


def extract_timeline_results(payload: dict) -> list[dict]:
    results = []
    seen = set()
    stack = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            tweet_results = node.get("tweet_results")
            if isinstance(tweet_results, dict) and isinstance(
                tweet_results.get("result"), dict
            ):
                result = tweet_results["result"]
                key = _result_key(result)
                if key is None or key not in seen:
                    if key is not None:
                        seen.add(key)
                    results.append(result)
                continue
            children = [
                value
                for key, value in node.items()
                if key not in ("quoted_status_result", "retweeted_status_result")
            ]
            stack.extend(reversed(children))
        elif isinstance(node, list):
            stack.extend(reversed(node))
    return results


def parse_tweet_result(result: dict, tweet_id: str) -> dict:
    result = _unwrap_result(result)
    author, name, title, date, videos, images = _extract_media(result, tweet_id)

    legacy = _as_dict(result.get("legacy"))
    quoted = result.get("quoted_status_result") or legacy.get("quoted_status_result")
    quoted_result = quoted.get("result") if isinstance(quoted, dict) else None
    if isinstance(quoted_result, dict) and quoted_result:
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


def parse_tweet_payload(payload: dict, tweet_id: str) -> dict:
    data = payload.get("data") if isinstance(payload, dict) else None
    tweet_result = data.get("tweetResult") if isinstance(data, dict) else None
    result = tweet_result.get("result") if isinstance(tweet_result, dict) else None
    if not isinstance(result, dict) or not result:
        errors = payload.get("errors") if isinstance(payload, dict) else None
        details = (
            [str(e.get("message", "")) for e in errors if isinstance(e, dict)]
            if isinstance(errors, list)
            else []
        )
        if details:
            raise XError(f"X API error: {', '.join(details)}")
        raise XError("tweet not found (deleted or removed)")
    return parse_tweet_result(result, tweet_id)


def parse_timeline_tweets(results: list[dict], default_id: str) -> list[dict]:
    tweets = []
    for result in results:
        tweet_id = _result_key(result) or default_id
        try:
            tweets.append(parse_tweet_result(result, tweet_id))
        except XError:
            continue
    return tweets


def parse_jobs(value: str) -> int:
    try:
        jobs = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("jobs must be a positive integer")
    if jobs < 1:
        raise argparse.ArgumentTypeError("jobs must be at least 1")
    return jobs


def parse_limit(value: str) -> int:
    try:
        count = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive integer")
    if count < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return count


def parse_size(value: str) -> int:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(b|kb|mb|gb)?\s*", str(value).lower())
    if not match:
        raise argparse.ArgumentTypeError("size must be like 500KB or 10MB")
    number = float(match.group(1))
    unit = match.group(2) or "b"
    multiplier = {"b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}[unit]
    try:
        return int(number * multiplier)
    except OverflowError:
        raise argparse.ArgumentTypeError("size is too large") from None


def parse_format(value: str) -> str:
    fmt = str(value).strip().lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ALL_FORMATS:
        allowed = ", ".join(ALL_FORMATS)
        raise argparse.ArgumentTypeError(f"format must be one of: {allowed}")
    return fmt


def resolve_formats(args):
    fmt = getattr(args, "format", None)
    audio_only = bool(getattr(args, "audio_only", False)) or fmt == "mp3"
    video_format = fmt if fmt in VIDEO_FORMATS else None
    image_format = fmt if fmt in IMAGE_FORMATS else None
    return audio_only, video_format, image_format


def validate_template(template: str) -> str:
    def reject():
        allowed = ", ".join("{" + field + "}" for field in TEMPLATE_FIELDS)
        raise argparse.ArgumentTypeError(
            f"invalid template — allowed placeholders: {allowed}"
        ) from None

    try:
        for _literal, field_name, format_spec, _conversion in string.Formatter().parse(
            template
        ):
            if field_name is None:
                continue
            if field_name not in TEMPLATE_FIELDS:
                reject()
            if "{" in format_spec or "}" in format_spec:
                reject()
    except (KeyError, ValueError, IndexError, AttributeError, TypeError):
        reject()
    try:
        template.format_map({field: "x" for field in TEMPLATE_FIELDS})
    except (KeyError, ValueError, IndexError, AttributeError, TypeError):
        reject()
    return template


def render_template(
    template: str,
    username: str,
    media_id: str,
    title: str,
    date: str,
    width=0,
    height=0,
    ext: str = "",
    media_type: str = "",
) -> Path:
    values = {
        "username": username or "",
        "id": str(media_id),
        "title": title or "",
        "date": date or "",
        "width": str(width) if width else "",
        "height": str(height) if height else "",
        "ext": ext or "",
        "type": media_type or "",
    }
    try:
        rendered = template.format_map(values)
    except (KeyError, ValueError, IndexError, AttributeError, TypeError):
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
    cookie = getattr(args, "cookie", None)
    if not cookie:
        cookie_file = getattr(args, "cookie_file", None)
        if cookie_file:
            cookie = load_cookie_file(cookie_file)
    if not cookie:
        browser = getattr(args, "cookies_from_browser", None)
        if browser:
            cookie = cookies_from_browser(browser)
    return XClient(
        proxy=getattr(args, "proxy", None),
        cookie=cookie,
        max_retries=getattr(args, "retries", 3),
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
    min_size=None,
):
    _require_media_url(url)
    part = dest.with_name(dest.name + ".part")
    base_headers = {"User-Agent": REQUEST_HEADERS["User-Agent"]}
    handlers = [_RedirectGuard(MEDIA_ALLOWED_DOMAINS)]
    if proxy:
        handlers.append(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    opener = urllib.request.build_opener(*handlers)
    last_error = None
    for attempt in range(1, 4):
        try:
            existing = part.stat().st_size if part.exists() else 0
            headers = dict(base_headers)
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"
            request = urllib.request.Request(url, headers=headers)
            with opener.open(request, timeout=30) as response:
                status = getattr(response, "status", None) or response.getcode()
                try:
                    content_length = max(
                        int(response.headers.get("Content-Length") or 0), 0
                    )
                except (TypeError, ValueError):
                    content_length = 0
                if existing > 0 and status == 206:
                    content_range = (
                        response.headers.get("Content-Range") or ""
                    ).strip()
                    match = re.fullmatch(
                        r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range
                    )
                    if match:
                        if int(match.group(1)) != existing:
                            part.unlink(missing_ok=True)
                            raise OSError(
                                "server resumed download at the wrong offset"
                            )
                        if match.group(3) != "*":
                            total = int(match.group(3))
                        else:
                            total = existing + content_length
                    else:
                        total = existing + content_length
                    if total and existing > total:
                        part.unlink(missing_ok=True)
                        raise OSError(
                            "resume offset is past the end of the remote file"
                        )
                    mode = "ab"
                    downloaded = existing
                else:
                    total = content_length
                    mode = "wb"
                    downloaded = 0
                if min_size is not None and total and total < min_size:
                    if part.exists():
                        part.unlink()
                    return "filtered"
                state = {"start": time.time(), "last_print": 0.0}
                with open(part, mode) as out:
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
            if total and downloaded < total:
                raise OSError(f"incomplete download ({downloaded}/{total} bytes)")
            if min_size is not None and part.stat().st_size < min_size:
                part.unlink()
                if show_progress:
                    print("\r" + " " * 96 + "\r", end="")
                return "filtered"
            os.replace(part, dest)
            if show_progress:
                print("\r" + " " * 96 + "\r", end="")
            return None
        except KeyboardInterrupt:
            if show_progress:
                print("\r" + " " * 96 + "\r", end="")
            raise
        except Exception as exc:
            last_error = exc
            if show_progress:
                print("\r" + " " * 96 + "\r", end="")
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 416 and part.exists():
                part.unlink()
            if attempt < 3:
                if not quiet:
                    print(f"  retrying ({attempt}/3) after: {exc}")
                time.sleep(1)
    raise XError(f"download failed: {last_error}")


def _ffmpeg_path() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise XError("ffmpeg not found in PATH (needed for conversion, --audio-only or HLS)")
    return ffmpeg


def _run_ffmpeg(command: list[str], env=None) -> None:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        raise XError(f"ffmpeg failed: {result.stderr.strip()[:200]}")


def convert_to_mp3(src: Path, mp3_path: Path) -> None:
    _run_ffmpeg(
        [
            _ffmpeg_path(),
            "-nostdin",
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
        ]
    )


def convert_video(src: Path, dest: Path, target: str) -> None:
    ffmpeg = _ffmpeg_path()
    base = [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(src)]
    attempts = [["-c", "copy"]]
    codec_args = VIDEO_CODEC_ARGS.get(target)
    if codec_args and codec_args != attempts[0]:
        attempts.append(codec_args)
    last_error = ""
    for codec in attempts:
        result = subprocess.run(
            base + codec + [str(dest)],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return
        last_error = result.stderr.strip()[:200]
    raise XError(f"ffmpeg conversion failed: {last_error}")


def convert_image(src: Path, dest: Path) -> None:
    command = [
        _ffmpeg_path(),
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(src),
    ]
    if dest.suffix.lower() in (".jpg", ".jpeg"):
        command += ["-q:v", "2"]
    command.append(str(dest))
    _run_ffmpeg(command)


def convert_media(src: Path, dest: Path, target: str) -> None:
    target = target.lower()
    if target == "mp3":
        convert_to_mp3(src, dest)
    elif target in VIDEO_FORMATS:
        convert_video(src, dest, target)
    else:
        convert_image(src, dest)


def download_hls(
    url: str,
    dest: Path,
    label: str,
    proxy=None,
    show_progress: bool = True,
    quiet: bool = False,
    min_size=None,
):
    _require_media_url(url)
    ffmpeg = _ffmpeg_path()
    if show_progress and not quiet:
        print(f"  {label}: downloading HLS stream...")
    env = dict(os.environ)
    if proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[key] = proxy
    tmp = dest.with_name(dest.stem + ".hls" + dest.suffix)
    if tmp.exists():
        tmp.unlink()
    try:
        _run_ffmpeg(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "http,https,tls,tcp,crypto",
                "-i",
                url,
                "-c",
                "copy",
                str(tmp),
            ],
            env=env,
        )
        if min_size is not None and tmp.exists() and tmp.stat().st_size < min_size:
            return "filtered"
        os.replace(tmp, dest)
        return None
    finally:
        if tmp.exists():
            tmp.unlink()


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


def read_input_files(paths) -> list[str]:
    chunks = []
    for path in paths:
        try:
            chunks.append(
                Path(path).expanduser().read_text(encoding="utf-8", errors="replace")
            )
        except OSError as exc:
            raise XError(f"could not read input file {path}: {exc}") from None
    return chunks


def write_manifest(path, entries) -> None:
    if not entries:
        return
    manifest_path = Path(path).expanduser()
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with open(manifest_path, "a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _safe_filename_part(value) -> str:
    text = re.sub(r'[<>:"|?*\x00-\x1f\\/]', " ", str(value))
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text


def _unique_destination(outdir, base, target_ext, media_id, claimed):
    dest = outdir / base.parent / f"{base.name}.{target_ext}"
    safe_id = _safe_filename_part(media_id) or "media"
    counter = 2
    while dest in claimed:
        suffix = f" [{safe_id}]" if counter == 2 else f" [{safe_id}-{counter}]"
        dest = outdir / base.parent / f"{base.name}{suffix}.{target_ext}"
        counter += 1
    claimed.add(dest)
    return dest


def run_batch(urls: list[str], args, users=None) -> int:
    outdir = args.output.expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    client = build_client(args)
    json_mode = bool(getattr(args, "json", False))
    skip_existing = bool(getattr(args, "skip_existing", False))
    proxy = getattr(args, "proxy", None)
    quality = getattr(args, "quality", None)
    template = getattr(args, "template", DEFAULT_TEMPLATE)
    jobs = getattr(args, "jobs", 1)
    dry_run = bool(getattr(args, "dry_run", False))
    thread = bool(getattr(args, "thread", False))
    videos_only = bool(getattr(args, "videos_only", False))
    images_only = bool(getattr(args, "images_only", False))
    min_size = getattr(args, "min_size", None)
    manifest_path = getattr(args, "manifest", None)
    limit = getattr(args, "limit", 20)
    audio_only, video_format, image_format = resolve_formats(args)
    users = users or []

    downloaded_files = []
    skipped_files = []
    filtered_files = []
    planned_files = []
    failed_urls = []
    errors = []
    tasks = []
    manifest_entries = []
    duplicates = 0
    seen_media = set()
    claimed_dests = set()

    def manifest_record(url, status, **extra):
        if not manifest_path or dry_run:
            return
        entry = {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "url": url,
            "status": status,
        }
        entry.update(extra)
        manifest_entries.append(entry)

    def fail(url, message):
        if url not in failed_urls:
            failed_urls.append(url)
        errors.append({"url": url, "error": message})
        manifest_record(url, "failed", error=message)
        if not json_mode:
            print(f"  failed: {message}")

    sources = [("url", url) for url in urls] + [("user", user) for user in users]
    for index, (source_kind, source) in enumerate(sources, 1):
        label = source if source_kind == "url" else f"@{source}"
        if not json_mode:
            print(f"[{index}/{len(sources)}] {label}")
        try:
            if source_kind == "user":
                results = client.fetch_user_tweets(source, limit)
                tweets = parse_timeline_tweets(results, source)
            else:
                tweet_id = extract_tweet_id(source)
                if thread:
                    results = client.fetch_thread(tweet_id)
                    tweets = parse_timeline_tweets(results, tweet_id)
                else:
                    tweets = [parse_tweet_payload(client.fetch_tweet(tweet_id), tweet_id)]
        except XError as exc:
            fail(label, str(exc))
            continue

        source_had_media = False
        source_task_count = 0
        for tweet in tweets:
            media_items = []
            if not images_only:
                media_items += [("video", video) for video in tweet["videos"]]
            if not videos_only and not audio_only:
                media_items += [("image", image) for image in tweet["images"]]
            if not media_items:
                if tweet["videos"] or tweet["images"]:
                    source_had_media = True
                continue
            source_had_media = True
            for kind, media in media_items:
                key = (kind, media["id"])
                if key in seen_media:
                    duplicates += 1
                    continue
                seen_media.add(key)
                username = media.get("author") or tweet["screen_name"]
                title = media.get("title") if "title" in media else tweet.get("title", "")
                date = media.get("date") or tweet.get("date", "")
                if kind == "video":
                    best = pick_format(media["formats"], quality)
                    try:
                        _require_media_url(best["url"])
                    except XError as exc:
                        fail(label, str(exc))
                        continue
                    target_ext = "mp3" if audio_only else (video_format or "mp4")
                    width = best["width"]
                    height = best["height"]
                    media_type = media.get("type") or "video"
                    is_hls = bool(best.get("hls"))
                    source_ext = "mp4"
                    needs_conversion = audio_only or target_ext != "mp4"
                else:
                    try:
                        _require_media_url(media["url"])
                    except XError as exc:
                        fail(label, str(exc))
                        continue
                    best = None
                    target_ext = image_format or media["ext"]
                    width = media["width"]
                    height = media["height"]
                    media_type = "photo"
                    is_hls = False
                    source_ext = media["ext"]
                    needs_conversion = (source_ext or "").lower() != target_ext.lower()
                base = render_template(
                    template,
                    username,
                    media["id"],
                    title,
                    date,
                    width=width,
                    height=height,
                    ext=target_ext,
                    media_type=media_type,
                )
                dest = _unique_destination(
                    outdir, base, target_ext, media["id"], claimed_dests
                )
                tasks.append(
                    {
                        "url": label,
                        "kind": kind,
                        "media": media,
                        "dest": dest,
                        "label": dest.stem,
                        "format": best,
                        "target_ext": target_ext,
                        "source_ext": source_ext,
                        "is_hls": is_hls,
                        "needs_conversion": needs_conversion,
                    }
                )
                source_task_count += 1
        if not source_had_media and source_task_count == 0:
            if source_kind == "user":
                message = f"no media could be found in recent posts from @{source}"
            elif thread:
                message = "no video or image could be found in this thread"
            elif audio_only:
                message = "no video could be found in this tweet (--audio-only skips images)"
            elif images_only:
                message = "no images could be found in this tweet"
            elif videos_only:
                message = "no videos could be found in this tweet"
            else:
                message = "no video or image could be found in this tweet"
            fail(label, message)

    if dry_run:
        if not json_mode:
            print()
        for task in tasks:
            dest = task["dest"]
            if skip_existing and dest.exists() and dest.stat().st_size > 0:
                skipped_files.append(str(dest))
                if not json_mode:
                    print(f"  skipped (exists): {dest}")
            else:
                planned_files.append(str(dest))
                if not json_mode:
                    print(f"  would save: {dest}")
        if json_mode:
            summary = {
                "dry_run": True,
                "downloaded": 0,
                "skipped": len(skipped_files),
                "filtered": 0,
                "failed": len(failed_urls),
                "duplicates_skipped": duplicates,
                "files": [],
                "skipped_files": skipped_files,
                "filtered_files": [],
                "planned": len(planned_files),
                "planned_files": planned_files,
                "failed_urls": failed_urls,
                "errors": errors,
            }
            print(json.dumps(summary, indent=2, ensure_ascii=False))
        else:
            print()
            parts = [f"{len(planned_files)} planned"]
            if skipped_files:
                parts.append(f"{len(skipped_files)} skipped")
            parts.append(f"{len(failed_urls)} failed")
            print(f"Done: {', '.join(parts)}.")
            if failed_urls:
                print("Failed URLs:")
                for url in failed_urls:
                    print(f"  {url}")
        return 1 if failed_urls else 0

    parallel = jobs > 1 and len(tasks) > 1
    show_progress = not json_mode and not parallel

    def download_call(url, path, label):
        kwargs = {
            "proxy": proxy,
            "show_progress": show_progress,
            "quiet": json_mode,
        }
        if min_size is not None:
            kwargs["min_size"] = min_size
        return download_to(url, path, label, **kwargs)

    def process(task):
        dest = task["dest"]
        if skip_existing and dest.exists() and dest.stat().st_size > 0:
            return "skipped"
        dest.parent.mkdir(parents=True, exist_ok=True)
        media = task["media"]
        if task["kind"] == "video":
            fmt = task["format"]
            url = fmt["url"]
            if task["is_hls"]:
                if not task["needs_conversion"]:
                    kwargs = {
                        "proxy": proxy,
                        "show_progress": show_progress,
                        "quiet": json_mode,
                    }
                    if min_size is not None:
                        kwargs["min_size"] = min_size
                    status = download_hls(url, dest, task["label"], **kwargs)
                    return status or "downloaded"
            elif not task["needs_conversion"]:
                status = download_call(url, dest, task["label"])
                return status or "downloaded"
            with tempfile.TemporaryDirectory(dir=outdir) as tmpdir:
                src = Path(tmpdir) / "source.mp4"
                if task["is_hls"]:
                    kwargs = {
                        "proxy": proxy,
                        "show_progress": show_progress,
                        "quiet": json_mode,
                    }
                    if min_size is not None:
                        kwargs["min_size"] = min_size
                    status = download_hls(url, src, task["label"], **kwargs)
                else:
                    status = download_call(url, src, task["label"])
                if status == "filtered":
                    return "filtered"
                conv = dest.with_name(dest.stem + ".converting" + dest.suffix)
                try:
                    convert_media(src, conv, task["target_ext"])
                    os.replace(conv, dest)
                finally:
                    if conv.exists():
                        conv.unlink()
            return "downloaded"

        url = media["url"]
        if not task["needs_conversion"]:
            status = download_call(url, dest, task["label"])
            return status or "downloaded"
        with tempfile.TemporaryDirectory(dir=outdir) as tmpdir:
            src_ext = task["source_ext"] or media.get("ext") or "jpg"
            src = Path(tmpdir) / f"source.{src_ext}"
            status = download_call(url, src, task["label"])
            if status == "filtered":
                return "filtered"
            conv = dest.with_name(dest.stem + ".converting" + dest.suffix)
            try:
                convert_media(src, conv, task["target_ext"])
                os.replace(conv, dest)
            finally:
                if conv.exists():
                    conv.unlink()
        return "downloaded"

    def record(task, status):
        dest = task["dest"]
        media_id = task["media"]["id"]
        if status == "downloaded":
            downloaded_files.append(str(dest))
            manifest_record(
                task["url"],
                "downloaded",
                kind=task["kind"],
                media_id=media_id,
                dest=str(dest),
                size=dest.stat().st_size if dest.exists() else None,
            )
            if not json_mode:
                print(f"  saved: {dest}")
        elif status == "skipped":
            skipped_files.append(str(dest))
            manifest_record(
                task["url"],
                "skipped",
                kind=task["kind"],
                media_id=media_id,
                dest=str(dest),
                size=dest.stat().st_size if dest.exists() else None,
            )
            if not json_mode:
                print(f"  skipped (exists): {dest}")
        elif status == "filtered":
            filtered_files.append(str(dest))
            manifest_record(
                task["url"],
                "filtered",
                kind=task["kind"],
                media_id=media_id,
                dest=str(dest),
                reason="too small",
            )
            if not json_mode:
                print(f"  skipped (too small): {dest}")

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

    if manifest_path and not dry_run:
        try:
            write_manifest(manifest_path, manifest_entries)
        except OSError as exc:
            print(f"warning: could not write manifest: {exc}", file=sys.stderr)

    if json_mode:
        summary = {
            "dry_run": False,
            "downloaded": len(downloaded_files),
            "skipped": len(skipped_files),
            "filtered": len(filtered_files),
            "failed": len(failed_urls),
            "duplicates_skipped": duplicates,
            "files": downloaded_files,
            "skipped_files": skipped_files,
            "filtered_files": filtered_files,
            "planned": 0,
            "planned_files": [],
            "failed_urls": failed_urls,
            "errors": errors,
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print()
        parts = [f"{len(downloaded_files)} downloaded"]
        if skipped_files:
            parts.append(f"{len(skipped_files)} skipped")
        if filtered_files:
            parts.append(f"{len(filtered_files)} filtered")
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
            "placeholders: {username}, {id}, {title}, {date}, {width}, "
            "{height}, {ext}, {type}"
        ),
    )
    parser.add_argument(
        "-i",
        "--input",
        action="append",
        type=Path,
        metavar="FILE",
        help="read URLs from FILE (one per line; can be repeated)",
    )
    parser.add_argument(
        "--user",
        action="append",
        metavar="USERNAME",
        help="download media from a user's recent posts (e.g. @alice; repeatable)",
    )
    parser.add_argument(
        "--limit",
        type=parse_limit,
        default=20,
        metavar="N",
        help="max posts to inspect per --user (default: 20)",
    )
    parser.add_argument(
        "--thread",
        action="store_true",
        help="download media from all posts in the same conversation thread",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be downloaded without saving files",
    )
    parser.add_argument(
        "--videos-only",
        action="store_true",
        help="skip images and download videos only",
    )
    parser.add_argument(
        "--images-only",
        action="store_true",
        help="skip videos and download images only",
    )
    parser.add_argument(
        "--min-size",
        type=parse_size,
        metavar="SIZE",
        help="skip files smaller than SIZE (e.g. 500KB, 10MB)",
    )
    parser.add_argument(
        "--format",
        type=parse_format,
        metavar="FORMAT",
        help=(
            "convert output: video (mp4, mkv, webm, mov, avi), "
            "image (jpg, png, webp), or mp3 (audio only)"
        ),
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        metavar="FILE",
        help="append JSON-lines run history to FILE",
    )
    parser.add_argument(
        "--cookie-file",
        type=Path,
        metavar="FILE",
        help="load X cookies from a Netscape cookies.txt file",
    )
    parser.add_argument(
        "--cookies-from-browser",
        type=str.lower,
        choices=("firefox", "chrome", "chromium", "brave", "edge"),
        metavar="BROWSER",
        help="load X cookies from a local browser",
    )
    parser.add_argument(
        "--retries",
        type=parse_limit,
        default=3,
        metavar="N",
        help="retries for rate-limited API requests (default: 3)",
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

    if args.videos_only and args.images_only:
        parser.error("--videos-only and --images-only cannot be combined")
    fmt = args.format
    audio_only = args.audio_only or fmt == "mp3"
    if args.audio_only and fmt in VIDEO_FORMATS:
        parser.error("--audio-only cannot be combined with a video --format")
    if args.audio_only and fmt in IMAGE_FORMATS:
        parser.error("--audio-only cannot be combined with an image --format")
    if audio_only and args.images_only:
        parser.error("--audio-only cannot be combined with --images-only")

    users = [
        name.strip().lstrip("@")
        for name in (args.user or [])
        if name.strip().lstrip("@")
    ]
    raw_chunks = []
    if args.input:
        try:
            raw_chunks.extend(read_input_files(args.input))
        except XError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    raw_chunks.extend(args.urls)

    if not raw_chunks and not users and not args.list_formats and sys.stdin.isatty():
        return interactive_loop(args)

    if raw_chunks:
        urls = collect_urls(raw_chunks)
    elif not users and not args.list_formats:
        urls = collect_urls([])
    else:
        urls = []

    if not urls and not users:
        print(
            "No X/Twitter URLs found. Pass URLs as arguments or pipe them on stdin.",
            file=sys.stderr,
        )
        return 2

    if args.list_formats:
        if not urls:
            print(
                "No X/Twitter URLs found. Pass URLs as arguments or pipe them on stdin.",
                file=sys.stderr,
            )
            return 2
        try:
            return list_formats(urls, args)
        except XError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    try:
        return run_batch(urls, args, users=users)
    except XError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _menu_input(label: str):
    try:
        return input(paint(213, f"  {label} ")).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def _value_input(label: str):
    try:
        return input(paint(213, f"  {label}: ")).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def _current_format_label(args) -> str:
    fmt = getattr(args, "format", None)
    if fmt:
        return fmt
    if getattr(args, "audio_only", False):
        return "mp3"
    return "original"


def _current_filter_label(args) -> str:
    if getattr(args, "videos_only", False):
        return "videos"
    if getattr(args, "images_only", False):
        return "images"
    return "all"


def _cookie_status(args) -> str:
    if getattr(args, "cookie", None):
        return "string"
    path = getattr(args, "cookie_file", None)
    if path:
        return f"file: {path}"
    browser = getattr(args, "cookies_from_browser", None)
    if browser:
        return f"browser: {browser}"
    return "none"


def _settings_summary(args) -> str:
    quality = getattr(args, "quality", None)
    quality_label = f"{quality}p" if quality else "best"
    dry_run = "on" if getattr(args, "dry_run", False) else "off"
    return (
        f"  active: {_current_format_label(args)} · quality {quality_label}"
        f" · media {_current_filter_label(args)} · dry-run {dry_run}"
    )


def _interactive_cookies(args) -> bool:
    while True:
        print()
        print(paint(245, f"  cookies: {_cookie_status(args)}"))
        print(paint(51, "  [1]") + "  Cookie string")
        print(paint(51, "  [2]") + "  Cookie file (Netscape format)")
        print(paint(51, "  [3]") + "  Cookies from browser")
        print(paint(51, "  [4]") + "  Clear cookies")
        print(paint(51, "  [5]") + "  Back")
        print()
        choice = _menu_input("cookies >")
        if choice is None:
            return False
        if choice in ("5", "b", "back", ""):
            return True
        if choice == "1":
            value = _value_input("Cookie string")
            if value is None:
                return False
            if value:
                args.cookie = value
                args.cookie_file = None
                args.cookies_from_browser = None
                print(paint(245, "  cookie string set."))
            continue
        if choice == "2":
            value = _value_input("Path to cookies.txt")
            if value is None:
                return False
            if value:
                path = Path(value).expanduser()
                try:
                    load_cookie_file(path)
                except XError as exc:
                    print(paint(244, f"  {exc}"))
                    continue
                args.cookie_file = path
                args.cookie = None
                args.cookies_from_browser = None
                print(paint(245, f"  cookie file set: {path}"))
            continue
        if choice == "3":
            value = _value_input("Browser (firefox, chrome, chromium, brave, edge)")
            if value is None:
                return False
            browser = value.lower()
            if browser not in ("firefox", "chrome", "chromium", "brave", "edge"):
                print(paint(244, "  unsupported browser."))
                continue
            try:
                cookies_from_browser(browser)
            except XError as exc:
                print(paint(244, f"  {exc}"))
                continue
            args.cookies_from_browser = browser
            args.cookie = None
            args.cookie_file = None
            print(paint(245, f"  browser cookies set: {browser}"))
            continue
        if choice == "4":
            args.cookie = None
            args.cookie_file = None
            args.cookies_from_browser = None
            print(paint(245, "  cookies cleared."))
            continue
        print(paint(244, "  Invalid choice — press 1-5."))


def _interactive_settings(args, defaults) -> bool:
    while True:
        output = getattr(args, "output", DEFAULT_OUTDIR)
        quality = getattr(args, "quality", None)
        template = getattr(args, "template", DEFAULT_TEMPLATE)
        manifest = getattr(args, "manifest", None)
        min_size = getattr(args, "min_size", None)
        rows = [
            ("1", "Output folder", str(output)),
            ("2", "Video quality", f"{quality}p" if quality else "best"),
            ("3", "Output format", _current_format_label(args)),
            ("4", "Audio only", "on" if getattr(args, "audio_only", False) else "off"),
            ("5", "Media filter", _current_filter_label(args)),
            (
                "6",
                "Minimum file size",
                format_bytes(min_size) if min_size is not None else "none",
            ),
            ("7", "Filename template", template),
            (
                "8",
                "Skip existing",
                "on" if getattr(args, "skip_existing", False) else "off",
            ),
            ("9", "Dry run", "on" if getattr(args, "dry_run", False) else "off"),
            ("10", "Parallel jobs", str(getattr(args, "jobs", 4))),
            (
                "11",
                "Proxy",
                str(getattr(args, "proxy", None) or "none"),
            ),
            ("12", "Cookies", _cookie_status(args)),
            (
                "13",
                "Manifest file",
                str(manifest) if manifest else "off",
            ),
            (
                "14",
                "JSON output",
                "on" if getattr(args, "json", False) else "off",
            ),
            ("15", "API retries", str(getattr(args, "retries", 3))),
            ("16", "User post limit", str(getattr(args, "limit", 20))),
            ("17", "Reset settings", ""),
            ("18", "Back", ""),
        ]
        print()
        for number, label, value in rows:
            line = paint(51, f"  [{number}]".ljust(7)) + f"  {label:<20}"
            if value:
                line += "  " + paint(245, value)
            print(line)
        print()
        choice = _menu_input("settings >")
        if choice is None:
            return False
        if choice in ("18", "b", "back", ""):
            return True
        if choice == "1":
            value = _value_input("Output folder")
            if value is None:
                return False
            if value:
                args.output = Path(value).expanduser()
            continue
        if choice == "2":
            value = _value_input("Max video height (e.g. 720; 'none' for best)")
            if value is None:
                return False
            if not value:
                continue
            if value.lower() in ("none", "best"):
                args.quality = None
                continue
            try:
                args.quality = parse_quality(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
            continue
        if choice == "3":
            print(paint(245, "  formats: mp4 mkv webm mov avi · jpg png webp · mp3 · original"))
            value = _value_input("Output format")
            if value is None:
                return False
            if not value:
                continue
            if value.lower() in ("none", "original"):
                args.format = None
                continue
            try:
                fmt = parse_format(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
                continue
            args.format = fmt
            if fmt in VIDEO_FORMATS or fmt in IMAGE_FORMATS:
                args.audio_only = False
            if fmt == "mp3":
                args.images_only = False
            continue
        if choice == "4":
            if getattr(args, "audio_only", False):
                args.audio_only = False
                if getattr(args, "format", None) == "mp3":
                    args.format = None
            else:
                args.audio_only = True
                if getattr(args, "format", None) in VIDEO_FORMATS + IMAGE_FORMATS:
                    args.format = None
                args.images_only = False
            continue
        if choice == "5":
            value = _value_input("Media filter (1=all, 2=videos only, 3=images only)")
            if value is None:
                return False
            if not value:
                continue
            if value in ("1", "all"):
                args.videos_only = False
                args.images_only = False
            elif value in ("2", "videos"):
                args.videos_only = True
                args.images_only = False
            elif value in ("3", "images"):
                args.videos_only = False
                args.images_only = True
                if getattr(args, "audio_only", False) or getattr(args, "format", None) == "mp3":
                    args.audio_only = False
                    if getattr(args, "format", None) == "mp3":
                        args.format = None
                    print(paint(245, "  audio-only disabled for image filter."))
            else:
                print(paint(244, "  invalid filter."))
            continue
        if choice == "6":
            value = _value_input("Minimum file size (e.g. 500KB, 10MB; 'none' to clear)")
            if value is None:
                return False
            if not value:
                continue
            if value.lower() in ("none", "off"):
                args.min_size = None
                continue
            try:
                args.min_size = parse_size(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
            continue
        if choice == "7":
            print(paint(245, "  placeholders: {username} {id} {title} {date} {width} {height} {ext} {type}"))
            value = _value_input("Filename template (or 'default')")
            if value is None:
                return False
            if not value:
                continue
            if value.lower() == "default":
                args.template = DEFAULT_TEMPLATE
                continue
            try:
                args.template = validate_template(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
            continue
        if choice == "8":
            args.skip_existing = not bool(getattr(args, "skip_existing", False))
            continue
        if choice == "9":
            args.dry_run = not bool(getattr(args, "dry_run", False))
            continue
        if choice == "10":
            value = _value_input("Parallel jobs")
            if value is None:
                return False
            if not value:
                continue
            try:
                args.jobs = parse_jobs(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
            continue
        if choice == "11":
            value = _value_input("Proxy URL (or 'none' to clear)")
            if value is None:
                return False
            if not value:
                continue
            args.proxy = None if value.lower() in ("none", "off") else value
            continue
        if choice == "12":
            if not _interactive_cookies(args):
                return False
            continue
        if choice == "13":
            value = _value_input("Manifest path (or 'off')")
            if value is None:
                return False
            if not value:
                continue
            if value.lower() in ("none", "off"):
                args.manifest = None
            else:
                args.manifest = Path(value).expanduser()
            continue
        if choice == "14":
            args.json = not bool(getattr(args, "json", False))
            continue
        if choice == "15":
            value = _value_input("API retries")
            if value is None:
                return False
            if not value:
                continue
            try:
                args.retries = parse_limit(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
            continue
        if choice == "16":
            value = _value_input("Max posts per user")
            if value is None:
                return False
            if not value:
                continue
            try:
                args.limit = parse_limit(value)
            except argparse.ArgumentTypeError as exc:
                print(paint(244, f"  {exc}"))
            continue
        if choice == "17":
            for name, value in defaults.items():
                setattr(args, name, value)
            print(paint(245, "  settings reset."))
            continue
        print(paint(244, "  Invalid choice — press 1-18."))


def interactive_loop(args) -> int:
    print_banner()
    defaults = {
        name: getattr(args, name, value)
        for name, value in SETTING_DEFAULTS.items()
    }

    def run_download(urls=None, users=None, use_thread=False):
        print()
        previous_thread = getattr(args, "thread", False)
        if use_thread:
            args.thread = True
        try:
            run_batch(urls or [], args, users=users)
        except KeyboardInterrupt:
            print("\n" + paint(244, "  Download interrupted."))
        except XError as exc:
            print(paint(244, f"  failed: {exc}"))
        finally:
            if use_thread:
                args.thread = previous_thread
        print()

    while True:
        print(paint(51, "  [1]") + "  Download a single URL")
        print(paint(51, "  [2]") + "  Download multiple links")
        print(paint(51, "  [3]") + "  Download a user's recent posts")
        print(paint(51, "  [4]") + "  Download a whole thread")
        print(paint(51, "  [5]") + "  List available formats")
        print(paint(51, "  [6]") + "  Download links from a file")
        print(paint(51, "  [7]") + "  Settings")
        print(paint(51, "  [8]") + "  Quit")
        print()
        print(paint(245, _settings_summary(args)))
        choice = _menu_input("xtractor >")
        if choice is None:
            return 0

        if choice == "8":
            print(paint(245, "  Extractor offline."))
            return 0
        if choice == "1":
            value = _value_input("Paste URL")
            if value is None:
                return 0
            urls = collect_urls([value])
            if not urls:
                print(paint(244, "  No X/Twitter URLs found in that input."))
                continue
            run_download(urls)
            continue
        if choice == "2":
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
            if not urls:
                print(paint(244, "  No X/Twitter URLs found in that input."))
                continue
            run_download(urls)
            continue
        if choice == "3":
            value = _value_input("Username (e.g. @alice)")
            if value is None:
                return 0
            username = value.strip().lstrip("@")
            if not username:
                print(paint(244, "  Username cannot be empty."))
                continue
            run_download(users=[username])
            continue
        if choice == "4":
            value = _value_input("Paste thread URL")
            if value is None:
                return 0
            urls = collect_urls([value])
            if not urls:
                print(paint(244, "  No X/Twitter URLs found in that input."))
                continue
            run_download(urls, use_thread=True)
            continue
        if choice == "5":
            value = _value_input("Paste URL")
            if value is None:
                return 0
            urls = collect_urls([value])
            if not urls:
                print(paint(244, "  No X/Twitter URLs found in that input."))
                continue
            print()
            try:
                list_formats(urls, args)
            except KeyboardInterrupt:
                print("\n" + paint(244, "  Interrupted."))
            except XError as exc:
                print(paint(244, f"  failed: {exc}"))
            print()
            continue
        if choice == "6":
            value = _value_input("Path to file of URLs")
            if value is None:
                return 0
            if not value:
                print(paint(244, "  Path cannot be empty."))
                continue
            try:
                chunks = read_input_files([value])
            except XError as exc:
                print(paint(244, f"  {exc}"))
                continue
            urls = collect_urls(chunks)
            if not urls:
                print(paint(244, "  No X/Twitter URLs found in that file."))
                continue
            run_download(urls)
            continue
        if choice == "7":
            if not _interactive_settings(args, defaults):
                return 0
            continue
        print(paint(244, "  Invalid choice — press 1-8."))


if __name__ == "__main__":
    sys.exit(main())
