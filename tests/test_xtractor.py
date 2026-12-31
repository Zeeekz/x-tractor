#!/usr/bin/env python3
"""Unit tests for x-tractor."""

import argparse
import email.message
import io
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import xtractor  # noqa: E402


def video_media(media_id="999", width=1280, height=720, bitrate=2176000):
    return {
        "id_str": media_id,
        "type": "video",
        "video_info": {
            "variants": [
                {
                    "content_type": "application/x-mpegURL",
                    "url": "https://video.twimg.com/pl.m3u8",
                },
                {
                    "content_type": "video/mp4",
                    "url": f"https://video.twimg.com/video/{width}x{height}/clip.mp4",
                    "bitrate": bitrate,
                },
            ]
        },
    }


def photo_media(media_id="888", url="https://pbs.twimg.com/media/ABC.jpg"):
    return {
        "id_str": media_id,
        "type": "photo",
        "media_url_https": url,
        "sizes": {
            "small": {"w": 320, "h": 400},
            "large": {"w": 1536, "h": 1920},
        },
    }


def tweet_result(
    user="alice",
    text="hello world",
    media=None,
    created_at="Wed Oct 10 20:19:24 +0000 2018",
    typename="Tweet",
    quoted=None,
    legacy_extra=None,
):
    media = media or []
    legacy = {
        "full_text": text,
        "created_at": created_at,
        "entities": {"media": media},
        "extended_entities": {"media": media},
    }
    if legacy_extra:
        legacy.update(legacy_extra)
    result = {
        "__typename": typename,
        "legacy": legacy,
        "core": {
            "user_results": {
                "result": {
                    "legacy": {"screen_name": user, "name": user.title()}
                }
            }
        },
    }
    if quoted:
        result["quoted_status_result"] = {"result": quoted}
    return result


def payload(result):
    return {"data": {"tweetResult": {"result": result}}}


def with_rest_id(result, rest_id):
    result["rest_id"] = rest_id
    return result


def timeline_payload(results):
    entries = [
        {
            "entryId": f"entry-{index}",
            "content": {
                "itemContent": {
                    "tweet_results": {"result": result},
                }
            },
        }
        for index, result in enumerate(results)
    ]
    return {
        "data": {
            "threaded_conversation_with_injections_v2": {
                "instructions": [{"type": "TimelineAddEntries", "entries": entries}]
            }
        }
    }


class UrlParsingTests(unittest.TestCase):
    def test_extract_urls_strips_trailing_punctuation(self):
        text = "check https://x.com/alice/status/123, and https://twitter.com/bob/status/456!"
        self.assertEqual(
            xtractor.extract_urls(text),
            ["https://x.com/alice/status/123", "https://twitter.com/bob/status/456"],
        )

    def test_normalize_url_rewrites_twitter_host(self):
        self.assertEqual(
            xtractor.normalize_url("https://twitter.com/alice/status/1"),
            "https://x.com/alice/status/1",
        )

    def test_collect_urls_dedupes_and_accepts_bare_urls(self):
        urls = xtractor.collect_urls(
            [
                "x.com/alice/status/1",
                "https://x.com/alice/status/1",
                "https://twitter.com/bob/status/2",
            ]
        )
        self.assertEqual(
            urls,
            ["https://x.com/alice/status/1", "https://x.com/bob/status/2"],
        )

    def test_extract_tweet_id(self):
        self.assertEqual(
            xtractor.extract_tweet_id("https://x.com/alice/status/12345/photo/1"),
            "12345",
        )
        with self.assertRaises(xtractor.XError):
            xtractor.extract_tweet_id("https://x.com/alice")

    def test_clean_title(self):
        self.assertEqual(
            xtractor.clean_title("hello   world\nhttps://t.co/abc / path?"),
            "hello world path",
        )
        self.assertEqual(len(xtractor.clean_title("x" * 200)), 80)


class FormatSelectionTests(unittest.TestCase):
    def test_video_formats_sorted_by_area_and_bitrate(self):
        variants = [
            {"content_type": "video/mp4", "url": "https://video.twimg.com/320x180/a.mp4", "bitrate": 500000},
            {"content_type": "video/mp4", "url": "https://video.twimg.com/1280x720/b.mp4", "bitrate": 2000000},
            {"content_type": "application/x-mpegURL", "url": "https://video.twimg.com/playlist.m3u8"},
            {"content_type": "video/mp4", "url": "https://video.twimg.com/640x360/c.mp4", "bitrate": 900000},
        ]
        formats = xtractor.video_formats(variants)
        self.assertEqual([f["height"] for f in formats], [180, 360, 720])
        self.assertEqual(formats[-1]["id"], "http-2000")

    def test_pick_format_quality_cap_and_fallback(self):
        formats = xtractor.video_formats(
            [
                {"content_type": "video/mp4", "url": "https://video.twimg.com/1280x720/a.mp4", "bitrate": 1},
                {"content_type": "video/mp4", "url": "https://video.twimg.com/640x360/b.mp4", "bitrate": 1},
            ]
        )
        self.assertEqual(xtractor.pick_format(formats, 360)["height"], 360)
        self.assertEqual(xtractor.pick_format(formats, 2160)["height"], 720)
        self.assertEqual(xtractor.pick_format(formats, 100)["height"], 720)
        self.assertEqual(xtractor.pick_format(formats)["height"], 720)

    def test_parse_quality(self):
        self.assertEqual(xtractor.parse_quality("720"), 720)
        self.assertEqual(xtractor.parse_quality("1080p"), 1080)
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.parse_quality("best")

    def test_parse_jobs(self):
        self.assertEqual(xtractor.parse_jobs("3"), 3)
        for bad in ("0", "-1", "abc"):
            with self.assertRaises(argparse.ArgumentTypeError):
                xtractor.parse_jobs(bad)


