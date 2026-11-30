import json
import tempfile
import unittest
from pathlib import Path

from antigravity_update import paths
from tests import helpers


class ReadIdeTest(unittest.TestCase):
    def test_reads_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = helpers.make_install(Path(tmp) / "Antigravity IDE", "ide", version="1.107.0", commit="abc123")
            installed = paths.read_ide(root)
            self.assertEqual(installed.product, "ide")
            self.assertEqual(installed.version, "1.107.0")
            self.assertEqual(installed.commit, "abc123")
            self.assertEqual(installed.ide_version, "2.9.0")
            self.assertEqual(installed.path, root)

    def test_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(paths.InstallMissing):
                paths.read_ide(Path(tmp) / "nope")


class ReadAppTest(unittest.TestCase):
    def test_reads_version_out_of_asar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = helpers.make_install(Path(tmp) / "Antigravity-x64", "app", version="2.36.0")
            installed = paths.read_app(root)
            self.assertEqual(installed.version, "2.36.0")
            self.assertEqual(installed.ide_version, "Antigravity")

    def test_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(paths.InstallMissing):
                paths.read_app(Path(tmp) / "nope")


class AsarMemberTest(unittest.TestCase):
    def test_nested_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            asar = helpers.make_asar(Path(tmp) / "app.asar", {"package.json": b'{"version":"1.0.0"}', "dist/main.js": b"console.log(1)"})
            self.assertEqual(json.loads(paths.asar_member(asar, "package.json")), {"version": "1.0.0"})
            self.assertEqual(paths.asar_member(asar, "dist/main.js"), b"console.log(1)")

    def test_unknown_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            asar = helpers.make_asar(Path(tmp) / "app.asar", {"a.txt": b"a"})
            with self.assertRaises(KeyError):
                paths.asar_member(asar, "missing.txt")


class NamingTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(paths.executable_name("ide"), "antigravity-ide")
        self.assertEqual(paths.executable_name("app"), "antigravity")
        self.assertEqual(paths.archive_member_hint("ide"), "Antigravity IDE.tar.gz")

    def test_env_override(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"ANTIGRAVITY_APP_DIR": "/tmp/custom-app"}):
            self.assertEqual(paths.app_dir(), Path("/tmp/custom-app"))


if __name__ == "__main__":
    unittest.main()
