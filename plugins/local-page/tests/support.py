"""Helpers shared by the local-page tests."""
import http.client as httpclient
import json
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