class PayloadParsingTests(unittest.TestCase):
    def test_video_and_image_media(self):
        result = tweet_result(
            user="alice",
            text="a post",
            media=[video_media(), photo_media()],
        )
        tweet = xtractor.parse_tweet_payload(payload(result), "111")
        self.assertEqual(tweet["screen_name"], "alice")
        self.assertEqual(tweet["title"], "a post")
        self.assertEqual(tweet["date"], "2018-10-10")
        self.assertEqual(len(tweet["videos"]), 1)
        video = tweet["videos"][0]
        self.assertEqual(video["id"], "999")
        self.assertEqual(video["author"], "alice")
        self.assertEqual(video["formats"][-1]["height"], 720)
        self.assertEqual(len(tweet["images"]), 1)
        image = tweet["images"][0]
        self.assertEqual(image["id"], "888")
        self.assertEqual(image["ext"], "jpg")
        self.assertEqual((image["width"], image["height"]), (1536, 1920))

    def test_quoted_tweet_video_included_with_its_author(self):
        quoted = tweet_result(
            user="quoteduser",
            text="quoted clip",
            media=[video_media(media_id="777")],
        )
        result = tweet_result(
            user="alice",
            text="look at this",
            media=[],
            quoted=quoted,
        )
        tweet = xtractor.parse_tweet_payload(payload(result), "222")
        self.assertEqual(tweet["screen_name"], "alice")
        self.assertEqual(len(tweet["videos"]), 1)
        self.assertEqual(tweet["videos"][0]["author"], "quoteduser")
        self.assertEqual(tweet["videos"][0]["title"], "quoted clip")
        self.assertEqual(tweet["videos"][0]["id"], "777")

    def test_retweet_unwrapped(self):
        inner = tweet_result(
            user="original",
            text="original video",
            media=[video_media(media_id="666")],
        )
        result = tweet_result(
            user="retweeter",
            text="RT",
            media=[],
            legacy_extra={"retweeted_status_result": {"result": inner}},
        )
        tweet = xtractor.parse_tweet_payload(payload(result), "333")
        self.assertEqual(tweet["screen_name"], "original")
        self.assertEqual(tweet["videos"][0]["id"], "666")

    def test_visibility_wrapper_unwrapped(self):
        inner = tweet_result(
            user="alice", text="wrapped", media=[photo_media()]
        )
        result = {
            "__typename": "TweetWithVisibilityResults",
            "tweet": inner,
        }
        tweet = xtractor.parse_tweet_payload(payload(result), "444")
        self.assertEqual(len(tweet["images"]), 1)

    def test_error_cases(self):
        with self.assertRaisesRegex(xtractor.XError, "unavailable"):
            xtractor.parse_tweet_payload(payload({"__typename": "TweetTombstone"}), "1")
        with self.assertRaisesRegex(xtractor.XError, "requires login"):
            xtractor.parse_tweet_payload(
                payload({"__typename": "TweetUnavailable", "reason": "Protected"}), "1"
            )
        with self.assertRaisesRegex(xtractor.XError, "no video or image"):
            xtractor.parse_tweet_payload(payload(tweet_result(media=[])), "1")
        with self.assertRaisesRegex(xtractor.XError, "not found"):
            xtractor.parse_tweet_payload({"data": {}}, "1")

    def test_formats_summary_structure(self):
        result = tweet_result(media=[video_media(), photo_media()])
        tweet = xtractor.parse_tweet_payload(payload(result), "555")
        summary = xtractor.tweet_formats_summary(tweet)
        self.assertEqual(summary["videos"][0]["id"], "999")
        self.assertEqual(summary["videos"][0]["formats"][0]["ext"], "mp4")
        self.assertEqual(summary["images"][0]["id"], "888")
        self.assertEqual(summary["images"][0]["ext"], "jpg")


class TemplateTests(unittest.TestCase):
    def test_validate_template(self):
        self.assertEqual(xtractor.validate_template("{username}-{id}"), "{username}-{id}")
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.validate_template("{unknown}")
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.validate_template("{username")

    def test_render_default_and_empty_title(self):
        self.assertEqual(
            xtractor.render_template(
                xtractor.DEFAULT_TEMPLATE, "alice", "123", "hello", "2020-01-02"
            ),
            Path("alice - 123 [hello]"),
        )
        self.assertEqual(
            xtractor.render_template(
                xtractor.DEFAULT_TEMPLATE, "alice", "123", "", "2020-01-02"
            ),
            Path("alice - 123"),
        )

    def test_render_subdirectories_and_date(self):
        self.assertEqual(
            xtractor.render_template(
                "{username}/{date}/{id} - {title}",
                "alice",
                "123",
                "clip",
                "2020-01-02",
            ),
            Path("alice/2020-01-02/123 - clip"),
        )

    def test_render_sanitizes_and_blocks_traversal(self):
        rendered = xtractor.render_template(
            "{title}", "alice", "1", "../../etc/passwd", "2020-01-02"
        )
        self.assertNotIn("..", rendered.parts)
        self.assertEqual(rendered, Path("etc/passwd"))
        rendered = xtractor.render_template(
            "{title}", "alice", "1", 'a<b>:c"d|e?f*g', "2020-01-02"
        )
        self.assertEqual(rendered, Path("a b c d e f g"))

    def test_render_fallback_when_empty(self):
        rendered = xtractor.render_template("{title}", "alice", "42", "", "")
        self.assertEqual(rendered, Path("alice - 42"))


class ClientTests(unittest.TestCase):
    def test_guest_client_defaults(self):
        client = xtractor.XClient()
        self.assertFalse(client.authenticated)
        self.assertIsNone(client.csrf_token)

    def test_cookie_client_extracts_csrf_and_proxy(self):
        client = xtractor.XClient(
            proxy="http://127.0.0.1:8080",
            cookie="auth_token=abc; ct0=csrf123; lang=en",
        )
        self.assertTrue(client.authenticated)
        self.assertEqual(client.csrf_token, "csrf123")
        self.assertEqual(client.cookie, "auth_token=abc; ct0=csrf123; lang=en")


class RateLimitTests(unittest.TestCase):
    def test_format_wait(self):
        self.assertEqual(xtractor.format_wait(45), "45s")
        self.assertEqual(xtractor.format_wait(95), "1m 35s")
        self.assertEqual(xtractor.format_wait(3600), "1h")
        self.assertEqual(xtractor.format_wait(3720), "1h 2m")

    def test_rate_limit_message_uses_reset_header(self):
        self.assertEqual(
            xtractor.rate_limit_message({"x-rate-limit-reset": "1000"}, now=905),
            "rate limited by X — try again in 1m 35s",
        )
        self.assertEqual(
            xtractor.rate_limit_message({}, now=905),
            "rate limited by X — wait a bit and try again",
        )


