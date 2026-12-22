"""Helpers shared by the local-page tests."""
import http.client as httpclient
import json
import queue
import socket
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from local_page.server import make_server  # noqa: E402
from local_page.store import Store  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(root: Path):
    server = make_server(Store(root), [free_port()])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://localhost:%d" % server.port


def stop_server(server) -> None:
    server.shutdown()
    server.server_close()


def http(method, url, body=None, headers=None, timeout=10):
    """Send one request with the path exactly as given; returns (status, headers, body bytes)."""
    u = urlsplit(url)
    headers = dict(headers or {})
    if not any(k.lower() == "host" for k in headers):
        headers["Host"] = u.netloc
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    host = "127.0.0.1" if u.hostname == "localhost" else u.hostname
    conn = httpclient.HTTPConnection(host, u.port, timeout=timeout)
    try:
        path = u.path + ("?" + u.query if u.query else "")
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


def open_stream(url):
    """Open a server-sent event stream; returns (close function, queue of (event, data))."""
    u = urlsplit(url)
    conn = httpclient.HTTPConnection("127.0.0.1", u.port)
    conn.request("GET", u.path + ("?" + u.query if u.query else ""), headers={"Host": u.netloc, "Accept": "text/event-stream"})
    sock = conn.sock
    resp = conn.getresponse()
    events = queue.Queue()

    def reader():
        name = None
        try:
            for raw in resp:
                line = raw.decode("utf-8").rstrip("\r\n")
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    events.put((name, json.loads(line[6:])))
        except Exception:
            pass

    threading.Thread(target=reader, daemon=True).start()

    def close():
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()
    return close, events


def next_event(events, name, timeout=3.0, where=None):
    """First event called name (and matching where(data)) within timeout, else None."""
    import time
    end = time.time() + timeout
    while time.time() < end:
        try:
            ev, data = events.get(timeout=max(0.01, end - time.time()))
        except queue.Empty:
            return None
        if ev == name and (where is None or where(data)):
            return data
    return None
