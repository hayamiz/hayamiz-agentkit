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
        self.assertIsNone(s.last_result(pid))
        self.assertIsNone(s.take_result(pid, -1))
        self.assertEqual(s.add_result(pid, {"action": "return", "note": "new"}), 2)  # rounds go on: a wait from before gets it
        self.assertEqual(s.take_result(pid, 1)["note"], "new")

    def test_take_result_has_all_messages(self):
        s = self.store
        pid = s.register(self.page)["id"]
        s.add_result(pid, {"action": "return", "note": "a", "returned_at": "t1"})
        s.take_result(pid, -1)
        s.add_result(pid, {"action": "return", "note": "b", "returned_at": "t2"})
        s.add_result(pid, {"action": "approve", "note": "c", "returned_at": "t3"})
        r = s.take_result(pid, -1)
        self.assertEqual(r["messages"], [
            {"round": 2, "action": "return", "note": "b", "returned_at": "t2"},
            {"round": 3, "action": "approve", "note": "c", "returned_at": "t3"}])
        self.assertEqual((r["note"], r["skipped_unread"], r["approved"]), ("c", 1, True))
        s.add_result(pid, {"action": "unapprove", "note": "d"})
        r = s.take_result(pid, 3)
        self.assertEqual(([m["note"] for m in r["messages"]], r["approved"]), (["d"], False))

    def test_thread_order(self):
        s = self.store
        pid = s.register(self.page)["id"]
        self.assertEqual(s.thread(pid), {"items": [], "read": 0})
        revs = {s.rev(pid)}
        s.add_result(pid, {"action": "return", "note": "1", "returned_at": "t1", "payload": {"k": 1}})
        s.take_result(pid, -1)
        revs.add(s.rev(pid))
        s.add_reply(pid, "r1")
        revs.add(s.rev(pid))
        s.add_result(pid, {"action": "return", "note": "2", "db": {}})
        s.add_result(pid, {"action": "approve", "note": "3"})
        s.add_reply(pid, "r2")
        t = s.thread(pid)
        self.assertEqual([i.get("note") or i.get("text") for i in t["items"]], ["1", "r1", "2", "3", "r2"])
        self.assertEqual([i["who"] for i in t["items"]], ["you", "claude", "you", "you", "claude"])
        self.assertEqual({k: t["items"][0][k] for k in ("round", "action", "at", "answers")},
                         {"round": 1, "action": "return", "at": "t1", "answers": True})
        self.assertFalse(t["items"][2]["answers"])
        self.assertEqual(t["read"], 1)
        self.assertEqual(len(revs), 3)

    def test_approval(self):
        s = self.store
        pid = s.register(self.page)["id"]
        self.assertIsNone(s.approval(pid))
        s.add_result(pid, {"action": "approve", "returned_at": "t1", "page_mtime": "100"})
        s.add_result(pid, {"action": "return"})
        self.assertEqual(s.approval(pid, "100"), {"round": 1, "at": "t1", "stale": False, "delivered": False})
        s.take_result(pid, -1)
        self.assertEqual(s.approval(pid, "200"), {"round": 1, "at": "t1", "stale": True, "delivered": True})
        self.assertTrue([p for p in s.pages() if p["id"] == pid][0]["approved"])
        s.add_result(pid, {"action": "unapprove"})
        self.assertIsNone(s.approval(pid, "100"))
        # made by 0.1.x, which did not record the version: compare the file's time with the approval's
        s.add_result(pid, {"action": "approve", "returned_at": "2026-12-23T10:15:00+09:00"})
        at = 1797988500
        self.assertFalse(s.approval(pid, str((at - 60) * 10**9))["stale"])
        self.assertTrue(s.approval(pid, str((at + 60) * 10**9))["stale"])

    def test_unanswered(self):
        s = self.store
        pid = s.register(self.page)["id"]
        notes = lambda: [m["note"] for m in s.unanswered(pid)]  # noqa: E731
        s.add_result(pid, {"action": "return", "note": "a"})
        s.take_result(pid, -1)
        self.assertEqual(notes(), ["a"])  # received, but not answered yet
        s.add_result(pid, {"action": "return", "note": "b"})
        s.add_reply(pid, "to a")  # Claude had not received b when it wrote this
        self.assertEqual(notes(), ["b"])
        s.take_result(pid, -1)
        s.add_reply(pid, "to b")
        s.add_result(pid, {"action": "approve", "note": ""})
        self.assertEqual(notes(), [])  # nothing to answer

    def test_fresh_clears_replies(self):
        s = self.store
        pid = s.register(self.page)["id"]
        s.add_reply(pid, "r")
        s.register(self.page, fresh=True)
        self.assertEqual(s.thread(pid)["items"], [])

    def test_session_event_order(self):
        s = self.store
        self.assertFalse(s.session_event("s1", "Stop", 5))  # not a session that uses local pages
        self.assertIsNone(s.session("s1"))
        s.register(self.page, session={"id": "s1", "pid": 7, "start": "x", "cwd": "/w"})
        s.session_event("s1", "delivered", 1e10)
        self.assertEqual({k: s.session("s1")[k] for k in ("busy", "since", "hooked")}, {"busy": True, "since": 1e10, "hooked": False})
        self.assertFalse(s.session_event("s1", "Stop", 1e10 - 1))  # late, from the turn before
        self.assertTrue(s.session("s1")["busy"])
        s.session_event("s1", "UserPromptSubmit", 1e10 + 1)
        self.assertEqual(s.session("s1")["since"], 1e10)  # the same stretch of work
        s.session_event("s1", "Stop", 1e10 + 2, busy=True)  # a subagent still runs
        self.assertTrue(s.session("s1")["busy"])
        s.session_event("s1", "Stop", 1e10 + 3)
        self.assertEqual((s.session("s1")["busy"], s.session("s1")["hooked"]), (False, True))
        s.session_event("s1", "SessionEnd", 1e10 + 4)
        self.assertTrue(s.session("s1")["ended"])
        self.assertFalse(s.session_event("s1", "delivered", 1e10 + 4.5))  # after /clear: later hooks have another session id
        self.assertTrue(s.session("s1")["ended"])
        s.session_event("s1", "SessionStart", 1e10 + 5, proc={"pid": 8, "start": "y", "cwd": "/w"})  # resumed
        self.assertEqual({k: s.session("s1")[k] for k in ("ended", "busy", "pid")}, {"ended": False, "busy": False, "pid": 8})

    def test_prune_unreferenced_sessions(self):
        s = self.store
        s.register(self.page, session={"id": "s1", "pid": 7, "start": "", "cwd": "/w"})
        s.register(self.page, session={"id": "s2", "pid": 7, "start": "", "cwd": "/w"})
        s.prune(time.time())
        self.assertIsNone(s.session("s1"))
        self.assertEqual(s.session("s2")["pid"], 7)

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