class FakeClient:
    def __init__(self, tweets):
        self.tweets = tweets

    def fetch_tweet(self, tweet_id):
        return self.tweets[tweet_id]


def batch_args(tmpdir, **overrides):
    values = dict(
        output=Path(tmpdir),
        quality=None,
        audio_only=False,
        template=xtractor.DEFAULT_TEMPLATE,
        skip_existing=False,
        proxy=None,
        jobs=1,
        json=True,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class BatchTests(unittest.TestCase):
    def make_payloads(self):
        return {
            "111": payload(
                tweet_result(
                    user="alice",
                    text="first",
                    media=[video_media(media_id="1001")],
                )
            ),
            "222": payload(
                tweet_result(
                    user="bob",
                    text="second",
                    media=[photo_media(media_id="2002")],
                )
            ),
        }

    def fake_download(self, url, dest, label, proxy=None, show_progress=True, quiet=False):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"data")

    def test_run_batch_template_and_json_summary(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}/{id}"),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 1)
            self.assertEqual(summary["failed"], 0)
            dest = Path(tmpdir) / "alice" / "1001.mp4"
            self.assertTrue(dest.exists())
            self.assertEqual(summary["files"], [str(dest.resolve())])

    def test_run_batch_skip_existing(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            dest_dir = Path(tmpdir) / "alice"
            dest_dir.mkdir()
            dest = dest_dir / "1001.mp4"
            dest.write_bytes(b"existing")
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(
                        tmpdir,
                        template="{username}/{id}",
                        skip_existing=True,
                    ),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 0)
            self.assertEqual(summary["skipped"], 1)
            self.assertEqual(dest.read_bytes(), b"existing")

    def test_run_batch_parallel(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111", "https://x.com/bob/status/222"],
                    batch_args(tmpdir, template="{username}/{id}", jobs=2),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 2)
            self.assertTrue((Path(tmpdir) / "alice" / "1001.mp4").exists())
            self.assertTrue((Path(tmpdir) / "bob" / "2002.jpg").exists())

    def test_list_formats_json(self):
        client = FakeClient(self.make_payloads())
        args = SimpleNamespace(json=True, proxy=None, cookie=None)
        out = io.StringIO()
        with mock.patch.object(xtractor, "build_client", return_value=client), \
                redirect_stdout(out):
            rc = xtractor.list_formats(["https://x.com/alice/status/111"], args)
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data[0]["ok"])
        self.assertEqual(data[0]["videos"][0]["id"], "1001")
        self.assertEqual(data[0]["images"], [])


class NewFormatTests(unittest.TestCase):
    def test_video_formats_hls_fallback(self):
        formats = xtractor.video_formats(
            [
                {
                    "content_type": "application/x-mpegURL",
                    "url": "https://video.twimg.com/pl.m3u8",
                }
            ]
        )
        self.assertEqual(len(formats), 1)
        self.assertEqual(formats[0]["id"], "hls")
        self.assertTrue(formats[0]["hls"])

    def test_parse_size(self):
        self.assertEqual(xtractor.parse_size("500"), 500)
        self.assertEqual(xtractor.parse_size("500kb"), 500 * 1024)
        self.assertEqual(xtractor.parse_size("1.5MB"), int(1.5 * 1024 ** 2))
        self.assertEqual(xtractor.parse_size("2GB"), 2 * 1024 ** 3)
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.parse_size("huge")

    def test_parse_format(self):
        self.assertEqual(xtractor.parse_format("MKV"), "mkv")
        self.assertEqual(xtractor.parse_format(".jpeg"), "jpg")
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.parse_format("mpv")


class NewTemplateTests(unittest.TestCase):
    def test_validate_new_placeholders(self):
        self.assertEqual(
            xtractor.validate_template("{width}x{height}-{ext}-{type}"),
            "{width}x{height}-{ext}-{type}",
        )
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.validate_template("{nope}")

    def test_render_new_placeholders(self):
        rendered = xtractor.render_template(
            "{width}x{height}/{type}/{id}.{ext}",
            "alice",
            "1",
            "clip",
            "2020-01-02",
            width=1280,
            height=720,
            ext="mkv",
            media_type="video",
        )
        self.assertEqual(rendered, Path("1280x720/video/1.mkv"))


class TimelineParsingTests(unittest.TestCase):
    def test_extract_timeline_results_dedupes(self):
        first = with_rest_id(
            tweet_result(user="alice", text="one", media=[video_media(media_id="1001")]),
            "111",
        )
        second = with_rest_id(
            tweet_result(user="bob", text="two", media=[photo_media(media_id="2002")]),
            "222",
        )
        results = xtractor.extract_timeline_results(
            timeline_payload([first, second, first])
        )
        self.assertEqual([xtractor._result_key(result) for result in results], ["111", "222"])

    def test_extract_user_timeline_results_nested(self):
        result = with_rest_id(
            tweet_result(user="alice", text="one", media=[video_media(media_id="1001")]),
            "111",
        )
        payload_data = {
            "data": {
                "user_result_by_screen_name": {
                    "result": {
                        "profile_with_replies_timeline_v2": {
                            "timeline": {
                                "instructions": [
                                    {
                                        "entries": [
                                            {
                                                "content": {
                                                    "itemContent": {
                                                        "tweet_results": {
                                                            "result": result
                                                        }
                                                    }
                                                }
                                            }
                                        ]
                                    }
                                ]
                            }
                        }
                    }
                }
            }
        }
        results = xtractor.extract_timeline_results(payload_data)
        self.assertEqual([xtractor._result_key(item) for item in results], ["111"])

    def test_parse_timeline_tweets_skips_media_less(self):
        first = with_rest_id(
            tweet_result(user="alice", text="one", media=[video_media(media_id="1001")]),
            "111",
        )
        empty = with_rest_id(tweet_result(user="bob", text="nothing"), "222")
        tweets = xtractor.parse_timeline_tweets([first, empty], "111")
        self.assertEqual(len(tweets), 1)
        self.assertEqual(tweets[0]["screen_name"], "alice")
        self.assertEqual(tweets[0]["videos"][0]["id"], "1001")

    def test_fetch_thread_and_user_variables(self):
        result = with_rest_id(
            tweet_result(user="alice", text="one", media=[video_media(media_id="1001")]),
            "111",
        )
        payload_data = timeline_payload([result])
        client = xtractor.XClient()
        with mock.patch.object(client, "_graphql_get", return_value=payload_data) as get:
            results = client.fetch_thread("111")
        self.assertEqual(len(results), 1)
        variables = get.call_args[0][1]
        self.assertEqual(variables["focalTweetId"], "111")
        self.assertIs(variables[xtractor.RELAY_PROVIDED_VARS[0]], False)

        with mock.patch.object(client, "_graphql_get", return_value=payload_data) as get:
            results = client.fetch_user_tweets("@alice", limit=3)
        self.assertEqual(len(results), 1)
        variables = get.call_args[0][1]
        self.assertEqual(variables["screenName"], "alice")
        self.assertEqual(variables["count"], 3)


