import json
import unittest
from pathlib import Path

from antigravity_update import sources

FIXTURES = Path(__file__).parent / "fixtures"


def feed_json() -> str:
    return (FIXTURES / "ide_feed_200.json").read_text()


def page_html() -> str:
    return (FIXTURES / "download_page.html").read_text()


class IdeFeedParseTest(unittest.TestCase):
    def test_204_means_current(self):
        self.assertIsNone(sources.parse_ide_feed(204, ""))

    def test_empty_body_means_current(self):
        self.assertIsNone(sources.parse_ide_feed(200, "  \n"))

    def test_200_parses(self):
        latest = sources.parse_ide_feed(200, feed_json())
        self.assertIsNotNone(latest)
        self.assertEqual(latest.product, "ide")
        self.assertEqual(latest.version, "1.108.0")
        self.assertEqual(latest.commit, "9" * 40)
        self.assertEqual(latest.sha256, "f0193df2558e35ff98fafe829a5c318a1ae0957942343597eb9f97098e276b23")
        self.assertEqual(latest.build, "2.10.0-4671306730438656")
        self.assertTrue(latest.url.endswith("linux-x64/Antigravity IDE.tar.gz"))

    def test_500_raises(self):
        with self.assertRaises(sources.SourceError):
            sources.parse_ide_feed(500, "boom")

    def test_missing_url_raises(self):
        with self.assertRaises(sources.SourceError):
            sources.parse_ide_feed(200, json.dumps({"productVersion": "1.0.0"}))


class FeedUrlTest(unittest.TestCase):
    def test_stable_for_same_host(self):
        first = sources.ide_feed_url("abc", host="laptop")
        second = sources.ide_feed_url("abc", host="laptop")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("https://"))
        self.assertIn("/linux-x64/stable/abc/", first)
        self.assertEqual(len(first.rsplit("/", 1)[-1]), 64)

    def test_host_changes_digest_only(self):
        one = sources.ide_feed_url("abc", host="laptop")
        two = sources.ide_feed_url("abc", host="desktop")
        self.assertEqual(one.rsplit("/", 1)[0], two.rsplit("/", 1)[0])
        self.assertNotEqual(one.rsplit("/", 1)[-1], two.rsplit("/", 1)[-1])


class DownloadPageParseTest(unittest.TestCase):
    def test_both_products(self):
        found = sources.parse_download_page(page_html())
        self.assertEqual(set(found), {"app", "ide"})
        self.assertEqual(found["app"].version, "2.36.0")
        self.assertEqual(found["app"].build, "2.36.0-5596661662220288")
        self.assertTrue(found["app"].url.endswith("/linux-x64/Antigravity.tar.gz"))
        self.assertEqual(found["ide"].version, "2.8.0")
        self.assertIn("%20IDE.tar.gz", found["ide"].url)
        self.assertIn("linux-x64", found["ide"].url)

    def test_ignores_other_platforms(self):
        found = sources.parse_download_page(page_html())
        self.assertNotIn("linux-arm", found["app"].url)
        self.assertNotIn("darwin", found["ide"].url)

    def test_no_links_raises(self):
        with self.assertRaises(sources.SourceError):
            sources.parse_download_page("<html>nothing here</html>")


class FetchTest(unittest.TestCase):
    def test_fetch_ide_latest_uses_commit_url(self):
        seen = {}

        def fake_get(url, **kwargs):
            seen["url"] = url
            return 204, ""

        self.assertIsNone(sources.fetch_ide_latest("deadbeef", get=fake_get, host="h"))
        self.assertIn("/linux-x64/stable/deadbeef/", seen["url"])

    def test_fetch_download_page_propagates_status(self):
        with self.assertRaises(sources.SourceError):
            sources.fetch_download_page(get=lambda url, **kw: (503, ""))


if __name__ == "__main__":
    unittest.main()
