"""The daemon's HTTP server: pages, assets, the db stand-in API, the conversation (return, wait, replies),
Claude's state and live events."""
import hmac
import html
import json
import os
import queue
import re
import secrets
import select
import shlex
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit

from . import __version__, proc
from .inject import CLIENT_TAG, inject
from .store import SAFE_ID, Store, now_iso, read_json, write_json

CLIENT_JS = [Path(__file__).resolve().parent / name for name in ("client.js", "chat.js")]  # served as one script
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
ASSET_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".svg": "image/svg+xml", ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".pdf": "application/pdf", ".csv": "text/csv; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
}

_PAGE = re.compile(r"^/p/([^/]+)/(.+)$")
_API_PAGE = re.compile(r"^/_lp/api/pages/([^/]+)(/.*)?$")
WAIT_GRACE = 5.0     # a page still counts as "Claude is waiting" this long after a wait request ends
PING_EVERY = 15.0
ALIVE_TTL = 3.0      # how long a check that a session's process still runs is reused
HOOKLESS_THINKING = 600.0  # a session none of whose hooks was heard is not shown as thinking for longer than this
TAB_TTL = 150.0      # a hidden tab (no event stream) still counts as open this long after its last heartbeat


class EventHub:
    """Per-page fan-out of server-sent events."""

    def __init__(self):
        self.lock = threading.Lock()
        self.subs = {}    # type: Dict[str, List[queue.Queue]]
        self.tab_of = {}  # type: Dict[queue.Queue, str]

    def subscribe(self, pid: str, tab: Optional[str] = None) -> "queue.Queue":
        q = queue.Queue()
        with self.lock:
            self.subs.setdefault(pid, []).append(q)
            self.tab_of[q] = tab or "stream-%d" % id(q)
        return q

    def unsubscribe(self, pid: str, q: "queue.Queue") -> None:
        with self.lock:
            lst = self.subs.get(pid, [])
            if q in lst:
                lst.remove(q)
            self.tab_of.pop(q, None)

    def tabs(self, pid: str) -> set:
        with self.lock:
            return {self.tab_of[q] for q in self.subs.get(pid, [])}

    def close_tab(self, pid: str, tab: str) -> None:
        with self.lock:
            lst = [q for q in self.subs.get(pid, []) if self.tab_of.get(q) == tab]
        for q in lst:
            q.put((None, None))

    def publish(self, pid: str, event: str, data: dict) -> None:
        with self.lock:
            lst = list(self.subs.get(pid, []))
        for q in lst:
            q.put((event, data))

    def count(self, pid: str) -> int:
        with self.lock:
            return len(self.subs.get(pid, []))

    def pids(self) -> List[str]:
        with self.lock:
            return [pid for pid, lst in self.subs.items() if lst]

    def close_all(self) -> None:
        with self.lock:
            lst = [q for qs in self.subs.values() for q in qs]
        for q in lst:
            q.put((None, None))


class LocalPageServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, store: Store):
        self.closed = threading.Event()  # set before binding: a failed bind calls server_close()
        self.hub = EventHub()
        super().__init__(addr, Handler)
        self.store = store
        self.port = self.server_address[1]
        self.token = secrets.token_urlsafe(24)  # in daemon.json (mode 0600): only the CLI may register or stop
        self.cond = threading.Condition()
        self.waiters = {}       # type: Dict[str, int]
        self.wait_key = {}      # type: Dict[tuple, str]  (page, session) -> the key of its newest `open`
        self.wait_ended = {}    # type: Dict[str, float]
        self.seen_mtime = {}    # type: Dict[str, int]  page file mtime last reported to its tabs
        self.tab_seen = {}      # type: Dict[str, Dict[str, float]]  heartbeats of hidden tabs
        self.shown = {}         # type: Dict[str, str]  what the tabs of a page were last told Claude is doing
        self.alive_seen = {}    # type: Dict[tuple, tuple]  (pid, start) -> (checked at, alive)
        self.last_request = time.time()
        threading.Thread(target=self._watch, daemon=True).start()

    def server_close(self):
        self.closed.set()
        self.hub.close_all()
        super().server_close()

    def any_waiter(self) -> bool:
        with self.cond:
            return any(self.waiters.values())

    def file_mtime(self, pid: str) -> Optional[int]:
        meta = self.store.meta(pid)
        try:
            return os.stat(meta["path"]).st_mtime_ns if meta else None
        except OSError:
            return None

    def state(self, pid: str) -> dict:
        """The page's state for its tabs; "mtime" (a string: too long for a JS number) lets a tab that
        reconnects, e.g. after a daemon restart, see that the file changed since it loaded it."""
        last = self.store.last_result(pid)
        mtime = self.file_mtime(pid)
        version = None if mtime is None else str(mtime)
        return {"waiting": self.is_waiting(pid), "round": self.store.current_round(pid),
                "last_action": last and last.get("action"), "last_returned_at": last and last.get("returned_at"),
                "mtime": version, "rev": self.store.rev(pid), "approval": self.store.approval(pid, version),
                "claude": self.claude(pid)}

    def wait_over(self, pid: str, q: Dict[str, str], ready: bool) -> str:
        """Why the wait of a CLI (its query q) must end without a result, or "". ready: a result is there to take, so
        look at the Claude process now. A 0.1.x CLI sends none of these fields."""
        if q.get("key") and self.wait_key.setdefault((pid, q.get("session")), q["key"]) != q["key"]:
            return "a newer open of this page in the same session took over"
        if q.get("pid") and not self.alive({"pid": int(q["pid"]), "start": q.get("start")}, ready):
            return "the Claude process that started this wait is gone"
        return ""

    def alive(self, rec: dict, now_exactly: bool = False) -> bool:
        if not rec.get("pid"):
            return True  # not known: only SessionEnd can tell
        key, now = (rec["pid"], rec.get("start")), time.time()
        at, ok = self.alive_seen.get(key, (0.0, False))
        if now_exactly or now - at > ALIVE_TTL:
            start = proc.start_time(rec["pid"])
            ok = bool(start) and start == (rec.get("start") or start)
            self.alive_seen[key] = (now, ok)
        return ok

    def claude(self, pid: str) -> dict:
        """What the Claude session that opened the page is doing: "waiting" on this page; "thinking" (in a turn);
        "away" (at its prompt); "gone"; "unknown" (not opened by Claude Code, or its hooks are not loaded)."""
        rec = self.store.session((self.store.meta(pid) or {}).get("session"))
        if self.is_waiting(pid):
            return {"status": "waiting"}
        if rec is None:
            return {"status": "unknown"}
        if rec["ended"] or not self.alive(rec):
            cd = "cd %s && " % shlex.quote(rec["cwd"]) if rec.get("cwd") else ""
            return {"status": "gone", "resume": cd + "claude --resume " + rec["id"]}
        if not rec["busy"]:
            return {"status": "away"}
        elapsed = max(0.0, time.time() - rec["since"])
        if not rec["hooked"] and elapsed > HOOKLESS_THINKING:
            return {"status": "unknown"}
        return {"status": "thinking", "elapsed": round(elapsed, 1)}

    def publish_state(self, pid: str) -> None:
        state = self.state(pid)
        self.shown[pid] = state["claude"]["status"]
        self.hub.publish(pid, "state", state)

    def _watch(self):
        """Every second: tell the tabs of a page when its file changed (not when it is gone); report changes of
        what Claude is doing."""
        while not self.closed.wait(1.0):
            for pid in self.hub.pids():
                mtime = self.file_mtime(pid)
                seen = self.seen_mtime.get(pid)
                if mtime is not None and seen is not None and mtime != seen:
                    self.seen_mtime[pid] = mtime
                    self.hub.publish(pid, "reload", {"mtime": str(mtime)})
                if self.shown.get(pid) != self.claude(pid)["status"]:
                    self.publish_state(pid)

    def tab_count(self, pid: str) -> int:
        """Open tabs of the page: those with an event stream, and hidden ones that sent a heartbeat lately."""
        now = time.time()
        with self.cond:
            fresh = {t for t, ts in self.tab_seen.get(pid, {}).items() if now - ts < TAB_TTL}
        return len(self.hub.tabs(pid) | fresh)

    def page_url(self, meta: dict) -> str:
        return "http://localhost:%d/p/%s/%s" % (self.port, meta["id"], quote(Path(meta["path"]).name))

    def is_waiting(self, pid: str) -> bool:
        with self.cond:
            return self.waiters.get(pid, 0) > 0 or time.time() - self.wait_ended.get(pid, 0) < WAIT_GRACE


def make_server(store: Store, ports: List[int]) -> LocalPageServer:
    last = None
    for port in ports:
        try:
            return LocalPageServer(("127.0.0.1", port), store)
        except OSError as e:
            last = e
    raise OSError("no free port among %s: %s" % (ports, last))