class CookieTests(unittest.TestCase):
    def test_load_cookie_file(self):
        now = int(time.time())
        lines = [
            f"#HttpOnly_.x.com\tTRUE\t/\tTRUE\t{now + 3600}\tauth_token\tabc",
            ".twitter.com\tTRUE\t/\tTRUE\t0\tct0\tcsrf",
            ".example.com\tTRUE\t/\tTRUE\t0\tfoo\tbar",
            f".x.com\tTRUE\t/\tTRUE\t{now - 10}\tstale\told",
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cookies.txt"
            path.write_text("\n".join(lines) + "\n")
            cookie = xtractor.load_cookie_file(path)
        self.assertEqual(cookie, "auth_token=abc; ct0=csrf")

    def test_cookies_from_browser_firefox(self):
        now = int(time.time())
        with tempfile.TemporaryDirectory() as tmpdir:
            db = Path(tmpdir) / "cookies.sqlite"
            conn = sqlite3.connect(str(db))
            conn.execute(
                "CREATE TABLE moz_cookies (host TEXT, name TEXT, value TEXT, expiry INTEGER)"
            )
            conn.executemany(
                "INSERT INTO moz_cookies VALUES (?, ?, ?, ?)",
                [
                    (".x.com", "auth_token", "abc", now + 3600),
                    (".twitter.com", "ct0", "csrf", 0),
                    (".example.com", "other", "no", 0),
                    ("notx.com", "auth_token", "evil", 0),
                    ("evil.twitter.com.attacker.com", "ct0", "evil", 0),
                    (".x.com", "stale", "old", now - 10),
                ],
            )
            conn.commit()
            conn.close()
            with mock.patch.object(xtractor, "_browser_db_paths", return_value=[db]):
                cookie = xtractor.cookies_from_browser("firefox")
        self.assertEqual(cookie, "auth_token=abc; ct0=csrf")

    def test_build_client_cookie_file_and_retries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "cookies.txt"
            path.write_text(
                f".x.com\tTRUE\t/\tTRUE\t{int(time.time()) + 3600}\tauth_token\tabc\n"
                ".x.com\tTRUE\t/\tTRUE\t0\tct0\tcsrf\n"
            )
            args = SimpleNamespace(
                proxy="http://127.0.0.1:9",
                cookie=None,
                cookie_file=path,
                cookies_from_browser=None,
                retries=2,
            )
            client = xtractor.build_client(args)
        self.assertTrue(client.authenticated)
        self.assertEqual(client.csrf_token, "csrf")
        self.assertEqual(client.max_retries, 2)


class DownloadBehaviourTests(unittest.TestCase):
    def test_rate_limit_delay(self):
        self.assertEqual(
            xtractor.rate_limit_delay({"x-rate-limit-reset": "1000"}, 0, now=905), 95
        )
        self.assertEqual(xtractor.rate_limit_delay({}, 0), 1)
        self.assertEqual(xtractor.rate_limit_delay({}, 1), 2)

    def test_client_retries_on_429(self):
        client = xtractor.XClient(max_retries=2)
        headers = email.message.Message()
        headers["x-rate-limit-reset"] = str(int(time.time()) + 2)
        error = xtractor.urllib.error.HTTPError(
            "https://example.com", 429, "Too Many Requests", headers, io.BytesIO(b"{}")
        )
        response = SimpleNamespace(headers={}, read=lambda: b"{}")
        client.opener = mock.Mock()
        client.opener.open = mock.Mock(side_effect=[error, response])
        with mock.patch.object(xtractor.time, "sleep") as sleep:
            result = client._open("https://example.com/test")
        self.assertIs(result, response)
        sleep.assert_called_once()

    def test_resume_partial_download(self):
        class FakeResponse:
            status = 206
            headers = {"Content-Length": "3", "Content-Range": "bytes 3-5/6"}

            def __init__(self):
                self._chunks = [b"def"]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                return self._chunks.pop(0) if self._chunks else b""

        class FakeOpener:
            def __init__(self):
                self.requests = []

            def open(self, request, timeout=30):
                self.requests.append(request)
                return FakeResponse()

        opener = FakeOpener()
        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "clip.mp4"
            part = dest.with_name(dest.name + ".part")
            part.write_bytes(b"abc")
            with mock.patch.object(
                xtractor.urllib.request, "build_opener", return_value=opener
            ):
                status = xtractor.download_to(
                    "https://video.twimg.com/clip.mp4", dest, "clip", show_progress=False
                )
            self.assertIsNone(status)
            self.assertEqual(dest.read_bytes(), b"abcdef")
            self.assertFalse(part.exists())
            self.assertEqual(opener.requests[0].get_header("Range"), "bytes=3-")

    def test_min_size_filter(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Length": "5"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                return b"12345"

        class FakeOpener:
            def open(self, request, timeout=30):
                return FakeResponse()

        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "small.jpg"
            with mock.patch.object(
                xtractor.urllib.request, "build_opener", return_value=FakeOpener()
            ):
                status = xtractor.download_to(
                    "https://pbs.twimg.com/small.jpg",
                    dest,
                    "small",
                    show_progress=False,
                    min_size=10,
                )
            self.assertEqual(status, "filtered")
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_name(dest.name + ".part").exists())


class FakeThreadClient(FakeClient):
    def __init__(self, results):
        super().__init__({})
        self.results = results
        self.thread_id = None

    def fetch_thread(self, tweet_id):
        self.thread_id = tweet_id
        return self.results


class FakeUserClient(FakeClient):
    def __init__(self, results):
        super().__init__({})
        self.results = results
        self.calls = []

    def fetch_user_tweets(self, username, limit=20):
        self.calls.append((username, limit))
        return self.results


class ExpandedBatchTests(unittest.TestCase):
    def make_payloads(self):
        return {
            "111": payload(
                tweet_result(
                    user="alice",
                    text="first",
                    media=[video_media(media_id="1001")],
                )
            ),
            "222": payload(
                tweet_result(
                    user="bob",
                    text="second",
                    media=[photo_media(media_id="2002")],
                )
            ),
        }

    def fake_download(self, url, dest, label, proxy=None, show_progress=True, quiet=False):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(b"data")

    def test_dry_run_json_plans_without_download(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to") as download, \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}/{id}", dry_run=True),
                )
            download.assert_not_called()
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertTrue(summary["dry_run"])
            self.assertEqual(summary["planned"], 1)
            dest = Path(tmpdir) / "alice" / "1001.mp4"
            self.assertEqual(summary["planned_files"], [str(dest.resolve())])
            self.assertFalse(dest.exists())

    def test_manifest_writes_json_lines(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = Path(tmpdir) / "history.jsonl"
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(
                        tmpdir,
                        template="{username}/{id}",
                        manifest=manifest,
                    ),
                )
            self.assertEqual(rc, 0)
            entries = [json.loads(line) for line in manifest.read_text().splitlines()]
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertEqual(entry["status"], "downloaded")
            self.assertEqual(entry["media_id"], "1001")
            self.assertEqual(entry["size"], 4)
            self.assertTrue(entry["dest"].endswith("1001.mp4"))

    def test_manifest_not_written_in_dry_run(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = Path(tmpdir) / "history.jsonl"
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, dry_run=True, manifest=manifest),
                )
            self.assertEqual(rc, 0)
            self.assertFalse(manifest.exists())

    def test_videos_only_and_images_only_filters(self):
        client = FakeClient(self.make_payloads())
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111", "https://x.com/bob/status/222"],
                    batch_args(tmpdir, template="{username}/{id}", videos_only=True),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 1)
            self.assertTrue((Path(tmpdir) / "alice" / "1001.mp4").exists())
            self.assertFalse((Path(tmpdir) / "bob" / "2002.jpg").exists())

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111", "https://x.com/bob/status/222"],
                    batch_args(tmpdir, template="{username}/{id}", images_only=True),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 1)
            self.assertFalse((Path(tmpdir) / "alice" / "1001.mp4").exists())
            self.assertTrue((Path(tmpdir) / "bob" / "2002.jpg").exists())

    def test_min_size_filtered_summary(self):
        client = FakeClient(self.make_payloads())

        def filtered_download(url, dest, label, proxy=None, show_progress=True, quiet=False, min_size=None):
            self.assertEqual(min_size, 1024)
            return "filtered"

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=filtered_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}/{id}", min_size=1024),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["filtered"], 1)
            self.assertEqual(summary["downloaded"], 0)
            self.assertEqual(len(summary["filtered_files"]), 1)

    def test_dedupe_media_ids_across_urls(self):
        result = tweet_result(
            user="alice", text="same", media=[video_media(media_id="1001")]
        )
        client = FakeClient({"111": payload(result), "222": payload(result)})
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111", "https://x.com/alice/status/222"],
                    batch_args(tmpdir, template="{username}/{id}"),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 1)
            self.assertEqual(summary["duplicates_skipped"], 1)

    def test_video_conversion_and_template_placeholders(self):
        client = FakeClient(self.make_payloads())
        conversions = []

        def fake_convert(src, dest, target):
            conversions.append((Path(src).suffix, Path(dest).suffix, target))
            Path(dest).write_bytes(b"converted")

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    mock.patch.object(xtractor, "convert_media", side_effect=fake_convert), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(
                        tmpdir,
                        template="{username}/{id}-{ext}-{type}-{width}x{height}",
                        format="mkv",
                    ),
                )
            self.assertEqual(rc, 0)
            dest = Path(tmpdir) / "alice" / "1001-mkv-video-1280x720.mkv"
            self.assertTrue(dest.exists())
            self.assertEqual(conversions, [(".mp4", ".mkv", "mkv")])

    def test_image_format_conversion_leaves_video_alone(self):
        client = FakeClient(self.make_payloads())
        conversions = []

        def fake_convert(src, dest, target):
            conversions.append((Path(src).suffix, Path(dest).suffix, target))
            Path(dest).write_bytes(b"converted")

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    mock.patch.object(xtractor, "convert_media", side_effect=fake_convert), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111", "https://x.com/bob/status/222"],
                    batch_args(tmpdir, template="{username}/{id}", format="png"),
                )
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmpdir) / "alice" / "1001.mp4").exists())
            self.assertTrue((Path(tmpdir) / "bob" / "2002.png").exists())
            self.assertEqual(conversions, [(".jpg", ".png", "png")])

    def test_format_mp3_audio_only(self):
        client = FakeClient(self.make_payloads())
        conversions = []

        def fake_convert(src, dest, target):
            conversions.append(target)
            Path(dest).write_bytes(b"audio")

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    mock.patch.object(xtractor, "convert_media", side_effect=fake_convert), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}/{id}-{ext}", format="mp3"),
                )
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmpdir) / "alice" / "1001-mp3.mp3").exists())
            self.assertEqual(conversions, ["mp3"])

    def test_hls_fallback_download(self):
        hls_media = {
            "id_str": "999",
            "type": "video",
            "video_info": {
                "variants": [
                    {
                        "content_type": "application/x-mpegURL",
                        "url": "https://video.twimg.com/pl.m3u8",
                    }
                ]
            },
        }
        result = tweet_result(user="alice", text="hls", media=[hls_media])
        client = FakeClient({"111": payload(result)})

        def fake_hls(url, dest, label, proxy=None, show_progress=True, quiet=False, min_size=None):
            Path(dest).write_bytes(b"hls-data")

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_hls", side_effect=fake_hls), \
                    mock.patch.object(xtractor, "download_to") as download, \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}/{id}"),
                )
            download.assert_not_called()
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmpdir) / "alice" / "999.mp4").exists())

    def test_thread_batch(self):
        first = with_rest_id(
            tweet_result(user="alice", text="one", media=[video_media(media_id="1001")]),
            "111",
        )
        second = with_rest_id(
            tweet_result(user="bob", text="two", media=[photo_media(media_id="2002")]),
            "222",
        )
        client = FakeThreadClient([first, second])
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}/{id}", thread=True),
                )
            self.assertEqual(rc, 0)
            self.assertEqual(client.thread_id, "111")
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 2)
            self.assertTrue((Path(tmpdir) / "alice" / "1001.mp4").exists())
            self.assertTrue((Path(tmpdir) / "bob" / "2002.jpg").exists())

    def test_user_batch(self):
        first = with_rest_id(
            tweet_result(user="alice", text="one", media=[video_media(media_id="1001")]),
            "111",
        )
        second = with_rest_id(
            tweet_result(user="alice", text="two", media=[photo_media(media_id="2002")]),
            "222",
        )
        client = FakeUserClient([first, second])
        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=self.fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    [],
                    batch_args(tmpdir, template="{username}/{id}", limit=5),
                    users=["alice"],
                )
            self.assertEqual(rc, 0)
            self.assertEqual(client.calls, [("alice", 5)])
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 2)


