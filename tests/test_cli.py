import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from antigravity_update import cli, paths, sources, update
from tests import helpers

FIXTURES = Path(__file__).parent / "fixtures"


def fake_get_factory(feed_status=204, feed_body="", page_body=None):
    def fake_get(url, **kwargs):
        if "/api/update/" in url:
            return feed_status, feed_body
        return 200, page_body if page_body is not None else (FIXTURES / "download_page.html").read_text()

    return fake_get


def plan(state, product="app", installed="2.36.0", latest="2.37.0"):
    inst = paths.Installed(product, Path("/tmp/x"), installed) if installed else None
    latest_obj = sources.Latest(product, latest, "https://example.invalid/x.tar.gz") if latest else None
    return update.Plan(product, inst, latest_obj, state)


class ExitCodeTest(unittest.TestCase):
    def test_all_current(self):
        self.assertEqual(cli._exit_code([plan(update.UP_TO_DATE)]), cli.EXIT_OK)

    def test_update_wins_over_problem(self):
        self.assertEqual(cli._exit_code([plan(update.UNKNOWN), plan(update.UPDATE_AVAILABLE)]), cli.EXIT_UPDATE)

    def test_problem(self):
        self.assertEqual(cli._exit_code([plan(update.NOT_INSTALLED, installed=None)]), cli.EXIT_PROBLEM)


class NotificationTest(unittest.TestCase):
    def test_lists_behind_products(self):
        title, body = cli._notification([plan(update.UPDATE_AVAILABLE, "ide", "1.107.0", "1.108.0"), plan(update.UP_TO_DATE)])
        self.assertEqual(title, "Antigravity update available")
        self.assertIn("Antigravity IDE: 1.107.0 -> 1.108.0", body)
        self.assertNotIn("Antigravity:", body)

    def test_not_installed_mentioned(self):
        title, body = cli._notification([plan(update.NOT_INSTALLED, installed=None)])
        self.assertIn("not installed", body)
        self.assertEqual(title, "Antigravity check needs attention")


