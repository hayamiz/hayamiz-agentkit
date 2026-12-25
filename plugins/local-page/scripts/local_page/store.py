"""On-disk state of the daemon: registered pages, their db, the conversation (returns and replies) and the
Claude sessions that opened them.

Layout under the root (one directory per page):

    pages/<id>/meta.json       {id, path, title, created_at[, session][, missing_since]}
    pages/<id>/db.json         {collection: {doc: data}}
    pages/<id>/results/<n>.json
    pages/<id>/replies.json    [{text, at, after, read}]  Claude's replies; the newest round, and the newest one
                               Claude had received, at that time
    pages/<id>/state.json      {"read": n}  highest round already delivered
    sessions/<id>.json         {id, pid, start, cwd, busy, since, hooked, ended, at}
"""
import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SAFE_ID = re.compile(r"^[A-Za-z0-9_.~:@+-]{1,128}$")
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def default_root() -> Path:
    env = os.environ.get("LOCAL_PAGE_STATE_DIR")
    if env:
        return Path(env)
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "local-page"


def page_id(path: Path) -> str:
    absolute = str(Path(path).expanduser().resolve())
    slug = re.sub(r"[^a-z0-9]+", "-", Path(absolute).stem.lower()).strip("-")[:40].strip("-") or "page"
    return slug + "-" + hashlib.sha1(absolute.encode("utf-8")).hexdigest()[:8]


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _title_of(path: Path) -> Optional[str]:
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:65536]
    except OSError:
        return None
    m = _TITLE.search(head)
    if not m:
        return None
    title = " ".join(html.unescape(m.group(1)).split())
    return title or None


def _message(r: dict) -> dict:
    return {"round": r["round"], "action": r.get("action"), "note": r.get("note") or "", "returned_at": r.get("returned_at")}


