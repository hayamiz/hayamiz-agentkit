import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from local_page.inject import CLIENT_TAG, inject  # noqa: E402


class InjectTest(unittest.TestCase):
    def test_after_head_before_page_scripts(self):
        out = inject('<!doctype html><html><HEAD lang="ja"><script>x()</script></HEAD><body></body></html>')
        self.assertIn('<HEAD lang="ja">' + CLIENT_TAG + "<script>x()", out)
        self.assertEqual(out.count(CLIENT_TAG), 1)

    def test_header_is_not_head(self):
        out = inject("<html><body><header>h</header></body></html>")
        self.assertTrue(out.startswith("<html><head>" + CLIENT_TAG + "</head><body><header>"))

    def test_head_in_comment_ignored(self):
        out = inject("<!-- <head> --><html><head></head></html>")
        self.assertEqual(out.count(CLIENT_TAG), 1)
        self.assertIn("<head>" + CLIENT_TAG + "</head>", out)
        self.assertTrue(out.startswith("<!-- <head> -->"))

    def test_bom_kept_first(self):
        out = inject("﻿<html><head></head></html>")
        self.assertTrue(out.startswith("﻿<html><head>" + CLIENT_TAG))

    def test_fragment_gets_skeleton(self):
        out = inject("<title>T</title><p>x</p>")
        self.assertTrue(out.startswith('<!doctype html><meta charset="utf-8">'))
        self.assertLess(out.index(CLIENT_TAG), out.index("<title>T</title>"))


if __name__ == "__main__":
    unittest.main()