class TableTest(unittest.TestCase):
    def test_renders_rows(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            cli._print_table(
                [
                    update.Plan(
                        "ide",
                        paths.Installed("ide", Path("/tmp/i"), "1.107.0", ide_version="2.9.0", commit="021820754b38"),
                        sources.Latest("ide", "1.107.0", "u", build="2.9.0-1"),
                        update.UP_TO_DATE,
                    ),
                    plan(update.UPDATE_AVAILABLE),
                ]
            )
        text = buffer.getvalue()
        self.assertIn("PRODUCT", text)
        self.assertIn("Antigravity IDE", text)
        self.assertIn("0218207", text)
        self.assertIn("update available", text)


class ParserTest(unittest.TestCase):
    def test_products_default_to_both(self):
        args = cli.build_parser().parse_args(["check"])
        self.assertEqual(args.products, [])
        self.assertEqual(cli.selected(args), cli.PRODUCTS)
        self.assertFalse(args.notify)

    def test_explicit_product(self):
        args = cli.build_parser().parse_args(["update", "app", "--yes"])
        self.assertEqual(list(args.products), ["app"])
        self.assertEqual(cli.selected(args), ("app",))
        self.assertTrue(args.yes)

    def test_unknown_product_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as exit_info:
                cli.build_parser().parse_args(["check", "widget"])
        self.assertEqual(exit_info.exception.code, 2)

    def test_both_products_accepted(self):
        args = cli.build_parser().parse_args(["check", "ide", "app"])
        self.assertEqual(cli.selected(args), ("ide", "app"))

    def test_notify_test_defaults(self):
        args = cli.build_parser().parse_args(["notify-test"])
        self.assertEqual(args.func, cli.cmd_notify_test)
        self.assertEqual(args.timeout_ms, 20000)

    def test_version_flag_works_after_the_subcommand(self):
        # The bin/ wrappers prepend the subcommand, so this is the real shape.
        for argv in (["--version"], ["check", "--version"], ["update", "--version"], ["notify-test", "--version"]):
            with self.subTest(argv=argv), contextlib.redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(SystemExit) as exit_info:
                    cli.main(argv)
                self.assertEqual(exit_info.exception.code, 0)
                self.assertIn("antigravity-updater", out.getvalue())


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ide = helpers.make_install(root / "Antigravity IDE", "ide", version="1.107.0", commit="abc", ide_version="2.9.0")
        self.app = helpers.make_install(root / "Antigravity-x64", "app", version="2.36.0")
        self.env = mock.patch.dict(os.environ, {"ANTIGRAVITY_IDE_DIR": str(self.ide), "ANTIGRAVITY_APP_DIR": str(self.app)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_current_when_feed_says_204(self):
        plans = cli.collect(("ide", "app"), get=fake_get_factory(204, ""))
        self.assertEqual([p.state for p in plans], [update.UP_TO_DATE, update.UP_TO_DATE])

    def test_ide_update_from_feed(self):
        body = json.loads((FIXTURES / "ide_feed_200.json").read_text())
        body["productVersion"] = "1.108.0"
        body["version"] = "d" * 40
        plans = cli.collect(("ide",), get=fake_get_factory(200, json.dumps(body)))
        self.assertEqual(plans[0].state, update.UPDATE_AVAILABLE)
        self.assertEqual(plans[0].latest.version, "1.108.0")

    def test_app_update_from_page(self):
        page = (FIXTURES / "download_page.html").read_text().replace("2.36.0-5596661662220288", "2.99.0-5596661662220288")
        plans = cli.collect(("app",), get=fake_get_factory(204, "", page))
        self.assertEqual(plans[0].state, update.UPDATE_AVAILABLE)

    def test_missing_install_reported(self):
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_APP_DIR": str(Path(self.tmp.name) / "nope")}):
            plans = cli.collect(("app",), get=fake_get_factory(204, ""))
        self.assertEqual(plans[0].state, update.NOT_INSTALLED)
        self.assertIsNotNone(plans[0].latest)

    def test_broken_source_becomes_unknown(self):
        def explode(url, **kwargs):
            raise sources.SourceError("boom")

        plans = cli.collect(("ide",), get=explode)
        self.assertEqual(plans[0].state, update.UNKNOWN)
        self.assertIn("boom", plans[0].detail)

    def test_ide_without_commit_is_unknown_not_page_compared(self):
        helpers.make_install(Path(self.tmp.name) / "no-commit", "ide", version="1.107.0", commit="")
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_IDE_DIR": str(Path(self.tmp.name) / "no-commit")}):
            plans = cli.collect(("ide",), get=fake_get_factory(204, ""))
        self.assertEqual(plans[0].state, update.UNKNOWN)


class MainTest(unittest.TestCase):
    def test_check_default_passes_both_products(self):
        # Regression: argparse validated the default list on 3.13 and crashed.
        seen = {}

        def fake_collect(products, get=sources.http_get):
            seen["products"] = tuple(products)
            return [plan(update.UP_TO_DATE)]

        with mock.patch.object(cli, "collect", fake_collect), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["check"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertEqual(seen["products"], cli.PRODUCTS)

    def test_check_command_prints_and_exits(self):
        buffer = io.StringIO()
        with mock.patch.object(cli, "collect", lambda products, get=sources.http_get: [plan(update.UPDATE_AVAILABLE)]):
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["check", "app"])
        self.assertEqual(code, cli.EXIT_UPDATE)
        self.assertIn("update available", buffer.getvalue())

    def test_check_notify_sends_only_when_behind(self):
        calls = []

        def fake_send(title, body, **kwargs):
            calls.append((title, body))
            return type("R", (), {"ok": True, "detail": "sent", "argv": ()})()

        with mock.patch.object(cli, "collect", lambda products, get=sources.http_get: [plan(update.UP_TO_DATE)]):
            with mock.patch.object(cli.notify, "send", fake_send), contextlib.redirect_stdout(io.StringIO()):
                cli.main(["check", "app", "--notify"])
        self.assertEqual(calls, [])

        with mock.patch.object(cli, "collect", lambda products, get=sources.http_get: [plan(update.UPDATE_AVAILABLE)]):
            with mock.patch.object(cli.notify, "send", fake_send), contextlib.redirect_stdout(io.StringIO()):
                cli.main(["check", "app", "--notify"])
        self.assertEqual(len(calls), 1)
        self.assertIn("Antigravity", calls[0][1])

    def test_notify_test_uses_injected_sender(self):
        sent = {}

        def fake_send(title, body, **kwargs):
            sent["title"] = title
            return type("R", (), {"ok": True, "detail": "sent", "argv": ("notify-send", title, body)})()

        with mock.patch.object(cli.notify, "send", fake_send), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["notify-test", "hello", "--title", "T"])
        self.assertEqual(code, cli.EXIT_OK)
        self.assertEqual(sent["title"], "T")


if __name__ == "__main__":
    unittest.main()