def _is_later(mtime: str, at: Optional[str]) -> bool:
    """For an approval made by 0.1.x, which did not record the version: did the file change after it (or is that unknown)?"""
    try:
        return int(mtime) / 1e9 > datetime.fromisoformat(at).timestamp() + 1  # `at` has whole seconds
    except (TypeError, ValueError):
        return True


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.lock = threading.RLock()

    def _dir(self, pid: str) -> Path:
        return self.root / "pages" / pid

    def register(self, path: Path, title: Optional[str] = None, fresh: bool = False,
                 session: Optional[dict] = None) -> dict:
        path = Path(path).expanduser().resolve()
        pid = page_id(path)
        d = self._dir(pid)
        with self.lock:
            old = read_json(d / "meta.json") or {}
            if fresh:
                rnd = self.current_round(pid)
                for name in ("db.json", "state.json", "replies.json"):
                    try:
                        (d / name).unlink()
                    except FileNotFoundError:
                        pass
                shutil.rmtree(str(d / "results"), ignore_errors=True)
                if rnd:  # rounds go on from here: a wait that began before still gets the next one
                    write_json(d / "state.json", {"read": rnd})
            meta = {
                "id": pid,
                "path": str(path),
                "title": title or _title_of(path) or path.name,
                "created_at": old.get("created_at") or now_iso(),
            }
            if session and SAFE_ID.match(str(session.get("id") or "")):
                meta["session"] = session["id"]
                self._set_session(session)
            write_json(d / "meta.json", meta)
            return meta

    def meta(self, pid: str) -> Optional[dict]:
        if not SAFE_ID.match(pid):
            return None
        return read_json(self._dir(pid) / "meta.json")

    def pages(self) -> List[dict]:
        out = []
        with self.lock:
            base = self.root / "pages"
            if not base.is_dir():
                return out
            for d in sorted(base.iterdir()):
                meta = read_json(d / "meta.json")
                if not meta:
                    continue
                last = self.last_result(meta["id"])
                rnd = self.current_round(meta["id"])
                read = (read_json(d / "state.json") or {}).get("read", 0)
                meta = dict(meta)
                meta.update({
                    "round": rnd,
                    "last_action": last and last.get("action"),
                    "last_returned_at": last and last.get("returned_at"),
                    "unread": max(0, rnd - read),
                    "approved": self.approval(meta["id"]) is not None,
                })
                out.append(meta)
        return out

    # ---- db ----
    def _db(self, pid: str) -> Dict[str, Dict[str, Any]]:
        return read_json(self._dir(pid) / "db.json") or {}

    def db_list(self, pid: str, coll: str) -> Dict[str, Any]:
        with self.lock:
            return dict(self._db(pid).get(coll, {}))

    def db_set(self, pid: str, coll: str, doc: str, data: Any) -> None:
        with self.lock:
            db = self._db(pid)
            db.setdefault(coll, {})[doc] = data
            write_json(self._dir(pid) / "db.json", db)

    def db_delete(self, pid: str, coll: str, doc: str) -> bool:
        with self.lock:
            db = self._db(pid)
            if doc not in db.get(coll, {}):
                return False
            del db[coll][doc]
            if not db[coll]:
                del db[coll]
            write_json(self._dir(pid) / "db.json", db)
            return True

    def db_dump(self, pid: str) -> Dict[str, Dict[str, Any]]:
        with self.lock:
            return self._db(pid)

    # ---- results ----
    def _rounds(self, pid: str) -> List[int]:
        d = self._dir(pid) / "results"
        if not d.is_dir():
            return []
        return sorted(int(p.stem) for p in d.glob("*.json") if p.stem.isdigit())

    def current_round(self, pid: str) -> int:
        with self.lock:
            rounds = self._rounds(pid)
            return rounds[-1] if rounds else self.read(pid)  # cleared by --fresh

    def add_result(self, pid: str, result: dict) -> int:
        with self.lock:
            rnd = self.current_round(pid) + 1
            result = dict(result, round=rnd)
            write_json(self._dir(pid) / "results" / ("%d.json" % rnd), result)
            return rnd

    def _result(self, pid: str, rnd: int) -> Optional[dict]:
        return read_json(self._dir(pid) / "results" / ("%d.json" % rnd))

    def read(self, pid: str) -> int:
        """The highest round Claude has received."""
        return (read_json(self._dir(pid) / "state.json") or {}).get("read", 0)

    def take_result(self, pid: str, after: int) -> Optional[dict]:
        """The newest result past round `after` (-1: past the ones already delivered), marked as delivered.
        "messages" has the note of every return since then, so none is lost when several piled up."""
        with self.lock:
            rnd = self.current_round(pid)
            read = self.read(pid)
            floor = read if after < 0 else after
            if rnd <= floor:
                return None
            result = self._result(pid, rnd)
            if result is None:
                return None
            past = [r for r in (self._result(pid, n) for n in self._rounds(pid) if n > floor) if r]
            result["messages"] = [_message(r) for r in past]
            result["approved"] = self.approval(pid) is not None
            result["skipped_unread"] = max(0, rnd - 1 - read)
            if rnd > read:
                write_json(self._dir(pid) / "state.json", {"read": rnd})
            return result

    def last_result(self, pid: str) -> Optional[dict]:
        with self.lock:
            rnd = self.current_round(pid)
            return self._result(pid, rnd) if rnd else None

    # ---- the conversation ----
    def _replies(self, pid: str) -> List[dict]:
        return read_json(self._dir(pid) / "replies.json") or []

    def add_reply(self, pid: str, text: str) -> None:
        with self.lock:
            replies = self._replies(pid)
            replies.append({"text": text, "at": now_iso(), "after": self.current_round(pid), "read": self.read(pid)})
            write_json(self._dir(pid) / "replies.json", replies)

    def unanswered(self, pid: str) -> List[dict]:
        """The returns that Claude had not received when it last replied, oldest first; not an approval without a note."""
        with self.lock:
            replies = self._replies(pid)
            floor = replies[-1]["read"] if replies else 0
            new = [r for r in (self._result(pid, n) for n in self._rounds(pid) if n > floor) if r]
            return [_message(r) for r in new if r.get("note") or r.get("action") != "approve"]

    def thread(self, pid: str) -> dict:
        """Returns and replies in order; "read" is the highest round Claude has received."""
        with self.lock:
            items = []
            for n in self._rounds(pid):
                r = self._result(pid, n)
                if r:
                    items.append((n, {"who": "you", "round": n, "action": r.get("action"), "note": r.get("note") or "",
                                      "at": r.get("returned_at"), "answers": bool(r.get("payload") or r.get("db"))}))
            items += [(r["after"], {"who": "claude", "text": r["text"], "at": r["at"]}) for r in self._replies(pid)]
            items.sort(key=lambda x: (x[0], x[1]["who"] == "claude"))  # stable: replies keep their order
            return {"items": [i for _, i in items], "read": self.read(pid)}

    def rev(self, pid: str) -> str:
        """Changes whenever thread() does."""
        with self.lock:
            return "%d.%d.%d" % (self.current_round(pid), len(self._replies(pid)), self.read(pid))

    def approval(self, pid: str, mtime: Optional[str] = None) -> Optional[dict]:
        """The approval in force: the newest approve, unless an unapprove came after it. "stale": the page file
        (mtime) is no longer the version that was approved."""
        with self.lock:
            for n in reversed(self._rounds(pid)):
                r = self._result(pid, n) or {}
                if r.get("action") == "unapprove":
                    return None
                if r.get("action") == "approve":
                    seen, at = r.get("page_mtime"), r.get("returned_at")
                    stale = bool(mtime) and (seen != mtime if seen else _is_later(mtime, at))
                    return {"round": n, "at": at, "delivered": n <= self.read(pid), "stale": stale}
            return None

    # ---- Claude sessions ----
    def _session_file(self, sid: str) -> Path:
        return self.root / "sessions" / (sid + ".json")

    def session(self, sid: Optional[str]) -> Optional[dict]:
        return read_json(self._session_file(sid)) if sid and SAFE_ID.match(sid) else None

    def _set_session(self, info: dict) -> None:
        old = self.session(info["id"]) or {}
        now = time.time()
        # `open` runs inside a turn, so the session is busy until a hook says that the turn ended
        write_json(self._session_file(info["id"]), {
            "id": info["id"], "pid": info.get("pid"), "start": info.get("start") or "", "cwd": info.get("cwd") or "",
            "busy": True, "since": old["since"] if old.get("busy") else now, "hooked": bool(old.get("hooked")),
            "ended": False, "at": now})

    def session_event(self, sid: str, event: str, at: float, busy: bool = False, proc: Optional[dict] = None) -> bool:
        """Apply a hook event, or "delivered" (a return reached the session), that happened at time `at`.
        False if the session never opened a page, or a later event is already known (hooks run asynchronously)."""
        with self.lock:
            rec = self.session(sid)
            if rec is None or at < rec["at"]:
                return False
            if event == "delivered" and rec["ended"]:
                return False  # a wait that outlived /clear: the hooks of the new conversation have another session id
            was, rec["at"] = rec["busy"], at
            if event == "SessionEnd":
                rec.update(ended=True, busy=False)
            else:
                rec.update(ended=False, busy=busy or event in ("delivered", "UserPromptSubmit"))
            if event == "delivered" or (rec["busy"] and not was):
                rec["since"] = at
            if event != "delivered":
                rec["hooked"] = True
            if proc and proc.get("pid"):  # a resumed session runs in a new process
                rec.update(pid=proc["pid"], start=proc.get("start") or "", cwd=proc.get("cwd") or rec["cwd"])
            write_json(self._session_file(sid), rec)
            return True

    # ---- housekeeping ----
    def prune(self, now: float, max_age: float = 30 * 86400) -> List[str]:
        removed = []
        with self.lock:
            base = self.root / "pages"
            if not base.is_dir():
                return removed
            for d in sorted(base.iterdir()):
                meta = read_json(d / "meta.json")
                if not meta:
                    continue
                if Path(meta["path"]).exists():
                    if "missing_since" in meta:
                        del meta["missing_since"]
                        write_json(d / "meta.json", meta)
                    continue
                since = meta.get("missing_since")
                if since is None:
                    meta["missing_since"] = now
                    write_json(d / "meta.json", meta)
                elif now - since > max_age:
                    shutil.rmtree(str(d), ignore_errors=True)
                    removed.append(meta["id"])
            used = {(read_json(d / "meta.json") or {}).get("session") for d in base.iterdir()}
            for f in (self.root / "sessions").glob("*.json"):
                if f.stem not in used:
                    f.unlink()
        return removed

