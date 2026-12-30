#!/usr/bin/env python3
"""Unit tests for x-tractor."""

import argparse
import io
import json
import sys
import tempfile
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
            {"content_type": "video/mp4", "url": "https://v/320x180/a.mp4", "bitrate": 500000},
            {"content_type": "video/mp4", "url": "https://v/1280x720/b.mp4", "bitrate": 2000000},
            {"content_type": "application/x-mpegURL", "url": "https://v/playlist.m3u8"},
            {"content_type": "video/mp4", "url": "https://v/640x360/c.mp4", "bitrate": 900000},
        ]
        formats = xtractor.video_formats(variants)
        self.assertEqual([f["height"] for f in formats], [180, 360, 720])
        self.assertEqual(formats[-1]["id"], "http-2000")

    def test_pick_format_quality_cap_and_fallback(self):
        formats = xtractor.video_formats(
            [
                {"content_type": "video/mp4", "url": "https://v/1280x720/a.mp4", "bitrate": 1},
                {"content_type": "video/mp4", "url": "https://v/640x360/b.mp4", "bitrate": 1},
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


if __name__ == "__main__":
    unittest.main()
