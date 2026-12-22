"""The daemon's HTTP server: pages, assets, the db stand-in API and registration."""
import html
import json
import os
import queue
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit

from . import __version__
from .inject import inject
from .store import SAFE_ID, Store

CLIENT_JS = Path(__file__).resolve().parent / "client.js"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
ASSET_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".svg": "image/svg+xml", ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".pdf": "application/pdf", ".csv": "text/csv; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
}

_PAGE = re.compile(r"^/p/([^/]+)/(.+)$")
_API_PAGE = re.compile(r"^/_lp/api/pages/([^/]+)(/.*)?$")


class EventHub:
    """Per-page fan-out of server-sent events."""

    def __init__(self):
        self.lock = threading.Lock()
        self.subs = {}  # type: Dict[str, List[queue.Queue]]

    def subscribe(self, pid: str) -> "queue.Queue":
        q = queue.Queue()
        with self.lock:
            self.subs.setdefault(pid, []).append(q)
        return q

    def unsubscribe(self, pid: str, q: "queue.Queue") -> None:
        with self.lock:
            lst = self.subs.get(pid, [])
            if q in lst:
                lst.remove(q)

    def publish(self, pid: str, event: str, data: dict) -> None:
        with self.lock:
            lst = list(self.subs.get(pid, []))
        for q in lst:
            q.put((event, data))

    def count(self, pid: str) -> int:
        with self.lock:
            return len(self.subs.get(pid, []))


class LocalPageServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, store: Store):
        super().__init__(addr, Handler)
        self.store = store
        self.hub = EventHub()
        self.port = self.server_address[1]

    def page_url(self, meta: dict) -> str:
        return "http://localhost:%d/p/%s/%s" % (self.port, meta["id"], quote(Path(meta["path"]).name))

    def is_waiting(self, pid: str) -> bool:
        return False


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

    def _dispatch(self):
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
            if not CLIENT_JS.exists():
                return self._error(404, "client.js missing")
            return self._send(200, CLIENT_JS.read_bytes(), ASSET_TYPES[".js"])
        if method == "GET" and path == "/_lp/api/health":
            return self._json(200, {"version": __version__, "pid": os.getpid(), "port": self.server.port})
        if path == "/_lp/api/pages":
            if method == "GET":
                return self._json(200, {"pages": [self.page_info(p) for p in self.server.store.pages()]})
            if method == "POST":
                return self.register()
        if method == "POST" and path == "/_lp/api/stop":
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
        return self._error(404, "not found")

    def page_info(self, page: dict) -> dict:
        page = dict(page)
        page["url"] = self.server.page_url(page)
        page["waiting"] = self.server.is_waiting(page["id"])
        page["tabs"] = self.server.hub.count(page["id"])
        return page

    def register(self):
        body = self._body() or {}
        p = Path(str(body.get("path") or "")).expanduser()
        if not body.get("path") or not p.is_file():
            return self._error(400, "no such file: %s" % body.get("path"))
        meta = self.server.store.register(p, body.get("title") or None, bool(body.get("fresh")))
        return self._json(200, {"id": meta["id"], "url": self.server.page_url(meta),
                                "tabs": self.server.hub.count(meta["id"])})

    def serve_page(self, pid: str, rest: str):
        meta = self.server.store.meta(pid)
        if not meta:
            return self._error(404, "unknown page")
        page = Path(meta["path"])
        if rest == page.name:
            try:
                text = page.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                return self._send(404, ("Page file not found: %s\n" % page).encode("utf-8"))
            return self._send(200, inject(text).encode("utf-8"), "text/html; charset=utf-8")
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
            state = "Claude is waiting" if info["waiting"] else (info["last_action"] or "new")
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
