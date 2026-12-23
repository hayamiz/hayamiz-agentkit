import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import free_port, http, next_event, open_stream, start_server, stop_server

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