class Handler(BaseHTTPRequestHandler):
    server_version = "local-page/" + __version__
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep stderr quiet; the daemon log is for errors only
        pass

    # ---- plumbing ----
    def _send(self, status: int, body: bytes = b"", ctype: str = "text/plain; charset=utf-8", headers=None):
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if status != 204 and self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj: Any, headers=None):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", headers)

    def _error(self, status: int, msg: str):
        self._json(status, {"error": msg})

    def _body(self) -> Any:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw.decode("utf-8")) if raw else None

    def _host_ok(self) -> bool:
        host = self.headers.get("Host") or ""
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        return name in LOCAL_HOSTS

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or origin == "http://" + (self.headers.get("Host") or "")

    def _token_ok(self) -> bool:
        return hmac.compare_digest(self.headers.get("X-Local-Page-Token") or "", self.server.token)

    def _dispatch(self):
        self.server.last_request = time.time()
        if not self._host_ok():
            return self._error(403, "forbidden host")
        if self.command in ("POST", "PUT", "DELETE") and not self._origin_ok():
            return self._error(403, "forbidden origin")
        path = unquote(urlsplit(self.path).path)
        try:
            return self.route(self.command, path)
        except (ValueError, UnicodeDecodeError) as e:
            return self._error(400, "bad request: %s" % e)

    do_GET = do_POST = do_PUT = do_DELETE = _dispatch

    # ---- routes ----
    def route(self, method: str, path: str):
        if method == "GET" and path == "/":
            return self.index()
        if method == "GET" and path == "/_lp/client.js":
            return self._send(200, b"\n".join(p.read_bytes() for p in CLIENT_JS), ASSET_TYPES[".js"])
        if method == "GET" and path == "/_lp/api/health":
            return self._json(200, {"version": __version__, "pid": os.getpid(), "port": self.server.port})
        if path == "/_lp/api/pages":
            if method == "GET":
                return self._json(200, {"pages": [self.page_info(p) for p in self.server.store.pages()]})
            if method == "POST":
                if not self._token_ok():
                    return self._error(403, "token required")
                return self.register()
        if method == "POST" and path == "/_lp/api/session-event":
            if not self._token_ok():
                return self._error(403, "token required")
            return self.session_event()
        if method == "POST" and path == "/_lp/api/stop":
            if not self._token_ok():
                return self._error(403, "token required")
            self._send(204)
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return None
        m = _PAGE.match(path)
        if m and method == "GET":
            return self.serve_page(m.group(1), m.group(2))
        m = _API_PAGE.match(path)
        if m:
            meta = self.server.store.meta(m.group(1))
            if not meta:
                return self._error(404, "unknown page")
            return self.page_api(method, meta, m.group(2) or "")
        return self._error(404, "not found")

    def page_api(self, method: str, meta: dict, rest: str):
        parts = rest.strip("/").split("/") if rest.strip("/") else []
        if parts and parts[0] == "db":
            return self.db_api(method, meta["id"], parts[1:])
        if parts == ["return"] and method == "POST":
            return self.do_return(meta)
        if parts == ["wait"] and method == "GET":
            return self.do_wait(meta["id"])
        if parts == ["thread"] and method == "GET":
            return self._json(200, self.server.store.thread(meta["id"]))
        if parts == ["events"] and method == "GET":
            return self.do_events(meta["id"])
        if parts == ["tab"] and method == "POST":
            return self.do_tab(meta["id"])
        return self._error(404, "not found")

    def _query(self) -> Dict[str, str]:
        from urllib.parse import parse_qs
        return {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def do_return(self, meta: dict):
        body = self._body() or {}
        action = body.get("action")
        if action not in ("return", "approve", "unapprove"):
            return self._error(400, "action must be return, approve or unapprove")
        srv, pid = self.server, meta["id"]
        mtime = body.get("mtime") or srv.file_mtime(pid)  # the version the reader saw
        result = {
            "format": "local-page/v1", "page": meta["title"], "path": meta["path"], "url": srv.page_url(meta),
            "action": action, "note": str(body.get("note") or ""), "returned_at": now_iso(), "skipped_unread": 0,
            "payload": body.get("payload"), "db": srv.store.db_dump(pid),
            "page_mtime": None if mtime is None else str(mtime),
        }
        rnd = srv.store.add_result(pid, result)
        with srv.cond:
            srv.cond.notify_all()
        srv.publish_state(pid)
        return self._json(200, {"round": rnd})

    def _client_gone(self) -> bool:
        """The other end closed the connection (a waiting CLI was killed)."""
        try:
            return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def do_wait(self, pid: str):
        q = self._query()
        after = int(q.get("after", "-1"))
        timeout = min(max(float(q.get("timeout", "50")), 0.0), 55.0)
        srv, store = self.server, self.server.store
        deadline = time.time() + timeout
        result, gone, over = None, False, ""
        with srv.cond:
            srv.waiters[pid] = srv.waiters.get(pid, 0) + 1
            try:
                if after < 0:
                    after = store.read(pid)  # what was not delivered yet, then every round from now on
                while result is None:
                    # before taking a result: a dead CLI, or one whose Claude died, must not swallow it
                    gone = self._client_gone()
                    over = "" if gone else srv.wait_over(pid, q, store.current_round(pid) > after)
                    result = None if gone or over else store.take_result(pid, after)
                    remaining = deadline - time.time()
                    if gone or over or result is not None or remaining <= 0:
                        break
                    srv.cond.wait(min(remaining, 1.0))
            finally:
                srv.waiters[pid] -= 1
                # a CLI whose poll timed out asks again at once; one that got its answer, or died, does not
                srv.wait_ended[pid] = 0 if gone or over or result is not None else time.time()
        if gone:
            self.close_connection = True
            return None
        if over:
            return self._error(410, over)
        if result is not None:
            sid = (store.meta(pid) or {}).get("session")
            if sid:
                store.session_event(sid, "delivered", time.time())
            srv.publish_state(pid)
        if result is None:
            # the round this wait covered, fixed under the lock: a return landing after it is the next poll's
            return self._send(204, headers={"X-Local-Page-Round": str(after)})
        return self._json(200, result)

    def do_events(self, pid: str):
        srv = self.server
        mtime = srv.file_mtime(pid)
        if mtime is not None:
            srv.seen_mtime.setdefault(pid, mtime)
        q = srv.hub.subscribe(pid, self._query().get("tab"))
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            q.put(("state", srv.state(pid)))
            while True:
                try:
                    event, data = q.get(timeout=PING_EVERY)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if event is None:
                    break
                msg = "event: %s\ndata: %s\n\n" % (event, json.dumps(data, ensure_ascii=False))
                self.wfile.write(msg.encode("utf-8"))
                self.wfile.flush()
        except OSError:
            pass
        finally:
            srv.hub.unsubscribe(pid, q)

    def do_tab(self, pid: str):
        """A tab's heartbeat while it is hidden (it closes its event stream then), or its goodbye when it unloads."""
        body = self._body() or {}
        tab = str(body.get("tab") or "")
        if not SAFE_ID.match(tab):
            return self._error(400, "bad tab id")
        srv = self.server
        with srv.cond:
            seen = srv.tab_seen.setdefault(pid, {})
            now = time.time()
            for t in [t for t, ts in seen.items() if now - ts >= TAB_TTL]:
                del seen[t]
            if body.get("gone"):
                seen.pop(tab, None)
            else:
                seen[tab] = now
        if body.get("gone"):
            srv.hub.close_tab(pid, tab)
            end = time.time() + 1.0  # let the closed stream unregister, so the next count is right
            while tab in srv.hub.tabs(pid) and time.time() < end:
                time.sleep(0.01)
        return self._send(204)

    def page_info(self, page: dict) -> dict:
        page = dict(page)
        page["url"] = self.server.page_url(page)
        page["waiting"] = self.server.is_waiting(page["id"])
        page["claude"] = self.server.claude(page["id"])["status"]
        page["tabs"] = self.server.tab_count(page["id"])
        return page

    def register(self):
        body = self._body() or {}
        p = Path(str(body.get("path") or "")).expanduser()
        if not body.get("path") or not p.is_file():
            return self._error(400, "no such file: %s" % body.get("path"))
        srv, reply = self.server, str(body.get("reply") or "").strip()
        session = body.get("session") or {}
        meta = srv.store.register(p, body.get("title") or None, bool(body.get("fresh")), session)
        if session.get("id") and body.get("key"):  # one wait per page and session: two would both get the next return
            with srv.cond:
                srv.wait_key[(meta["id"], session["id"])] = body["key"]
                srv.cond.notify_all()
        if reply:
            srv.store.add_reply(meta["id"], reply)
        srv.publish_state(meta["id"])
        return self._json(200, {"id": meta["id"], "url": self.server.page_url(meta),
                                "tabs": self.server.tab_count(meta["id"])})

    def session_event(self):
        """What a Claude Code hook reported (session-hook): the session's turn began or ended, or the session did."""
        body = self._body() or {}
        srv, sid = self.server, str(body.get("session") or "")
        if srv.store.session_event(sid, str(body.get("event")), float(body.get("at") or 0), bool(body.get("busy")),
                                   body.get("proc")):
            for pid in srv.hub.pids():
                if (srv.store.meta(pid) or {}).get("session") == sid:
                    srv.publish_state(pid)
        return self._send(204)

    def serve_page(self, pid: str, rest: str):
        meta = self.server.store.meta(pid)
        if not meta:
            return self._error(404, "unknown page")
        page = Path(meta["path"])
        if rest == page.name:
            try:
                mtime = os.stat(str(page)).st_mtime_ns
                text = page.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                return self._send(404, ("Page file not found: %s\n" % page).encode("utf-8"))
            tag = CLIENT_TAG.replace("></script>", ' data-mtime="%d"></script>' % mtime)
            return self._send(200, inject(text, tag).encode("utf-8"), "text/html; charset=utf-8")
        parts = rest.split("/")
        if any(not c or c.startswith(".") for c in parts):
            return self._error(404, "not found")
        base = page.parent.resolve()
        target = (base / rest).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return self._error(404, "not found")
        ctype = ASSET_TYPES.get(target.suffix.lower())
        if not ctype or not target.is_file():
            return self._error(404, "not found")
        return self._send(200, target.read_bytes(), ctype)

    def db_api(self, method: str, pid: str, parts: List[str]):
        store, hub = self.server.store, self.server.hub
        if len(parts) == 1 and method == "GET" and SAFE_ID.match(parts[0]):
            return self._json(200, {"docs": store.db_list(pid, parts[0])})
        if len(parts) != 2 or not all(SAFE_ID.match(x) for x in parts):
            return self._error(400, "bad collection or document id")
        coll, doc = parts
        if method == "PUT":
            data = self._body()
            if not isinstance(data, dict):
                return self._error(400, "document must be a JSON object")
            kind = "modified" if doc in store.db_list(pid, coll) else "added"
            store.db_set(pid, coll, doc, data)
            hub.publish(pid, "db", {"collection": coll, "changes": [{"type": kind, "id": doc, "data": data}]})
            return self._send(204)
        if method == "DELETE":
            old = store.db_list(pid, coll).get(doc)
            if store.db_delete(pid, coll, doc):
                hub.publish(pid, "db", {"collection": coll, "changes": [{"type": "removed", "id": doc, "data": old}]})
            return self._send(204)
        return self._error(405, "method not allowed")

    def index(self):
        rows = []
        for p in self.server.store.pages():
            info = self.page_info(p)
            state = "approved" if info["approved"] else (info["last_action"] or "new")
            if info["waiting"]:
                state = "Claude is waiting" + (" (approved)" if info["approved"] else "")
            rows.append("<tr><td><a href=\"%s\">%s</a></td><td><code>%s</code></td><td>%s</td><td>%s</td></tr>" % (
                html.escape(info["url"]), html.escape(info["title"]), html.escape(info["path"]),
                html.escape(state), html.escape(info["last_returned_at"] or "")))
        body = ("<!doctype html><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>local pages</title><style>body{font:15px/1.5 system-ui,sans-serif;margin:24px}"
                "table{border-collapse:collapse}td,th{padding:6px 10px;border-bottom:1px solid #ccc;text-align:left}"
                "@media(prefers-color-scheme:dark){body{background:#15181c;color:#e5e9ee}a{color:#8fb0ee}}</style>"
                "<h1>local pages</h1><table><tr><th>Page</th><th>File</th><th>State</th><th>Last return</th></tr>%s</table>"
                % "".join(rows))
        return self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")


def serve_daemon(root: Path, ports: List[int], idle_seconds: float = 12 * 3600) -> int:
    """Run the daemon until /_lp/api/stop or until idle; record its port in root/daemon.json."""
    root = Path(root)
    store = Store(root)
    server = make_server(store, ports)
    info = root / "daemon.json"
    write_json(info, {"port": server.port, "pid": os.getpid(), "version": __version__, "token": server.token})
    stop = threading.Event()

    def housekeeping():
        last_prune = 0.0
        while not stop.wait(min(1.0, idle_seconds)):
            now = time.time()
            if now - last_prune > 3600:
                store.prune(now)
                last_prune = now
            if now - server.last_request > idle_seconds and not server.any_waiter():
                server.shutdown()
                return

    threading.Thread(target=housekeeping, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop.set()
        server.server_close()
        current = read_json(info) or {}
        if current.get("pid") == os.getpid():
            try:
                info.unlink()
            except OSError:
                pass
    return 0
