"""local-page command: register a page with the daemon, open it, and wait for the reader's answer."""
import argparse
import fcntl
import http.client
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple
from urllib.parse import urlencode, urlsplit

from . import __version__, proc
from .store import Store, default_root, page_id, read_json

ENTRY = Path(__file__).resolve().parent.parent / "local-page"
DEFAULT_PORTS = list(range(47900, 47920))
WAIT_SECONDS = 50


class DaemonError(Exception):
    pass


def parse_ports(spec: Optional[str]) -> List[int]:
    if not spec:
        return list(DEFAULT_PORTS)
    if "-" in spec:
        lo, hi = (int(x) for x in spec.split("-", 1))
        if hi < lo:
            raise ValueError("bad port range: %s" % spec)
        return list(range(lo, hi + 1))
    return [int(spec)]


def request(method: str, url: str, body: Any = None, timeout: float = 5.0,
            token: Optional[str] = None) -> Tuple[int, dict, bytes]:
    """One HTTP request to the daemon on 127.0.0.1; raises OSError when it cannot be reached."""
    u = urlsplit(url)
    headers = {"Host": u.netloc}
    if token:
        headers["X-Local-Page-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn = http.client.HTTPConnection("127.0.0.1", u.port, timeout=timeout)
    try:
        conn.request(method, u.path + ("?" + u.query if u.query else ""), body=data, headers=headers)
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    except (http.client.HTTPException, ValueError) as e:
        raise OSError(str(e))
    finally:
        conn.close()


def health(base: str) -> Optional[dict]:
    try:
        st, _, body = request("GET", base + "/_lp/api/health", timeout=1.0)
        return json.loads(body) if st == 200 else None
    except (OSError, ValueError):
        return None


def version_key(v: str) -> Tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def daemon_token(root: Path) -> str:
    return (read_json(root / "daemon.json") or {}).get("token") or ""


def running_daemon(root: Path) -> Optional[str]:
    info = read_json(root / "daemon.json")
    if not info:
        return None
    base = "http://localhost:%d" % info["port"]
    return base if health(base) else None


def ensure_daemon(root: Path) -> str:
    """Base URL of a daemon of this version or newer, starting one if needed (one at a time, under a file lock).

    An older daemon is replaced; a newer one is kept, so that two CLI versions waiting at once do not keep
    stopping each other's daemon (the wait protocol is the same across versions)."""
    root.mkdir(parents=True, exist_ok=True)
    with open(str(root / "daemon.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        info = read_json(root / "daemon.json")
        if info:
            base = "http://localhost:%d" % info["port"]
            h = health(base)
            if h and version_key(h.get("version", "0")) >= version_key(__version__):
                return base
            if h:
                try:
                    request("POST", base + "/_lp/api/stop", token=info.get("token"))
                except OSError:
                    pass
                end = time.time() + 5
                while time.time() < end and health(base):
                    time.sleep(0.05)
        with open(str(root / "daemon.log"), "ab") as log:
            proc = subprocess.Popen([sys.executable, str(ENTRY), "_serve"], start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        end = time.time() + 5
        while time.time() < end:
            info = read_json(root / "daemon.json")
            if info and info.get("pid") == proc.pid:
                base = "http://localhost:%d" % info["port"]
                if health(base):
                    return base
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        raise DaemonError("could not start the local-page daemon; see %s" % (root / "daemon.log"))


def open_browser(url: str) -> bool:
    """Ask something to open url in a browser; True if a command ran successfully. Never raises."""
    cmds = []
    if os.environ.get("LOCAL_PAGE_OPEN_CMD"):
        cmds.append(shlex.split(os.environ["LOCAL_PAGE_OPEN_CMD"]))
    elif shutil.which("herdr-open"):
        cmds.append(["herdr-open"])
    elif sys.platform == "darwin" and shutil.which("open"):
        cmds.append(["open"])
    elif (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and shutil.which("xdg-open"):
        cmds.append(["xdg-open"])
    for cmd in cmds:
        try:
            return subprocess.run(cmd + [url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=15).returncode == 0
        except (OSError, subprocess.SubprocessError, ValueError):
            return False
    return False


def emit(result: dict) -> None:
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def err(msg: str) -> None:
    sys.stderr.buffer.write(("%s\n" % msg).encode("utf-8"))
    sys.stderr.buffer.flush()


def claude_process() -> Optional[dict]:
    """The Claude Code process this command (or hook) belongs to, from the environment it sets."""
    pid = os.environ.get("CLAUDE_PID") or ""
    if not pid.isdigit():
        return None
    return {"pid": int(pid), "start": proc.start_time(int(pid)), "cwd": proc.cwd(int(pid)) or os.getcwd()}


def claude_session() -> Optional[dict]:
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    return dict(claude_process() or {"cwd": os.getcwd()}, id=sid) if sid else None


def read_reply(name: str) -> str:
    data = sys.stdin.buffer.read() if name == "-" else Path(name).expanduser().read_bytes()
    return data.decode("utf-8", "replace").strip()


def cmd_open(args) -> int:
    path = Path(args.page).expanduser()
    if not path.is_file():
        err("local-page: no such file: %s" % args.page)
        return 2
    reply = None
    if args.reply:
        try:
            reply = read_reply(args.reply)
        except OSError as e:
            err("local-page: cannot read the reply: %s" % e)
            return 2
        if not reply:
            err("local-page: the reply is empty: %s" % args.reply)
            return 2
    root = default_root()
    session = claude_session()
    key, who = None, ""
    if session:  # sent with every wait: a newer `open` of the session replaces it, and it ends when Claude is gone
        key = secrets.token_hex(8)
        who = "&" + urlencode({"session": session["id"], "key": key, "pid": session.get("pid") or "",
                               "start": session.get("start") or ""})
    try:
        base = ensure_daemon(root)
        st, _, body = request("POST", base + "/_lp/api/pages",
                              {"path": str(path.resolve()), "title": args.title, "fresh": args.fresh,
                               "session": session, "key": key, "reply": reply},
                              token=daemon_token(root))
    except (DaemonError, OSError) as e:
        err("local-page: %s" % e)
        return 3
    if st != 200:
        err("local-page: registration failed: %s" % body.decode("utf-8", "replace"))
        return 3
    reg = json.loads(body)
    err("Local page: %s" % reg["url"])
    if reg["tabs"] == 0 and not args.no_open:
        open_browser(reg["url"])
    after = -1
    while True:
        try:
            st, headers, body = request("GET", "%s/_lp/api/pages/%s/wait?after=%d&timeout=%d%s"
                                        % (base, reg["id"], after, WAIT_SECONDS, who), timeout=WAIT_SECONDS + 15)
        except OSError:
            time.sleep(0.2)
            try:
                base = ensure_daemon(root)
            except (DaemonError, OSError) as e:
                err("local-page: %s" % e)
                return 3
            continue
        if st == 200:
            emit(json.loads(body))
            return 0
        if st == 204:
            if after < 0:
                after = int(headers.get("x-local-page-round", "0"))
            continue
        if st == 410:
            err("local-page: this wait ended: %s" % json.loads(body)["error"])
            return 4
        err("local-page: unexpected answer %d: %s" % (st, body.decode("utf-8", "replace")))
        return 3


def cmd_result(args) -> int:
    result = Store(default_root()).last_result(page_id(Path(args.page).expanduser()))
    if result is None:
        return 1
    emit(result)
    return 0


def cmd_status(args) -> int:
    path = Path(args.page).expanduser()
    store, pid = Store(default_root()), page_id(path)
    if store.meta(pid) is None:
        return 1
    try:
        mtime = str(os.stat(str(path)).st_mtime_ns)
    except OSError:
        mtime = None
    ok = store.approval(pid, mtime)
    emit({"approved": ok is not None, "approved_at": ok and ok["at"], "changed_since": bool(ok and ok["stale"]),
          "unanswered": store.unanswered(pid)})
    return 0


def cmd_hook(args) -> int:
    """Pass a Claude Code hook event on to the daemon. Never fails: a hook error would show up in the session."""
    try:  # hooks run asynchronously: the daemon orders them by the time session-hook started
        at = float(args.at)
    except (TypeError, ValueError):  # `date` without %N (macOS)
        at = time.time()
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        if args.event == "SessionStart" and data.get("source") == "compact":
            return 0  # in the middle of a turn
        # a turn that ended while a subagent works goes on when it reports back; shell commands and monitors may never end
        busy = any(t.get("status") == "running" and t.get("type") in ("subagent", "workflow")
                   for t in data.get("background_tasks") or [])
        event = {"session": data.get("session_id") or os.environ.get("CLAUDE_CODE_SESSION_ID"), "event": args.event,
                 "at": at, "busy": busy, "proc": claude_process()}
        root = default_root()
        base = running_daemon(root)
        if base:
            request("POST", base + "/_lp/api/session-event", event, token=daemon_token(root))
        else:
            Store(root).session_event(event["session"], args.event, at, busy, event["proc"])
    except Exception as e:
        err("local-page hook: %s" % e)
    return 0


def cmd_list(args) -> int:
    root = default_root()
    base = running_daemon(root)
    pages = None
    if base:
        try:
            st, _, body = request("GET", base + "/_lp/api/pages")
            pages = json.loads(body)["pages"] if st == 200 else None
        except (OSError, ValueError):
            pages = None
    if pages is None:
        print("daemon: not running")
        pages = Store(root).pages()
    else:
        print("daemon: %s" % base)
    for p in pages:
        state = "approved" if p["approved"] else (p.get("last_action") or "new")
        if p.get("waiting"):
            state = "waiting" + (" (approved)" if p["approved"] else "")
        line = "%-8s round %d  unread %d  tabs %s  %s\n  %s" % (
            state, p["round"], p["unread"], p.get("tabs", "-"), p["title"], p["path"])
        if p.get("url"):
            line += "\n  " + p["url"]
        sys.stdout.buffer.write((line + "\n").encode("utf-8"))
    return 0


def cmd_stop(args) -> int:
    root = default_root()
    base = running_daemon(root)
    if not base:
        print("daemon: not running")
        return 0
    try:
        request("POST", base + "/_lp/api/stop", token=daemon_token(root))
    except OSError:
        pass
    end = time.time() + 5
    while time.time() < end and health(base):
        time.sleep(0.05)
    print("daemon: stopped")
    return 0


def cmd_serve(args) -> int:
    from .server import serve_daemon
    try:
        return serve_daemon(default_root(), parse_ports(os.environ.get("LOCAL_PAGE_PORT")))
    except OSError as e:
        err("local-page daemon: %s" % e)
        return 3


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(prog="local-page", description="Serve a local page and wait for the reader's answer.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("open", help="register PAGE, open it if no tab shows it, wait for the answer")
    p.add_argument("page")
    p.add_argument("--title")
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p.add_argument("--fresh", action="store_true", help="clear the page's db, results and conversation first")
    p.add_argument("--reply", metavar="FILE", help="Claude's reply to show in the page's conversation (- for stdin)")
    p = sub.add_parser("result", help="print the last result without waiting (exit 1 if none)")
    p.add_argument("page")
    p = sub.add_parser("status", help="print whether the page is approved, as JSON (exit 1 if never opened)")
    p.add_argument("page")
    sub.add_parser("list", help="pages, states, waiting sessions")
    sub.add_parser("stop", help="stop the daemon")
    sub.add_parser("_serve")
    p = sub.add_parser("_hook")
    p.add_argument("event")
    p.add_argument("at", nargs="?")
    args = ap.parse_args(argv)
    if args.cmd == "_serve":
        return cmd_serve(args)
    if args.cmd == "_hook":
        return cmd_hook(args)
    try:
        parse_ports(os.environ.get("LOCAL_PAGE_PORT"))
    except ValueError:
        err("local-page: bad LOCAL_PAGE_PORT: %s" % os.environ.get("LOCAL_PAGE_PORT"))
        return 2
    return {"open": cmd_open, "result": cmd_result, "status": cmd_status, "list": cmd_list, "stop": cmd_stop}[args.cmd](args)
