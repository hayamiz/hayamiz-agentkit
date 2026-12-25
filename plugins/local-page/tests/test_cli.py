import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from support import SCRIPTS, free_port, http, open_stream

from local_page import cli
from local_page.store import page_id, write_json

ENTRY = SCRIPTS / "local-page"


def wait_until(fn, timeout=10.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        value = fn()
        if value:
            return value
        time.sleep(step)
    raise AssertionError("condition not met within %.1f s" % timeout)


def free_range(n):
    """n consecutive free ports."""
    for _ in range(50):
        start = free_port()
        socks = []
        try:
            for p in range(start, start + n):
                s = socket.socket()
                socks.append(s)
                s.bind(("127.0.0.1", p))
            return start
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    raise RuntimeError("no free port range")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "state"
        self.port = free_port()
        rec = self.dir / "rec.sh"
        rec.write_text('#!/bin/sh\necho "$1" >> "%s"\n' % (self.dir / "opened"))
        rec.chmod(0o755)
        outer = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}  # the session running the tests
        self.env = dict(outer, LOCAL_PAGE_STATE_DIR=str(self.state), LOCAL_PAGE_PORT=str(self.port),
                        LOCAL_PAGE_OPEN_CMD=str(rec), PYTHONDONTWRITEBYTECODE="1")
        self.page = self.dir / "a.html"
        self.page.write_text("<html><head><title>A</title></head><body>a</body></html>", encoding="utf-8")
        self.procs = []
        self.closers = []

    def tearDown(self):
        for c in self.closers:
            c()
        self.run_cli("stop")
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.communicate()
        self.tmp.cleanup()

    # ---- helpers ----
    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(ENTRY)] + list(args), env=env or self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)

    def start_cli(self, *args, env=None):
        p = subprocess.Popen([sys.executable, str(ENTRY)] + list(args), env=env or self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.procs.append(p)
        return p

    def finish(self, p, timeout=20):
        out, err = p.communicate(timeout=timeout)
        return p.returncode, out, err

    def base(self, port=None):
        return "http://localhost:%d" % (port or self.port)

    def api(self, page=None, port=None):
        return self.base(port) + "/_lp/api/pages/" + page_id(page or self.page)

    def page_info(self, page=None, port=None):
        try:
            st, _, body = http("GET", self.base(port) + "/_lp/api/pages", timeout=2)
        except OSError:
            return None
        pid = page_id(page or self.page)
        for p in json.loads(body)["pages"] if st == 200 else []:
            if p["id"] == pid:
                return p
        return None

    def waiting(self, page=None, port=None):
        info = self.page_info(page, port)
        return bool(info and info["waiting"])

    def give_back(self, action="return", note="", page=None, port=None):
        st, _, body = http("POST", self.api(page, port) + "/return", {"action": action, "note": note, "payload": {"k": 1}})
        self.assertEqual(st, 200, body)

    # ---- tests ----
    def test_open_returns_result(self):
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        self.give_back(note="ok")
        code, out, err = self.finish(p)
        self.assertEqual(code, 0, err)
        r = json.loads(out.decode("utf-8"))
        self.assertEqual((r["round"], r["note"], r["format"]), (1, "ok", "local-page/v1"))
        self.assertIn("Local page: http://localhost:%d/p/" % self.port, err.decode("utf-8"))
        self.assertFalse((self.dir / "opened").exists())

    def test_return_before_open(self):
        self.assertEqual(self.run_cli("list").returncode, 0)
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        self.give_back()
        self.assertEqual(self.finish(p)[0], 0)
        self.give_back(action="approve")  # returned while nobody waits
        code, out, _ = self.finish(self.start_cli("open", str(self.page), "--no-open"))
        r = json.loads(out)
        self.assertEqual((code, r["round"], r["action"]), (0, 2, "approve"))

    def test_open_with_reply(self):
        self.give_back_first()
        reply = self.dir / "reply.md"
        reply.write_text("answer: はい\n", encoding="utf-8")
        p = self.start_cli("open", str(self.page), "--no-open", "--reply", str(reply))
        wait_until(self.waiting)
        items = json.loads(http("GET", self.api() + "/thread")[2])["items"]
        self.assertEqual([i["who"] for i in items], ["you", "claude"])
        self.assertEqual(items[1]["text"], "answer: はい")
        self.give_back(note="next")
        self.assertEqual(json.loads(self.finish(p)[1])["messages"][0]["note"], "next")
        p = subprocess.Popen([sys.executable, str(ENTRY), "open", str(self.page), "--no-open", "--reply", "-"], env=self.env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.procs.append(p)
        p.stdin.write("from stdin".encode())
        p.stdin.close()
        p.stdin = None
        wait_until(self.waiting)
        self.assertEqual(json.loads(http("GET", self.api() + "/thread")[2])["items"][-1]["text"], "from stdin")

    def give_back_first(self):
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        self.give_back(note="first")
        self.assertEqual(self.finish(p)[0], 0)

    def test_reply_missing_or_empty_exit_2(self):
        empty = self.dir / "empty.md"
        empty.write_text(" \n")
        for name in (str(self.dir / "none.md"), str(empty)):
            r = self.run_cli("open", str(self.page), "--no-open", "--reply", name)
            self.assertEqual((r.returncode, r.stdout), (2, b""))
            self.assertIn(b"reply", r.stderr)

    def test_status_command(self):
        self.assertEqual(self.run_cli("status", str(self.page)).returncode, 1)
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        self.give_back("approve")
        self.finish(p)
        st = json.loads(self.run_cli("status", str(self.page)).stdout)
        self.assertEqual((st["approved"], st["changed_since"], st["unanswered"]), (True, False, []))
        self.page.write_text("<p>new</p>", encoding="utf-8")
        self.assertTrue(json.loads(self.run_cli("status", str(self.page)).stdout)["changed_since"])
        self.assertIn(b"approved", self.run_cli("list").stdout)
        self.give_back("unapprove", "stop")
        st = json.loads(self.run_cli("status", str(self.page)).stdout)
        self.assertEqual((st["approved"], st["approved_at"], [m["note"] for m in st["unanswered"]]), (False, None, ["stop"]))

    def test_second_open_of_a_session_exits_4(self):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID="s-1", CLAUDE_PID=str(os.getpid()))
        first = self.start_cli("open", str(self.page), "--no-open", env=env)
        wait_until(self.waiting)
        second = self.start_cli("open", str(self.page), "--no-open", env=env)
        code, out, err = self.finish(first)
        self.assertEqual((code, out), (4, b""))
        self.assertIn(b"newer open", err)
        self.give_back(note="once")
        self.assertEqual(json.loads(self.finish(second)[1])["note"], "once")

    def hook(self, event, sid="s-1", **data):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=sid, CLAUDE_PID=str(os.getpid()))
        r = subprocess.run([str(SCRIPTS / "session-hook"), event], env=env, timeout=20, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, input=json.dumps(dict(data, session_id=sid)).encode())
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))

    def test_hook_updates_session(self):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID="s-1", CLAUDE_PID=str(os.getpid()))
        p = self.start_cli("open", str(self.page), "--no-open", env=env)
        wait_until(self.waiting)
        self.give_back(note="q")
        self.finish(p)
        claude = lambda: self.page_info()["claude"]  # noqa: E731
        self.assertEqual(claude(), "thinking")
        self.hook("Stop", background_tasks=[{"type": "subagent", "status": "running"}])
        self.assertEqual(claude(), "thinking")
        self.hook("Stop", background_tasks=[{"type": "shell", "status": "running"}, {"type": "monitor", "status": "running"}])
        self.assertEqual(claude(), "away")
        self.hook("UserPromptSubmit")
        self.hook("SessionStart", source="compact")
        self.assertEqual(claude(), "thinking")
        self.run_cli("stop")
        self.hook("Interrupt")  # with no daemon running, the hook updates the file itself
        with open(self.state / "sessions" / "s-1.json", encoding="utf-8") as fh:
            self.assertFalse(json.load(fh)["busy"])

    def test_hook_ignores_other_sessions(self):
        self.hook("Stop", sid="other")
        self.assertFalse(self.state.exists())

    def test_result_command(self):
        self.assertEqual(self.run_cli("result", str(self.page)).returncode, 1)
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        self.give_back()
        self.finish(p)
        res = self.run_cli("result", str(self.page))
        self.assertEqual((res.returncode, json.loads(res.stdout)["round"]), (0, 1))

    def test_fresh_flag(self):
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        self.give_back()
        self.finish(p)
        self.start_cli("open", str(self.page), "--no-open", "--fresh")
        wait_until(lambda: (self.page_info() or {}).get("last_action", "") is None and self.waiting())
        self.assertEqual(self.run_cli("result", str(self.page)).returncode, 1)

    def test_open_missing_file_exit_2(self):
        res = self.run_cli("open", str(self.dir / "nope.html"), "--no-open")
        self.assertEqual(res.returncode, 2)
        self.assertIn("nope.html", res.stderr.decode("utf-8"))

    def test_browser_opened_only_without_tab(self):
        opened = self.dir / "opened"
        p1 = self.start_cli("open", str(self.page))
        wait_until(self.waiting)
        lines = opened.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("/p/%s/a.html" % page_id(self.page), lines[0])
        close, events = open_stream(self.api() + "/events")
        self.closers.append(close)
        wait_until(lambda: (self.page_info() or {}).get("tabs") == 1)
        p2 = self.start_cli("open", str(self.page))
        time.sleep(1.0)
        self.give_back()
        r1, r2 = self.finish(p1), self.finish(p2)
        self.assertEqual(len(opened.read_text().splitlines()), 1)
        for code, _, err in (r1, r2):
            self.assertEqual(code, 0)
            self.assertIn("Local page: ", err.decode("utf-8"))

    def test_concurrent_first_open_one_daemon(self):
        start = free_range(2)
        env = dict(self.env, LOCAL_PAGE_PORT="%d-%d" % (start, start + 1))
        ps = [self.start_cli("open", str(self.page), "--no-open", env=env) for _ in range(2)]
        info = wait_until(lambda: json.loads((self.state / "daemon.json").read_text())
                          if (self.state / "daemon.json").exists() else None)
        port = info["port"]
        wait_until(lambda: (self.page_info(port=port) or {}).get("waiting"))
        time.sleep(1.0)
        self.give_back(port=port)
        for p in ps:
            code, out, err = self.finish(p)
            self.assertEqual((code, json.loads(out)["round"]), (0, 1), err)
        answering = []
        for p in (start, start + 1):
            try:
                answering.append(json.loads(http("GET", self.base(p) + "/_lp/api/health", timeout=2)[2])["pid"])
            except OSError:
                pass
        self.assertEqual(answering, [info["pid"]])
        self.run_cli("stop", env=env)

    def test_wait_survives_daemon_restart(self):
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        old = json.loads((self.state / "daemon.json").read_text())["pid"]
        token = json.loads((self.state / "daemon.json").read_text())["token"]
        http("POST", self.base() + "/_lp/api/stop", headers={"X-Local-Page-Token": token})

        def new_pid():
            try:
                pid = json.loads((self.state / "daemon.json").read_text())["pid"]
            except (OSError, ValueError):
                return None
            return pid if pid != old else None
        wait_until(new_pid)
        wait_until(self.waiting)
        self.give_back()
        code, out, err = self.finish(p)
        self.assertEqual((code, json.loads(out)["round"]), (0, 1), err)

    def test_open_utf8_under_c_locale(self):
        env = dict(self.env, LANG="C", LC_ALL="C")
        env.pop("PYTHONUTF8", None)
        env.pop("PYTHONIOENCODING", None)
        page = self.dir / "判断.html"
        page.write_text("<p>判断</p>", encoding="utf-8")
        p = self.start_cli("open", str(page), "--no-open", env=env)
        wait_until(lambda: self.waiting(page))
        self.give_back(note="了解", page=page)
        code, out, err = self.finish(p)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.decode("utf-8"))["note"], "了解")

    def test_list_and_stop(self):
        p = self.start_cli("open", str(self.page), "--no-open")
        wait_until(self.waiting)
        res = self.run_cli("list")
        self.assertEqual(res.returncode, 0)
        self.assertIn(str(self.page.resolve()), res.stdout.decode("utf-8"))
        self.assertEqual(self.run_cli("stop").returncode, 0)
        with self.assertRaises(OSError):
            http("GET", self.base() + "/_lp/api/health", timeout=2)
        p.kill()

    def test_no_free_port_exit_3(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", self.port))
            s.listen()
            res = self.run_cli("open", str(self.page), "--no-open")
        self.assertEqual(res.returncode, 3, res.stderr)


class EnsureDaemonTest(unittest.TestCase):
    """ensure_daemon against a stand-in daemon that only answers /health and records other requests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "state"
        self.calls = []
        calls = self.calls

        class Fake(BaseHTTPRequestHandler):
            version = "99.0.0"

            def do_GET(self):
                body = json.dumps({"version": Fake.version, "pid": 1, "port": self.server.server_address[1]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                calls.append(self.path)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass
        self.fake = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.port = self.fake.server_address[1]
        write_json(self.root / "daemon.json", {"port": self.port, "pid": 1, "version": Fake.version, "token": "t"})
        self.env = mock.patch.dict(os.environ, {"LOCAL_PAGE_STATE_DIR": str(self.root),
                                                "LOCAL_PAGE_PORT": str(free_port()), "PYTHONDONTWRITEBYTECODE": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.fake.shutdown()
        self.fake.server_close()
        info = json.loads((self.root / "daemon.json").read_text()) if (self.root / "daemon.json").exists() else {}
        if info.get("port") not in (None, self.port):  # a real daemon was started: stop it
            subprocess.run([sys.executable, str(ENTRY), "stop"], env=dict(os.environ, LOCAL_PAGE_STATE_DIR=str(self.root)),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        self.tmp.cleanup()

    def test_newer_daemon_is_kept(self):
        self.assertEqual(cli.ensure_daemon(self.root), "http://localhost:%d" % self.port)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
