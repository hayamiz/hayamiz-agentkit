import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import free_port, http, next_event, open_stream, start_server, stop_server

from local_page import proc
from local_page.inject import CLIENT_TAG
from local_page.server import make_server, serve_daemon
from local_page.store import Store


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.pages = self.dir / "pages"
        (self.pages / "img").mkdir(parents=True)
        self.page = self.pages / "a.html"
        self.page.write_text("<html><head><title>Review A</title></head><body>x</body></html>", encoding="utf-8")
        (self.pages / "img" / "a.png").write_bytes(b"\x89PNG")
        (self.pages / ".secret.png").write_bytes(b"s")
        (self.pages / "img" / ".x.png").write_bytes(b"s")
        (self.pages / "notes.py").write_text("x = 1")
        (self.dir / "outside.png").write_bytes(b"o")
        os.symlink(str(self.dir / "outside.png"), str(self.pages / "link-out.png"))
        self.server, self.base = start_server(self.dir / "state")
        self.port = self.server.port
        self.auth = {"X-Local-Page-Token": self.server.token}

    def tearDown(self):
        stop_server(self.server)
        self.tmp.cleanup()

    def register(self, path, **kw):
        st, _, body = http("POST", self.base + "/_lp/api/pages", dict({"path": str(path)}, **kw), self.auth)
        self.assertEqual(st, 200, body)
        return json.loads(body)

    def test_page_injected(self):
        reg = self.register(self.page)
        self.assertTrue(reg["url"].startswith("http://localhost:%d/p/%s/" % (self.port, reg["id"])))
        self.assertEqual(reg["tabs"], 0)
        st, h, body = http("GET", reg["url"])
        self.assertEqual(st, 200)
        self.assertEqual(h["content-type"], "text/html; charset=utf-8")
        mtime = os.stat(str(self.page)).st_mtime_ns
        tag = '<script src="/_lp/client.js" data-mtime="%d"></script>' % mtime
        self.assertTrue(CLIENT_TAG.startswith('<script src="/_lp/client.js"'))
        self.assertIn("<head>" + tag + "<title>", body.decode("utf-8"))

    def test_serves_non_ascii_name(self):
        p = self.pages / "判断 シート.html"
        p.write_text("<p>判断</p>", encoding="utf-8")
        reg = self.register(p)
        self.assertNotIn(" ", reg["url"])
        st, _, body = http("GET", reg["url"])
        self.assertEqual(st, 200)
        self.assertIn("判断", body.decode("utf-8"))

    def test_assets_and_refusals(self):
        reg = self.register(self.page)
        base = self.base + "/p/%s/" % reg["id"]
        self.assertEqual(http("GET", base + "img/a.png")[0], 200)
        for bad in (".secret.png", "img/.x.png", "../outside.png", "link-out.png", "notes.py"):
            self.assertEqual(http("GET", base + bad)[0], 404, bad)

    def test_markdown_served_as_text(self):
        # a report page links to the notes it rests on (rounds/r01/synthesis.md)
        (self.pages / "rounds").mkdir()
        (self.pages / "rounds" / "notes.md").write_text("# 結論\n", encoding="utf-8")
        reg = self.register(self.page)
        st, h, body = http("GET", self.base + "/p/%s/rounds/notes.md" % reg["id"])
        self.assertEqual(st, 200)
        self.assertEqual(h["content-type"], "text/plain; charset=utf-8")
        self.assertEqual(body.decode("utf-8"), "# 結論\n")

    def test_missing_page_file_404(self):
        reg = self.register(self.page)
        self.page.unlink()
        st, _, body = http("GET", reg["url"])
        self.assertEqual(st, 404)
        self.assertIn(str(self.page.resolve()), body.decode("utf-8"))

    def test_host_check(self):
        self.assertEqual(http("GET", self.base + "/", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(http("GET", self.base + "/", headers={"Host": "localhost:3001"})[0], 200)
        self.assertEqual(http("GET", self.base + "/", headers={"Host": "127.0.0.1:3001"})[0], 200)

    def test_origin_check(self):
        reg = self.register(self.page)
        db_url = self.base + "/_lp/api/pages/%s/db/decisions" % reg["id"]

        def put(h):
            return http("PUT", db_url + "/D1", {"v": 1}, h)[0]
        self.assertEqual(put({"Origin": "http://evil.example"}), 403)
        self.assertEqual(put({"Origin": "http://localhost:%d" % self.port}), 204)
        self.assertEqual(put({}), 204)

    def test_db_api(self):
        reg = self.register(self.page)
        db_url = self.base + "/_lp/api/pages/%s/db/decisions" % reg["id"]
        self.assertEqual(http("PUT", db_url + "/D1", {"v": 1})[0], 204)
        st, _, body = http("GET", db_url)
        self.assertEqual((st, json.loads(body)), (200, {"docs": {"D1": {"v": 1}}}))
        self.assertEqual(http("DELETE", db_url + "/D1")[0], 204)
        self.assertEqual(json.loads(http("GET", db_url)[2]), {"docs": {}})
        bad_coll = self.base + "/_lp/api/pages/%s/db/a/b/D1" % reg["id"]
        self.assertEqual(http("PUT", bad_coll, {"v": 1})[0], 400)
        self.assertEqual(http("PUT", db_url + "/bad%20id", {"v": 1})[0], 400)
        self.assertEqual(http("PUT", db_url + "/D2", [1, 2])[0], 400)

    def test_register_unknown_file_400(self):
        st, _, _ = http("POST", self.base + "/_lp/api/pages", {"path": str(self.dir / "nope.html")}, self.auth)
        self.assertEqual(st, 400)

    def test_index_lists_pages(self):
        reg = self.register(self.page)
        st, _, body = http("GET", self.base + "/")
        self.assertEqual(st, 200)
        text = body.decode("utf-8")
        self.assertIn("Review A", text)
        self.assertIn("/p/%s/a.html" % reg["id"], text)

    def test_register_needs_token(self):
        url, body = self.base + "/_lp/api/pages", {"path": str(self.page)}
        self.assertEqual(http("POST", url, body)[0], 403)
        self.assertEqual(http("POST", url, body, {"X-Local-Page-Token": "wrong"})[0], 403)
        self.assertEqual(http("POST", url, body, self.auth)[0], 200)

    def test_stop_needs_token(self):
        self.assertEqual(http("POST", self.base + "/_lp/api/stop")[0], 403)
        self.assertEqual(http("GET", self.base + "/_lp/api/health")[0], 200)

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_no_free_port_raises(self):
        port = free_port()
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
            s.listen()
            with self.assertRaises(OSError):
                make_server(Store(self.dir / "state2"), [port])


class ReturnWaitEvents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.page = self.dir / "a.html"
        self.page.write_text("<html><head><title>T</title></head></html>", encoding="utf-8")
        self.server, self.base = start_server(self.dir / "state")
        self.auth = {"X-Local-Page-Token": self.server.token}
        st, _, body = http("POST", self.base + "/_lp/api/pages", {"path": str(self.page)}, self.auth)
        self.reg = json.loads(body)
        api = self.base + "/_lp/api/pages/" + self.reg["id"]
        self.ret, self.wait, self.events, self.db = api + "/return", api + "/wait", api + "/events", api + "/db"
        self.closers = []

    def tearDown(self):
        for c in self.closers:
            c()
        stop_server(self.server)
        self.tmp.cleanup()

    def stream(self):
        close, q = open_stream(self.events)
        self.closers.append(close)
        return q

    def test_return_then_wait(self):
        st, _, body = http("POST", self.ret, {"action": "return", "note": "n", "payload": {"k": 1}})
        self.assertEqual((st, json.loads(body)), (200, {"round": 1}))
        st, _, body = http("GET", self.wait + "?after=-1&timeout=1")
        r = json.loads(body)
        self.assertEqual(st, 200)
        self.assertEqual({k: r[k] for k in ("format", "round", "action", "note", "skipped_unread")},
                         {"format": "local-page/v1", "round": 1, "action": "return", "note": "n", "skipped_unread": 0})
        self.assertEqual(r["payload"], {"k": 1})
        self.assertEqual(r["db"], {})
        self.assertEqual((r["page"], r["path"]), ("T", str(self.page.resolve())))
        self.assertTrue(r["url"].startswith("http://localhost:"))
        self.assertRegex(r["returned_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

    def test_wait_timeout_204(self):
        st, h, _ = http("GET", self.wait + "?after=-1&timeout=1")
        self.assertEqual((st, h.get("x-local-page-round")), (204, "0"))

    def test_204_round_is_the_round_waited_past(self):
        # A return that lands just after the wait gives up (outside the server's lock) must not be skipped:
        # the 204 names the round the wait covered, so the CLI's next poll still gets the new one.
        srv, store = self.server, self.server.store
        real = store.current_round

        def racing(pid):
            return real(pid) + (0 if srv.cond._is_owned() else 1)
        with mock.patch.object(store, "current_round", side_effect=racing):
            st, h, _ = http("GET", self.wait + "?after=-1&timeout=0")
        self.assertEqual((st, h.get("x-local-page-round")), (204, "0"))

    def test_two_waiters_both_get_it(self):
        out = []

        def waiter():
            out.append(http("GET", self.wait + "?after=-1&timeout=5"))
        ts = [threading.Thread(target=waiter) for _ in range(2)]
        for t in ts:
            t.start()
        time.sleep(0.5)
        http("POST", self.ret, {"action": "approve", "note": "", "payload": None})
        for t in ts:
            t.join(10)
        self.assertEqual([(st, json.loads(b)["round"]) for st, _, b in out], [(200, 1), (200, 1)])

    # ---- the conversation and Claude's state ----
    def open_page(self, **kw):
        st, _, body = http("POST", self.base + "/_lp/api/pages", dict({"path": str(self.page)}, **kw), self.auth)
        self.assertEqual(st, 200, body)

    def session(self, pid=None):
        pid = pid or os.getpid()
        return {"id": "s1", "pid": pid, "start": proc.start_time(pid), "cwd": "/w x"}

    def hook(self, event, **kw):
        body = dict({"session": "s1", "event": event, "at": time.time()}, **kw)
        return http("POST", self.base + "/_lp/api/session-event", body, self.auth)[0]

    def status(self):
        return self.server.state(self.reg["id"])["claude"]["status"]

    def in_wait(self, timeout=5):
        out = []
        t = threading.Thread(target=lambda: out.append(http("GET", self.wait + "?after=-1&timeout=%d" % timeout)))
        t.start()
        end = time.time() + 3
        while not self.server.is_waiting(self.reg["id"]) and time.time() < end:
            time.sleep(0.01)
        return t, out

    def test_claude_status(self):
        self.assertEqual(self.status(), "unknown")  # opened by something that is not Claude Code
        self.open_page(session=self.session())
        q = self.stream()
        t, out = self.in_wait()
        self.assertEqual(self.status(), "waiting")
        http("POST", self.ret, {"action": "return", "note": "q"})
        t.join(5)
        self.assertEqual(out[0][0], 200)
        self.assertEqual(self.status(), "thinking")
        ev = next_event(q, "state", where=lambda d: d["claude"]["status"] == "thinking")
        self.assertLess(ev["claude"]["elapsed"], 3)
        self.assertEqual(self.hook("Stop"), 204)
        self.assertEqual(self.status(), "away")
        self.assertIsNotNone(next_event(q, "state", where=lambda d: d["claude"]["status"] == "away"))
        self.hook("UserPromptSubmit")
        self.assertEqual(self.status(), "thinking")
        self.hook("SessionEnd")
        self.assertEqual(self.status(), "gone")
        self.assertEqual(self.server.state(self.reg["id"])["claude"]["resume"], "cd '/w x' && claude --resume s1")

    def test_waiting_again_at_once_is_shown(self):
        # a return and the next wait between two looks of the watcher: the tab was told "thinking" in between
        self.open_page(session=self.session())
        q = self.stream()
        t, _ = self.in_wait()
        self.assertIsNotNone(next_event(q, "state", where=lambda d: d["claude"]["status"] == "waiting"))
        http("POST", self.ret, {"action": "return"})
        t.join(5)
        t, _ = self.in_wait(3)
        self.assertIsNotNone(next_event(q, "state", where=lambda d: d["claude"]["status"] == "thinking"))
        self.assertIsNotNone(next_event(q, "state", where=lambda d: d["claude"]["status"] == "waiting"))
        t.join(5)

    def test_killed_session_is_gone(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.open_page(session=self.session(p.pid))
            q = self.stream()
            self.assertEqual(self.status(), "thinking")
        finally:
            p.kill()
            p.wait()
        self.assertIsNotNone(next_event(q, "state", timeout=8, where=lambda d: d["claude"]["status"] == "gone"))

    def test_thinking_without_hooks_expires(self):
        # the plugin was updated while the session ran: its hooks are not loaded, so nothing ends the thinking
        self.open_page(session=self.session())
        self.assertEqual(self.status(), "thinking")
        with mock.patch("local_page.server.HOOKLESS_THINKING", -1):
            self.assertEqual(self.status(), "unknown")

    def test_dead_waiter_is_dropped(self):
        s = socket.create_connection(("127.0.0.1", self.server.port))
        path = self.wait[len(self.base):] + "?after=-1&timeout=50"
        s.sendall(("GET %s HTTP/1.1\r\nHost: localhost\r\n\r\n" % path).encode())
        end = time.time() + 3
        while not self.server.is_waiting(self.reg["id"]) and time.time() < end:
            time.sleep(0.01)
        self.assertTrue(self.server.is_waiting(self.reg["id"]))
        s.close()  # the CLI was killed
        end = time.time() + 4
        while self.server.is_waiting(self.reg["id"]) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(self.server.is_waiting(self.reg["id"]))
        http("POST", self.ret, {"action": "return", "note": "kept"})
        time.sleep(0.2)
        self.assertEqual(self.server.store.thread(self.reg["id"])["read"], 0)
        self.assertEqual(json.loads(http("GET", self.wait + "?after=-1&timeout=1")[2])["note"], "kept")

    def test_dead_claude_does_not_take_a_return(self):
        # the CLI outlives a killed Claude, whose commands run in their own session
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        out = []
        try:
            self.open_page(session=self.session(p.pid), key="k1")
            q = self.wait + "?after=-1&timeout=20&session=s1&key=k1&pid=%d&start=%s" % (p.pid, proc.start_time(p.pid))
            t = threading.Thread(target=lambda: out.append(http("GET", q, timeout=30)))
            t.start()
            while not self.server.is_waiting(self.reg["id"]):
                time.sleep(0.01)
            time.sleep(1.2)  # its being alive was just looked up
        finally:
            p.kill()
            p.wait()
        http("POST", self.ret, {"action": "return", "note": "kept"})
        t.join(10)
        self.assertEqual(out[0][0], 410)
        self.assertEqual(self.server.store.thread(self.reg["id"])["read"], 0)
        self.assertEqual(self.status(), "gone")

    def test_newer_open_of_a_session_replaces_its_wait(self):
        outs = {}

        def wait(sid, key):
            self.open_page(session=dict(self.session(), id=sid), key=key)
            q = self.wait + "?after=-1&timeout=8&session=%s&key=%s" % (sid, key)
            t = threading.Thread(target=lambda: outs.__setitem__(key, http("GET", q, timeout=20)))
            t.start()
            time.sleep(0.3)
            return t
        first, other, second = wait("s1", "k1"), wait("s2", "k2"), wait("s1", "k3")
        first.join(3)
        self.assertEqual(outs["k1"][0], 410)
        http("POST", self.ret, {"action": "return", "note": "once"})
        second.join(5)
        other.join(5)
        self.assertEqual((outs["k3"][0], outs["k2"][0]), (200, 200))  # another session's wait goes on

    def test_reply_and_thread(self):
        q = self.stream()
        first = next_event(q, "state")
        http("POST", self.ret, {"action": "return", "note": "why?"})
        self.open_page(reply="answer: because")
        self.assertIsNotNone(next_event(q, "state", where=lambda d: d["rev"].startswith("1.1.")))
        self.assertEqual(first["rev"], "0.0.0")
        st, _, body = http("GET", self.base + "/_lp/api/pages/" + self.reg["id"] + "/thread")
        self.assertEqual(st, 200)
        self.assertEqual([i.get("note") or i.get("text") for i in json.loads(body)["items"]], ["why?", "answer: because"])

    def test_unapprove(self):
        state = lambda: self.server.state(self.reg["id"])["approval"]  # noqa: E731
        old = str(os.stat(str(self.page)).st_mtime_ns)
        self.assertIsNone(state())
        http("POST", self.ret, {"action": "approve", "note": "", "mtime": old})
        self.assertEqual((state()["stale"], state()["delivered"]), (False, False))
        os.utime(str(self.page), (1, 1))
        self.assertTrue(state()["stale"])
        http("POST", self.ret, {"action": "unapprove", "note": "wait"})
        self.assertIsNone(state())
        r = json.loads(http("GET", self.wait + "?after=-1&timeout=1")[2])
        self.assertEqual(([m["action"] for m in r["messages"]], r["approved"]), (["approve", "unapprove"], False))

    def test_session_event_needs_token(self):
        self.assertEqual(http("POST", self.base + "/_lp/api/session-event", {"session": "s1", "event": "Stop", "at": 1})[0], 403)

    def test_client_js_has_both_parts(self):
        js = http("GET", self.base + "/_lp/client.js")[2].decode("utf-8")
        self.assertIn("db stand-in", js)
        self.assertIn("lp-return", js)

    def test_bad_action_400(self):
        self.assertEqual(http("POST", self.ret, {"action": "maybe"})[0], 400)

    def test_events_reload_db_state(self):
        http("GET", self.reg["url"])
        q = self.stream()
        self.assertIsNotNone(next_event(q, "state"))
        t = time.time() + 100
        os.utime(str(self.page), (t, t))
        self.assertIsNotNone(next_event(q, "reload"))
        http("PUT", self.db + "/decisions/D1", {"v": 1})
        ev = next_event(q, "db")
        self.assertEqual((ev["collection"], ev["changes"][0]["type"], ev["changes"][0]["id"]), ("decisions", "added", "D1"))
        threading.Thread(target=lambda: http("GET", self.wait + "?timeout=3"), daemon=True).start()
        self.assertIsNotNone(next_event(q, "state", where=lambda d: d["waiting"] is True))

    def test_state_carries_mtime_after_restart(self):
        http("GET", self.reg["url"])
        stop_server(self.server)
        t = time.time() + 100
        os.utime(str(self.page), (t, t))
        self.server, self.base = start_server(self.dir / "state")
        api = self.base + "/_lp/api/pages/" + self.reg["id"]
        close, q = open_stream(api + "/events")
        self.closers.append(close)
        st = next_event(q, "state")
        self.assertEqual(st["mtime"], str(os.stat(str(self.page)).st_mtime_ns))

    def test_reload_carries_mtime(self):
        q = self.stream()
        next_event(q, "state")
        t = time.time() + 100
        os.utime(str(self.page), (t, t))
        ev = next_event(q, "reload")
        self.assertEqual(ev, {"mtime": str(os.stat(str(self.page)).st_mtime_ns)})

    def test_tabs_counted(self):
        q = self.stream()
        next_event(q, "state")
        st, _, body = http("POST", self.base + "/_lp/api/pages", {"path": str(self.page)}, self.auth)
        self.assertEqual(json.loads(body)["tabs"], 1)

    def tabs(self):
        return json.loads(http("POST", self.base + "/_lp/api/pages", {"path": str(self.page)}, self.auth)[2])["tabs"]

    def test_hidden_tab_heartbeat_counts(self):
        tab = self.base + "/_lp/api/pages/%s/tab" % self.reg["id"]
        self.assertEqual(http("POST", tab, {"tab": "a"})[0], 204)
        self.assertEqual(self.tabs(), 1)
        self.assertEqual(http("POST", tab, {"tab": "a", "gone": True})[0], 204)
        self.assertEqual(self.tabs(), 0)

    def test_gone_closes_the_tab_stream(self):
        close, q = open_stream(self.events + "?tab=b")
        self.closers.append(close)
        next_event(q, "state")
        self.assertEqual(self.tabs(), 1)
        http("POST", self.base + "/_lp/api/pages/%s/tab" % self.reg["id"], {"tab": "b", "gone": True})
        self.assertEqual(self.tabs(), 0)

    def test_no_reload_for_missing_file(self):
        http("GET", self.reg["url"])
        q = self.stream()
        next_event(q, "state")
        self.page.unlink()
        self.assertIsNone(next_event(q, "reload", timeout=2.0))


class DaemonTest(unittest.TestCase):
    def test_serve_daemon_idle_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, port = Path(tmp), free_port()
            th = threading.Thread(target=serve_daemon, args=(root, [port]), kwargs={"idle_seconds": 1})
            th.start()
            end = time.time() + 3
            info = None
            while time.time() < end and not info:
                try:
                    info = json.loads((root / "daemon.json").read_text())
                except (OSError, ValueError):
                    time.sleep(0.05)
            self.assertEqual(info["port"], port)
            self.assertGreaterEqual(len(info.get("token", "")), 16)
            self.assertEqual((root / "daemon.json").stat().st_mode & 0o077, 0)
            th.join(5)
            self.assertFalse(th.is_alive())
            self.assertFalse((root / "daemon.json").exists())


if __name__ == "__main__":
    unittest.main()
