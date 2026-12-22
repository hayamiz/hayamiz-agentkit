import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from local_page.store import Store, page_id  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = self.dir / "state"
        self.store = Store(self.root)
        self.page = self.dir / "a.html"
        self.page.write_text("<html><head><title>Review A</title></head></html>", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_page_id_stable_and_safe(self):
        a = page_id(Path("/tmp/x/Decision Sheet.html"))
        self.assertEqual(a, page_id(Path("/tmp/x/Decision Sheet.html")))
        self.assertRegex(a, r"^decision-sheet-[0-9a-f]{8}$")
        self.assertNotEqual(a, page_id(Path("/tmp/y/Decision Sheet.html")))

    def test_page_id_non_ascii(self):
        self.assertRegex(page_id(Path("/tmp/判断 シート.html")), r"^page-[0-9a-f]{8}$")

    def test_register_title(self):
        self.assertEqual(self.store.register(self.page)["title"], "Review A")
        b = self.dir / "b.html"
        b.write_text("<p>no title</p>", encoding="utf-8")
        self.assertEqual(self.store.register(b)["title"], "b.html")
        self.assertEqual(self.store.register(b, title="T")["title"], "T")
        meta = self.store.register(self.page)
        self.assertEqual(meta["id"], page_id(self.page))
        self.assertEqual(meta["path"], str(self.page.resolve()))
        self.assertEqual(self.store.meta(meta["id"])["title"], "Review A")

    def test_db_roundtrip(self):
        pid = self.store.register(self.page)["id"]
        self.store.db_set(pid, "decisions", "D1", {"v": "core"})
        self.assertEqual(self.store.db_list(pid, "decisions"), {"D1": {"v": "core"}})
        self.assertEqual(self.store.db_list(pid, "comments"), {})
        self.assertEqual(self.store.db_dump(pid), {"decisions": {"D1": {"v": "core"}}})
        self.assertTrue(self.store.db_delete(pid, "decisions", "D1"))
        self.assertFalse(self.store.db_delete(pid, "decisions", "D1"))
        self.assertEqual(self.store.db_list(pid, "decisions"), {})

    def test_results_rounds_and_unread(self):
        s = self.store
        pid = s.register(self.page)["id"]
        self.assertEqual(s.current_round(pid), 0)
        self.assertEqual(s.add_result(pid, {"action": "return"}), 1)
        self.assertEqual(s.add_result(pid, {"action": "approve"}), 2)
        r = s.take_result(pid, -1)
        self.assertEqual((r["round"], r["skipped_unread"], r["action"]), (2, 1, "approve"))
        self.assertIsNone(s.take_result(pid, -1))
        self.assertEqual(s.take_result(pid, 1)["round"], 2)
        self.assertIsNone(s.take_result(pid, 2))
        self.assertEqual(s.last_result(pid)["round"], 2)
        page = [p for p in s.pages() if p["id"] == pid][0]
        self.assertEqual((page["round"], page["last_action"], page["unread"]), (2, "approve", 0))

    def test_fresh_clears(self):
        s = self.store
        pid = s.register(self.page)["id"]
        s.db_set(pid, "decisions", "D1", {"v": 1})
        s.add_result(pid, {"action": "return"})
        s.register(self.page, fresh=True)
        self.assertEqual(s.db_dump(pid), {})
        self.assertEqual(s.current_round(pid), 0)
        self.assertIsNone(s.last_result(pid))

    def test_prune_missing_file(self):
        s = self.store
        pid = s.register(self.page)["id"]
        self.page.unlink()
        now = time.time()
        self.assertEqual(s.prune(now), [])
        self.assertIn("missing_since", s.meta(pid))
        self.assertEqual(s.prune(now + 31 * 86400), [pid])
        self.assertIsNone(s.meta(pid))

    def test_state_files_are_json(self):
        s = self.store
        pid = s.register(self.page)["id"]
        s.db_set(pid, "decisions", "D1", {"v": 1})
        s.add_result(pid, {"action": "return"})
        s.take_result(pid, -1)
        files = [p for p in self.root.rglob("*") if p.is_file()]
        self.assertTrue(files)
        for f in files:
            with open(f, encoding="utf-8") as fh:
                json.load(fh)


if __name__ == "__main__":
    unittest.main()