class CliTests(unittest.TestCase):
    def test_main_input_file_and_dry_run(self):
        result = tweet_result(
            user="alice", text="one", media=[video_media(media_id="1001")]
        )
        client = FakeClient({"111": payload(result)})
        with tempfile.TemporaryDirectory() as tmpdir:
            input_file = Path(tmpdir) / "urls.txt"
            input_file.write_text("https://x.com/alice/status/111\n")
            output = Path(tmpdir) / "out"
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to") as download, \
                    redirect_stdout(out):
                rc = xtractor.main(
                    ["-i", str(input_file), "--dry-run", "--json", "-o", str(output)]
                )
            download.assert_not_called()
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["planned"], 1)

    def test_read_input_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "links.txt"
            path.write_text("https://x.com/alice/status/1\n")
            self.assertEqual(xtractor.read_input_files([path]), ["https://x.com/alice/status/1\n"])

    def test_pyproject_version_matches(self):
        text = (
            Path(__file__).resolve().parent.parent / "pyproject.toml"
        ).read_text()
        self.assertIn(f'version = "{xtractor.__version__}"', text)


def interactive_args(tmpdir):
    values = dict(xtractor.SETTING_DEFAULTS)
    values["output"] = Path(tmpdir)
    return SimpleNamespace(**values)


