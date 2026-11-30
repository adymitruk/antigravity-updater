import unittest

from antigravity_update import versions


class ParseVersionTest(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(versions.parse_version("2.36.0"), (2, 36, 0))

    def test_leading_v_and_suffix(self):
        self.assertEqual(versions.parse_version("v1.107.0-beta.2"), (1, 107, 0))

    def test_unparsable(self):
        for value in ("", None, "draft", "  "):
            self.assertIsNone(versions.parse_version(value))


class CompareTest(unittest.TestCase):
    def test_numeric_not_lexical(self):
        self.assertGreater(versions.compare("2.10.0", "2.9.0"), 0)
        self.assertLess(versions.compare("2.9.0", "2.10.0"), 0)

    def test_padding(self):
        self.assertEqual(versions.compare("2.9", "2.9.0"), 0)
        self.assertGreater(versions.compare("2.9.1", "2.9"), 0)

    def test_unknown(self):
        self.assertIsNone(versions.compare("draft", "2.0.0"))


class IsNewerTest(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(versions.is_newer("2.36.0", "2.35.9"))

    def test_equal_is_not_newer(self):
        self.assertFalse(versions.is_newer("2.36.0", "2.36.0"))

    def test_unknown(self):
        self.assertIsNone(versions.is_newer(None, "2.0.0"))


class SameCommitTest(unittest.TestCase):
    def test_equal(self):
        self.assertTrue(versions.same_commit("021820754b38bd", "021820754b38bd"))

    def test_prefix_tolerated(self):
        self.assertTrue(versions.same_commit("021820754b38bd3396", "0218207"))

    def test_different(self):
        self.assertFalse(versions.same_commit("aaaa", "bbbb"))

    def test_missing(self):
        self.assertFalse(versions.same_commit(None, "abc"))


if __name__ == "__main__":
    unittest.main()
