"""On-disk state of the daemon: registered pages, their db and their returned results.

Layout under the root (one directory per page):

    pages/<id>/meta.json       {id, path, title, created_at[, missing_since]}
    pages/<id>/db.json         {collection: {doc: data}}
    pages/<id>/results/<n>.json
    pages/<id>/state.json      {"read": n}  highest round already delivered
"""
import hashlib
import html
import json
import os
import re
import shutil
import tempfile
import threading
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


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.lock = threading.RLock()

    def _dir(self, pid: str) -> Path:
        return self.root / "pages" / pid

    def register(self, path: Path, title: Optional[str] = None, fresh: bool = False) -> dict:
        path = Path(path).expanduser().resolve()
        pid = page_id(path)
        d = self._dir(pid)
        with self.lock:
            old = read_json(d / "meta.json") or {}
            if fresh:
                for name in ("db.json", "state.json"):
                    try:
                        (d / name).unlink()
                    except FileNotFoundError:
                        pass
                shutil.rmtree(str(d / "results"), ignore_errors=True)
            meta = {
                "id": pid,
                "path": str(path),
                "title": title or _title_of(path) or path.name,
                "created_at": old.get("created_at") or now_iso(),
            }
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
            return rounds[-1] if rounds else 0

    def add_result(self, pid: str, result: dict) -> int:
        with self.lock:
            rnd = self.current_round(pid) + 1
            result = dict(result, round=rnd)
            write_json(self._dir(pid) / "results" / ("%d.json" % rnd), result)
            return rnd

    def take_result(self, pid: str, after: int) -> Optional[dict]:
        with self.lock:
            rnd = self.current_round(pid)
            state = read_json(self._dir(pid) / "state.json") or {}
            read = state.get("read", 0)
            floor = read if after < 0 else after
            if rnd <= floor:
                return None
            result = read_json(self._dir(pid) / "results" / ("%d.json" % rnd))
            if result is None:
                return None
            result["skipped_unread"] = max(0, rnd - 1 - read)
            if rnd > read:
                write_json(self._dir(pid) / "state.json", {"read": rnd})
            return result

    def last_result(self, pid: str) -> Optional[dict]:
        with self.lock:
            rnd = self.current_round(pid)
            return read_json(self._dir(pid) / "results" / ("%d.json" % rnd)) if rnd else None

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
        return removed