class InteractiveMenuTests(unittest.TestCase):
    def run_menu(self, args, inputs):
        out = io.StringIO()
        with mock.patch("builtins.input", side_effect=inputs), redirect_stdout(out):
            rc = xtractor.interactive_loop(args)
        return rc, out.getvalue()

    def test_menu_quit_shows_all_options(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            args = interactive_args(tmpdir)
            rc, output = self.run_menu(args, ["8"])
        self.assertEqual(rc, 0)
        self.assertIn("Extractor offline.", output)
        for label in (
            "Download a single URL",
            "Download multiple links",
            "Download a user's recent posts",
            "Download a whole thread",
            "List available formats",
            "Download links from a file",
            "Settings",
            "Quit",
        ):
            self.assertIn(label, output)
        self.assertIn("active:", output)

    def test_menu_single_url_and_thread_actions(self):
        url = "https://x.com/alice/status/111"
        with tempfile.TemporaryDirectory() as tmpdir:
            args = interactive_args(tmpdir)
            with mock.patch.object(xtractor, "run_batch", return_value=0) as run:
                out = io.StringIO()
                with mock.patch("builtins.input", side_effect=["1", url, "8"]), redirect_stdout(out):
                    rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertEqual(run.call_args.args[0], [url])
            self.assertIs(run.call_args.args[1], args)

            seen_thread = []
            def thread_run(urls, run_args, users=None):
                seen_thread.append(run_args.thread)
                return 0

            with mock.patch.object(xtractor, "run_batch", side_effect=thread_run):
                out = io.StringIO()
                with mock.patch("builtins.input", side_effect=["4", url, "8"]), redirect_stdout(out):
                    rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertEqual(seen_thread, [True])
            self.assertFalse(args.thread)

    def test_menu_user_list_formats_and_file_actions(self):
        url = "https://x.com/alice/status/111"
        with tempfile.TemporaryDirectory() as tmpdir:
            args = interactive_args(tmpdir)
            path = Path(tmpdir) / "links.txt"
            path.write_text(url + "\n")
            with mock.patch.object(xtractor, "run_batch", return_value=0) as run:
                out = io.StringIO()
                with mock.patch("builtins.input", side_effect=["3", "@alice", "8"]), redirect_stdout(out):
                    rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertEqual(run.call_args.args[0], [])
            self.assertEqual(run.call_args.kwargs, {"users": ["alice"]})

            with mock.patch.object(xtractor, "list_formats", return_value=0) as listing:
                out = io.StringIO()
                with mock.patch("builtins.input", side_effect=["5", url, "8"]), redirect_stdout(out):
                    rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertEqual(listing.call_args.args[0], [url])

            with mock.patch.object(xtractor, "run_batch", return_value=0) as run:
                out = io.StringIO()
                with mock.patch("builtins.input", side_effect=["6", str(path), "8"]), redirect_stdout(out):
                    rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertEqual(run.call_args.args[0], [url])

    def test_menu_settings_updates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            args = interactive_args(tmpdir)
            manifest = Path(tmpdir) / "history.jsonl"
            inputs = [
                "7",
                "3", "mkv",
                "2", "720p",
                "5", "2",
                "6", "500KB",
                "8",
                "9",
                "10", "2",
                "11", "none",
                "13", str(manifest),
                "14",
                "15", "5",
                "16", "7",
                "18",
                "8",
            ]
            out = io.StringIO()
            with mock.patch("builtins.input", side_effect=inputs), redirect_stdout(out):
                rc = xtractor.interactive_loop(args)
        self.assertEqual(rc, 0)
        self.assertEqual(args.format, "mkv")
        self.assertEqual(args.quality, 720)
        self.assertTrue(args.videos_only)
        self.assertFalse(args.images_only)
        self.assertEqual(args.min_size, 500 * 1024)
        self.assertTrue(args.skip_existing)
        self.assertTrue(args.dry_run)
        self.assertEqual(args.jobs, 2)
        self.assertIsNone(args.proxy)
        self.assertEqual(args.manifest, manifest)
        self.assertTrue(args.json)
        self.assertEqual(args.retries, 5)
        self.assertEqual(args.limit, 7)

    def test_menu_cookie_file_and_reset(self):
        now = int(time.time())
        with tempfile.TemporaryDirectory() as tmpdir:
            args = interactive_args(tmpdir)
            cookie_file = Path(tmpdir) / "cookies.txt"
            cookie_file.write_text(
                f".x.com\tTRUE\t/\tTRUE\t{now + 3600}\tauth_token\tabc\n"
                ".x.com\tTRUE\t/\tTRUE\t0\tct0\tcsrf\n"
            )
            inputs = [
                "7",
                "12", "2", str(cookie_file), "5",
                "18",
                "8",
            ]
            out = io.StringIO()
            with mock.patch("builtins.input", side_effect=inputs), redirect_stdout(out):
                rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertEqual(args.cookie_file, cookie_file)
            self.assertIsNone(args.cookie)

            inputs = [
                "7",
                "3", "webm",
                "2", "1080p",
                "17",
                "18",
                "8",
            ]
            out = io.StringIO()
            with mock.patch("builtins.input", side_effect=inputs), redirect_stdout(out):
                rc = xtractor.interactive_loop(args)
            self.assertEqual(rc, 0)
            self.assertIsNone(args.format)
            self.assertIsNone(args.quality)

    def test_menu_audio_only_conflicts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            args = interactive_args(tmpdir)
            inputs = [
                "7",
                "4",           # audio only on
                "5", "3",      # images only -> disables audio
                "4",           # audio on again
                "3", "png",    # image format disables audio
                "18",
                "8",
            ]
            out = io.StringIO()
            with mock.patch("builtins.input", side_effect=inputs), redirect_stdout(out):
                rc = xtractor.interactive_loop(args)
        self.assertEqual(rc, 0)
        self.assertFalse(args.audio_only)
        self.assertEqual(args.format, "png")
        self.assertFalse(args.images_only)


class HardeningTests(unittest.TestCase):
    def test_media_url_allowlist(self):
        for url in (
            "https://video.twimg.com/v.mp4",
            "https://pbs.twimg.com/media/a.jpg",
            "https://x.com/i/api/foo",
            "https://twitter.com/foo",
        ):
            self.assertTrue(xtractor._is_allowed_media_url(url), url)
        for url in (
            "http://video.twimg.com/v.mp4",
            "https://example.com/v.mp4",
            "https://evil-twimg.com/v.mp4",
            "file:///etc/passwd",
            "https://user:pass@video.twimg.com/v.mp4",
            "not a url",
            None,
        ):
            self.assertFalse(xtractor._is_allowed_media_url(url), url)

    def test_video_formats_skips_disallowed_urls(self):
        formats = xtractor.video_formats(
            [
                {"content_type": "video/mp4", "url": "file:///etc/passwd", "bitrate": 1},
                {
                    "content_type": "video/mp4",
                    "url": "https://evil.example/640x360/a.mp4",
                    "bitrate": 1,
                },
                {
                    "content_type": "video/mp4",
                    "url": "https://video.twimg.com/640x360/ok.mp4",
                    "bitrate": 1,
                },
            ]
        )
        self.assertEqual(
            [fmt["url"] for fmt in formats],
            ["https://video.twimg.com/640x360/ok.mp4"],
        )

    def test_photo_with_disallowed_url_is_skipped(self):
        result = tweet_result(
            media=[
                photo_media(url="https://evil.example/p.jpg"),
                photo_media(media_id="889", url="https://pbs.twimg.com/media/B.jpg"),
            ]
        )
        tweet = xtractor.parse_tweet_payload(payload(result), "111")
        self.assertEqual([image["id"] for image in tweet["images"]], ["889"])

    def test_download_and_hls_reject_disallowed_urls(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.object(xtractor.urllib.request, "build_opener") as opener:
                with self.assertRaises(xtractor.XError):
                    xtractor.download_to(
                        "file:///etc/passwd",
                        Path(tmpdir) / "x.mp4",
                        "x",
                        show_progress=False,
                    )
                opener.assert_not_called()
            with self.assertRaises(xtractor.XError):
                xtractor.download_hls(
                    "https://evil.example/pl.m3u8",
                    Path(tmpdir) / "x.mp4",
                    "x",
                    show_progress=False,
                )

    def test_redirect_guard_blocks_and_strips_auth(self):
        handler = xtractor._RedirectGuard(
            xtractor.X_ALLOWED_DOMAINS, strip_sensitive=True
        )
        request = xtractor.urllib.request.Request(
            "https://api.x.com/1.1/foo", headers={"Cookie": "auth=secret"}
        )
        headers = email.message.Message()
        with self.assertRaises(xtractor.urllib.error.URLError):
            handler.redirect_request(
                request, None, 302, "Found", headers, "https://evil.example/steal"
            )
        with self.assertRaises(xtractor.urllib.error.URLError):
            handler.redirect_request(
                request, None, 302, "Found", headers, "http://api.x.com/insecure"
            )
        cross_host = handler.redirect_request(
            request, None, 302, "Found", headers, "https://x.com/other"
        )
        self.assertIsNotNone(cross_host)
        self.assertIsNone(cross_host.get_header("Cookie"))
        same_host = handler.redirect_request(
            request, None, 302, "Found", headers, "https://api.x.com/same"
        )
        self.assertEqual(same_host.get_header("Cookie"), "auth=secret")

    def test_read_json_rejects_bad_payloads(self):
        client = xtractor.XClient()
        cases = [
            SimpleNamespace(headers={}, read=lambda: b"not-json"),
            SimpleNamespace(
                headers={"Content-Encoding": "gzip"}, read=lambda: b"not-gzip"
            ),
            SimpleNamespace(headers={}, read=lambda: b"[1, 2]"),
        ]
        for response in cases:
            with self.assertRaises(xtractor.XError):
                client._read_json(response)

    def test_cookie_control_characters_rejected(self):
        with self.assertRaises(xtractor.XError):
            xtractor.XClient(cookie="auth_token=abc\nX-Evil: 1")

    def test_validate_template_rejects_attribute_and_index_access(self):
        self.assertEqual(xtractor.validate_template("{id:>10}"), "{id:>10}")
        for template in (
            "{username.__class__}",
            "{id[0]}",
            "{username:>{id.__class__}}",
        ):
            with self.assertRaises(argparse.ArgumentTypeError, msg=template):
                xtractor.validate_template(template)

    def test_clean_title_strips_terminal_controls(self):
        title = xtractor.clean_title("hi\x1b[31mred\x1b[0m\u202e")
        self.assertNotIn("\x1b", title)
        self.assertNotIn("\u202e", title)

    def test_parse_size_overflow(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            xtractor.parse_size("9" * 400 + "GB")

    def test_extract_timeline_results_handles_deep_nesting(self):
        node = {
            "tweet_results": {
                "result": with_rest_id(
                    tweet_result(media=[video_media(media_id="1001")]), "111"
                )
            }
        }
        for _ in range(3000):
            node = {"child": node}
        results = xtractor.extract_timeline_results(node)
        self.assertEqual(len(results), 1)

    def test_malformed_payload_fields_are_tolerated(self):
        result = tweet_result(
            media=[
                {
                    "type": "video",
                    "id_str": "1",
                    "video_info": {
                        "variants": [
                            {
                                "content_type": "video/mp4",
                                "url": "https://video.twimg.com/640x360/a.mp4",
                                "bitrate": "abc",
                            }
                        ]
                    },
                },
                {
                    "type": "photo",
                    "id_str": "2",
                    "media_url_https": "https://pbs.twimg.com/a.jpg",
                    "sizes": "oops",
                },
            ],
            created_at=123,
        )
        tweet = xtractor.parse_tweet_payload(payload(result), "111")
        self.assertEqual(tweet["date"], "")
        self.assertEqual(tweet["videos"][0]["formats"][0]["bitrate"], 0)
        self.assertEqual(
            (tweet["images"][0]["width"], tweet["images"][0]["height"]), (0, 0)
        )

        with self.assertRaises(xtractor.XError):
            xtractor.parse_tweet_payload(payload({"__typename": "Tweet"}), "1")
        with self.assertRaises(xtractor.XError):
            xtractor.parse_tweet_payload({"data": []}, "1")
        with self.assertRaises(xtractor.XError):
            xtractor.parse_tweet_payload([], "1")
        bad_entities = tweet_result(media=[video_media()])
        bad_entities["legacy"]["extended_entities"]["media"] = "oops"
        bad_entities["legacy"]["entities"]["media"] = "oops"
        with self.assertRaisesRegex(xtractor.XError, "no video or image"):
            xtractor.parse_tweet_payload(payload(bad_entities), "1")

    def test_resume_offset_mismatch_restarts_download(self):
        class Response:
            def __init__(self, status, headers, chunks):
                self.status = status
                self.headers = headers
                self._chunks = list(chunks)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                return self._chunks.pop(0) if self._chunks else b""

        responses = [
            Response(
                206, {"Content-Length": "0", "Content-Range": "bytes 0-2/5"}, []
            ),
            Response(200, {"Content-Length": "3"}, [b"xyz"]),
        ]

        class Opener:
            def open(self, request, timeout=30):
                return responses.pop(0)

        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "clip.mp4"
            part = dest.with_name(dest.name + ".part")
            part.write_bytes(b"abc")
            with mock.patch.object(
                xtractor.urllib.request, "build_opener", return_value=Opener()
            ), mock.patch.object(xtractor.time, "sleep"):
                status = xtractor.download_to(
                    "https://video.twimg.com/clip.mp4",
                    dest,
                    "clip",
                    show_progress=False,
                    quiet=True,
                )
            self.assertIsNone(status)
            self.assertEqual(dest.read_bytes(), b"xyz")

    def test_hls_uses_protocol_whitelist_and_nostdin(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "clip.mp4"
            captured = []

            def fake_run(command, env=None):
                captured.append(command)
                Path(command[-1]).write_bytes(b"data")

            with mock.patch.object(xtractor, "_ffmpeg_path", return_value="ffmpeg"), \
                    mock.patch.object(xtractor, "_run_ffmpeg", side_effect=fake_run):
                status = xtractor.download_hls(
                    "https://video.twimg.com/pl.m3u8",
                    dest,
                    "clip",
                    show_progress=False,
                )
            self.assertIsNone(status)
            self.assertEqual(dest.read_bytes(), b"data")
            command = captured[0]
            self.assertIn("-nostdin", command)
            whitelist = command[command.index("-protocol_whitelist") + 1]
            self.assertNotIn("file", whitelist.split(","))

            with mock.patch.object(xtractor, "_ffmpeg_path", return_value="ffmpeg"), \
                    mock.patch.object(xtractor, "_run_ffmpeg") as run:
                xtractor.convert_to_mp3(Path(tmpdir) / "src.mp4", Path(tmpdir) / "out.mp3")
            self.assertIn("-nostdin", run.call_args.args[0])

    def test_colliding_template_destinations_are_disambiguated(self):
        result = tweet_result(
            user="alice",
            text="two photos",
            media=[
                photo_media(media_id="888"),
                photo_media(media_id="889", url="https://pbs.twimg.com/media/B.jpg"),
            ],
        )
        client = FakeClient({"111": payload(result)})

        def fake_download(url, dest, label, proxy=None, show_progress=True, quiet=False):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"data")

        with tempfile.TemporaryDirectory() as tmpdir:
            out = io.StringIO()
            with mock.patch.object(xtractor, "build_client", return_value=client), \
                    mock.patch.object(xtractor, "download_to", side_effect=fake_download), \
                    redirect_stdout(out):
                rc = xtractor.run_batch(
                    ["https://x.com/alice/status/111"],
                    batch_args(tmpdir, template="{username}"),
                )
            self.assertEqual(rc, 0)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["downloaded"], 2)
            self.assertTrue((Path(tmpdir) / "alice.jpg").exists())
            self.assertTrue((Path(tmpdir) / "alice [889].jpg").exists())


if __name__ == "__main__":
    unittest.main()
