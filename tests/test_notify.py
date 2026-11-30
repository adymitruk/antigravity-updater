import subprocess
import unittest

from antigravity_update import notify


class FakeRunner:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


class NotifyArgvTest(unittest.TestCase):
    def test_shape(self):
        argv = notify.notify_argv("Title", "Body", urgency="critical", timeout_ms=5000, icon="antigravity")
        self.assertEqual(argv[0], "notify-send")
        self.assertIn("--urgency", argv)
        self.assertEqual(argv[argv.index("--urgency") + 1], "critical")
        self.assertEqual(argv[argv.index("--expire-time") + 1], "5000")
        self.assertEqual(argv[argv.index("--icon") + 1], "antigravity")
        self.assertEqual(argv[-2:], ["Title", "Body"])

    def test_kdialog_shape(self):
        argv = notify.kdialog_argv("Title", "Body", timeout_ms=7000)
        self.assertEqual(argv[:4], ["kdialog", "--title", "Title", "--passivepopup"])
        self.assertEqual(argv[-1], "7")


class SendTest(unittest.TestCase):
    def test_uses_notify_send_when_present(self):
        runner = FakeRunner()
        result = notify.send("Antigravity", "up to date", runner=runner, which=lambda name: "/usr/bin/notify-send")
        self.assertTrue(result.ok)
        self.assertEqual(runner.calls[0][0], "notify-send")
        self.assertEqual(result.argv, tuple(runner.calls[0]))

    def test_falls_back_to_kdialog(self):
        runner = FakeRunner()
        notify.send("Antigravity", "body", runner=runner, which=lambda name: None if name == "notify-send" else "/usr/bin/kdialog")
        self.assertEqual(runner.calls[0][0], "kdialog")

    def test_no_binary_reports_failure(self):
        result = notify.send("t", "b", runner=FakeRunner(), which=lambda name: None)
        self.assertFalse(result.ok)
        self.assertIn("notify-send", result.detail)

    def test_nonzero_exit_is_failure(self):
        result = notify.send("t", "b", runner=FakeRunner(returncode=1, stderr="no daemon"), which=lambda name: "/usr/bin/notify-send")
        self.assertFalse(result.ok)
        self.assertIn("no daemon", result.detail)

    def test_missing_binary_at_exec_time(self):
        def boom(argv, **kwargs):
            raise FileNotFoundError("nope")

        result = notify.send("t", "b", runner=boom, which=lambda name: "/usr/bin/notify-send")
        self.assertFalse(result.ok)
        self.assertIn("could not run", result.detail)


if __name__ == "__main__":
    unittest.main()
