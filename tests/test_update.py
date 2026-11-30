import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from antigravity_update import paths, sources, update
from tests import helpers


class BytesResponse:
    def __init__(self, data: bytes):
        self._buffer = io.BytesIO(data)

    def read(self, size=-1):
        return self._buffer.read(-1 if size in (None, -1) else size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def stream_of(data: bytes):
    return lambda url, **kwargs: BytesResponse(data)


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.installed_ide = paths.Installed("ide", Path("/tmp/x"), "1.107.0", ide_version="2.9.0", commit="abc")
        self.installed_app = paths.Installed("app", Path("/tmp/y"), "2.36.0")

    def latest(self, product, version, commit=None):
        return sources.Latest(product, version, f"https://example.invalid/{product}.tar.gz", commit=commit)

    def test_ide_same_commit_is_current(self):
        plan = update.decide("ide", self.installed_ide, self.latest("ide", "1.107.0", commit="abc"))
        self.assertEqual(plan.state, update.UP_TO_DATE)

    def test_ide_newer_commit_and_version(self):
        plan = update.decide("ide", self.installed_ide, self.latest("ide", "1.108.0", commit="def"))
        self.assertEqual(plan.state, update.UPDATE_AVAILABLE)

    def test_ide_unknown_when_versions_unparsable(self):
        plan = update.decide("ide", self.installed_ide, self.latest("ide", "", commit="def"))
        self.assertEqual(plan.state, update.UNKNOWN)

    def test_none_latest_means_current(self):
        self.assertEqual(update.decide("ide", self.installed_ide, None).state, update.UP_TO_DATE)

    def test_app_newer(self):
        plan = update.decide("app", self.installed_app, self.latest("app", "2.37.0"))
        self.assertEqual(plan.state, update.UPDATE_AVAILABLE)

    def test_app_equal(self):
        plan = update.decide("app", self.installed_app, self.latest("app", "2.36.0"))
        self.assertEqual(plan.state, update.UP_TO_DATE)

    def test_not_installed(self):
        plan = update.decide("app", None, self.latest("app", "2.36.0"))
        self.assertEqual(plan.state, update.NOT_INSTALLED)


class DownloadTest(unittest.TestCase):
    def test_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "sub" / "Antigravity.tar.gz"
            payload = b"some build bytes"
            out = update.download("https://example.invalid/x", dest, sha256=hashlib.sha256(payload).hexdigest(), stream=stream_of(payload))
            self.assertEqual(out, dest)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertFalse((Path(tmp) / "sub" / "Antigravity.tar.gz.part").exists())

    def test_checksum_mismatch_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "x.tar.gz"
            with self.assertRaises(update.ChecksumError):
                update.download("https://example.invalid/x", dest, sha256="0" * 64, stream=stream_of(b"payload"))
            self.assertFalse(dest.exists())

    def test_no_checksum_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "x.tar.gz"
            update.download("https://example.invalid/x", dest, stream=stream_of(b"payload"))
            self.assertEqual(dest.read_bytes(), b"payload")


class ExtractTest(unittest.TestCase):
    def test_returns_top_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = helpers.make_tarball(Path(tmp) / "a.tar.gz", "Antigravity-x64")
            root = update.extract_tarball(archive, Path(tmp) / "out", expected_executable="antigravity")
            self.assertEqual(root.name, "Antigravity-x64")
            self.assertTrue((root / "antigravity").is_file())

    def test_missing_executable_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = helpers.make_tarball(Path(tmp) / "a.tar.gz", "Antigravity-x64", executable="something-else")
            with self.assertRaises(update.UpdateError):
                update.extract_tarball(archive, Path(tmp) / "out", expected_executable="antigravity")

    def test_traversal_rejected(self):
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "evil.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                info = tarfile.TarInfo("../evil")
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
            with self.assertRaises(update.UnsafeArchive):
                update.extract_tarball(archive, Path(tmp) / "out", expected_executable="antigravity")


class SwapTest(unittest.TestCase):
    def test_moves_old_tree_to_previous(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "Antigravity-x64"
            install.mkdir()
            (install / "VERSION").write_bytes(b"old")
            new_tree = Path(tmp) / "new"
            new_tree.mkdir()
            (new_tree / "VERSION").write_bytes(b"new")

            backup = update.swap_install(new_tree, install)
            self.assertEqual(backup, Path(tmp) / "Antigravity-x64.previous")
            self.assertEqual((install / "VERSION").read_bytes(), b"new")
            self.assertEqual((backup / "VERSION").read_bytes(), b"old")

    def test_fresh_install_leaves_no_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "Antigravity-x64"
            new_tree = Path(tmp) / "new"
            new_tree.mkdir()
            (new_tree / "VERSION").write_bytes(b"new")
            self.assertIsNone(update.swap_install(new_tree, install))
            self.assertTrue(install.is_dir())


class RunningPidsTest(unittest.TestCase):
    def test_matches_only_inside_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "Antigravity-x64"
            install.mkdir()
            proc = helpers.make_proc(
                Path(tmp) / "proc",
                {101: str(install / "antigravity"), 202: str(install / "resources" / "bin" / "language_server"), 303: "/usr/bin/elsewhere"},
            )
            self.assertEqual(update.running_pids(install, proc_root=proc), [101, 202])

    def test_prefix_is_not_a_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "Antigravity-x64"
            install.mkdir()
            proc = helpers.make_proc(Path(tmp) / "proc", {7: str(install) + "-other/antigravity"})
            self.assertEqual(update.running_pids(install, proc_root=proc), [])

    def test_missing_proc_root_is_quiet(self):
        self.assertEqual(update.running_pids(Path("/nonexistent"), proc_root="/nonexistent/proc"), [])


class ApplyUpdateTest(unittest.TestCase):
    def build(self, tmp: Path):
        install = helpers.make_install(tmp / "Antigravity-x64", "app", version="2.36.0")
        (install / "VERSION").write_bytes(b"2.36.0")
        tarball = helpers.make_tarball(tmp / "Antigravity.tar.gz", "Antigravity-x64", marker=b"2.37.0")
        payload = tarball.read_bytes()
        self.installed = paths.read_app(install)
        self.latest = sources.Latest(
            "app", "2.37.0", "https://example.invalid/linux-x64/Antigravity.tar.gz", sha256=hashlib.sha256(payload).hexdigest()
        )
        self.plan = update.decide("app", self.installed, self.latest)
        return install, payload

    def test_dry_run_touches_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, _ = self.build(Path(tmp))
            result = update.apply_update(self.plan, install=install, cache=Path(tmp) / "cache", dry_run=True)
            self.assertTrue(result.dry_run)
            self.assertTrue(any("would download" in note for note in result.notes))
            self.assertFalse((Path(tmp) / "cache").exists())

    def test_end_to_end_swap(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, payload = self.build(Path(tmp))
            proc = helpers.make_proc(Path(tmp) / "proc", {})
            result = update.apply_update(
                self.plan, install=install, cache=Path(tmp) / "cache", stream=stream_of(payload), proc_root=proc
            )
            self.assertEqual(result.version, "2.37.0")
            self.assertEqual((install / "VERSION").read_bytes(), b"2.37.0")
            self.assertTrue((install / "antigravity").is_file())
            self.assertEqual((Path(str(install) + ".previous") / "VERSION").read_bytes(), b"2.36.0")
            self.assertTrue(result.archive.is_file())

    def test_refuses_while_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, payload = self.build(Path(tmp))
            proc = helpers.make_proc(Path(tmp) / "proc", {42: str(install / "antigravity")})
            with self.assertRaises(update.ProductRunning):
                update.apply_update(self.plan, install=install, cache=Path(tmp) / "cache", stream=stream_of(payload), proc_root=proc)

    def test_force_overrides_running_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, payload = self.build(Path(tmp))
            proc = helpers.make_proc(Path(tmp) / "proc", {42: str(install / "antigravity")})
            result = update.apply_update(
                self.plan, install=install, cache=Path(tmp) / "cache", stream=stream_of(payload), proc_root=proc, force=True
            )
            self.assertEqual(result.version, "2.37.0")

    def test_bad_checksum_aborts(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, payload = self.build(Path(tmp))
            self.latest = sources.Latest("app", "2.37.0", self.latest.url, sha256="1" * 64)
            plan = update.decide("app", self.installed, self.latest)
            with self.assertRaises(update.ChecksumError):
                update.apply_update(plan, install=install, cache=Path(tmp) / "cache", stream=stream_of(payload))
            self.assertEqual((install / "VERSION").read_bytes(), b"2.36.0")


if __name__ == "__main__":
    unittest.main()
