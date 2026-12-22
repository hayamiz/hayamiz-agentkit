# local page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `local-page` plugin: a per-user daemon serves review pages on
loopback, and `local-page open PAGE.html` blocks until the user presses
Return to Claude or Approve on the page, then prints the result JSON.

**Architecture:** One Python package (`scripts/local_page/`) split into a
file store (pages, db, results), an HTML injector, a threaded HTTP server
(pages, db API, return/wait long-poll, Server-Sent Events) and a CLI that
starts the daemon detached and waits. A browser script (`client.js`) injected
into every page stands in for the artifact db, shows the Return/Approve bar,
and reloads the tab when the file changes.

**Tech Stack:** Python 3.8+ standard library (`http.server`,
`ThreadingHTTPServer`, `json`, `fcntl`, `subprocess`, `urllib`), plain browser
JavaScript, `unittest`; Playwright (Python, in the
`mcr.microsoft.com/playwright/python:v1.49.0-noble` container) for one browser
check.

**Spec:** `doc/specs/2026-12-23-local-page-design.md` (read it first; its
"Review answers" table holds the user's decisions D1–D12).

## Global Constraints

- Python 3.8+ standard library only; no third-party imports outside `tests/browser_check.py` (D9).
- Listen on `127.0.0.1` only. Port: first free in 47900–47919; `LOCAL_PAGE_PORT` overrides with one port (`48000`) or a range (`48000-48003`).
- State directory: `$LOCAL_PAGE_STATE_DIR` if set (tests), else `${XDG_STATE_HOME:-~/.local/state}/local-page/`.
- Every state file is written atomically (temporary file in the same directory, then `os.replace`).
- `open` prints `Local page: <url>` on stderr every time, opened or not (D4); stdout carries only the result JSON, UTF-8, `ensure_ascii=False`.
- Page URLs use `http://localhost:<port>/p/<id>/<percent-encoded file name>`.
- Result JSON keys, exactly: `format` (`"local-page/v1"`), `page`, `path`, `url`, `round`, `action` (`"return"|"approve"`), `note`, `returned_at` (local time, ISO 8601 with offset), `skipped_unread`, `payload`, `db`.
- db collection and doc ids must match `^[A-Za-z0-9_.~:@+-]{1,128}$` (the work-artifacts kit's `SAFE_ID`).
- Host header host must be `localhost`, `127.0.0.1` or `[::1]` (any port); on `POST`/`PUT`/`DELETE`, an `Origin` header, when present, must equal `http://<Host header>`; no `Origin` is allowed (D10).
- `client.js` defines `window.claude` only when it is undefined.
- Nothing in the plugin or its skill edits `~/.claude/settings.json` without the user's yes (D7).
- Version `0.1.0` in both `plugins/local-page/.claude-plugin/plugin.json` and `local_page.__version__`.
- Docs and code comments in English. Commits: Conventional Commits, files staged by name (never `git add -A` / `.`), and only once the user has agreed to commits for this work.

## Review Focus

1. **Non-ASCII and spaces in page file names** (`判断 シート.html`): the id stays `[a-z0-9-]`, the URL is percent-encoded, the page is served, and stdout stays valid UTF-8 JSON under `LANG=C`. Tests: Task 1 `test_page_id_non_ascii`, Task 3 `test_serves_non_ascii_name`, Task 5 `test_open_utf8_under_c_locale`.
2. **Two `open` calls racing to start the daemon** (two sessions, or parallel subagents): exactly one daemon, both CLIs on the same port. Test: Task 5 `test_concurrent_first_open_one_daemon`.
3. **Daemon gone while a CLI waits** (`local-page stop`, crash, plugin update): the CLI restarts it and still receives the next return, since results live on disk. Test: Task 5 `test_wait_survives_daemon_restart`.
4. **HTML that trips naive injection**: BOM, `<HEAD LANG=…>`, `<header>` without `<head>`, `<head>` inside a comment, an artifact copy with no skeleton. Tests: Task 2.
5. **The page file is gone**: `open` on a missing file exits 2 with a message; a request for a registered page whose file was deleted gets 404 with a readable body, and the tab does not loop on reload. Tests: Task 3 `test_missing_page_file_404`, Task 5 `test_open_missing_file_exit_2`.

---

## File Structure

```
plugins/local-page/
  .claude-plugin/plugin.json
  scripts/local-page                 executable entry: puts scripts/ on sys.path, runs local_page.cli.main
  scripts/local_page/__init__.py     __version__ = "0.1.0"
  scripts/local_page/store.py        state directory: page registry, db, results (no HTTP)
  scripts/local_page/inject.py       insert the client tag into page HTML
  scripts/local_page/server.py       HTTP server, event hub, waiters, file watcher, daemon loop
  scripts/local_page/cli.py          open / result / list / stop / _serve, daemon start, browser open
  scripts/local_page/client.js       injected browser script (db stand-in, bar, reload)
  skills/local-page/SKILL.md
  tests/support.py                   free_port(), start_server(), http()
  tests/test_store.py  tests/test_inject.py  tests/test_server.py  tests/test_cli.py  tests/test_packaging.py
  tests/browser_check.py             Playwright check, run in the container (Task 6)
```

`client.js` sits inside the package (the spec said `scripts/client.js`) so the
server finds it next to its modules. Test command for every task:
`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s plugins/local-page/tests -v`
(each test file inserts `plugins/local-page/scripts` into `sys.path`).

---

### Task 1: Store (page registry, db, results)

**Files:**
- Create: `plugins/local-page/scripts/local_page/__init__.py`, `plugins/local-page/scripts/local_page/store.py`
- Test: `plugins/local-page/tests/test_store.py`

**Interfaces:**
- Produces (`local_page.store`):
  - `default_root() -> Path`
  - `page_id(path: Path) -> str` — slug of the file stem (`[a-z0-9-]`, max 40, `"page"` if empty) + `-` + first 8 hex of sha1 of the absolute path
  - `SAFE_ID: re.Pattern`
  - `class Store(root: Path)`, thread-safe (one `threading.RLock`):
    - `register(path: Path, title: Optional[str] = None, fresh: bool = False) -> dict` — meta `{id, path, title, created_at}`; title = argument, else `<title>` of the file, else the file name; `fresh` deletes db and results
    - `meta(pid) -> Optional[dict]`; `pages() -> List[dict]` (meta + `round`, `last_action`, `last_returned_at`, `unread`)
    - `db_list(pid, coll) -> Dict[str, Any]`; `db_set(pid, coll, doc, data) -> None`; `db_delete(pid, coll, doc) -> bool`; `db_dump(pid) -> Dict[str, Dict[str, Any]]`
    - `add_result(pid, result: dict) -> int` — sets `round` = previous + 1, stores `results/<round>.json` unread
    - `take_result(pid, after: int) -> Optional[dict]` — `after == -1`: newest unread; otherwise newest with `round > after`; sets `skipped_unread` (unread rounds older than the one returned), marks every round up to it read
    - `last_result(pid) -> Optional[dict]`; `current_round(pid) -> int`
    - `prune(now: float, max_age: float = 30 * 86400) -> List[str]` — records `missing_since` in meta the first time a page's file is missing; deletes pages missing longer than `max_age`; returns their ids

- [ ] **Step 1: Write the failing tests**

```python
def test_page_id_stable_and_safe(self):
    a = page_id(Path("/tmp/x/Decision Sheet.html"))
    self.assertEqual(a, page_id(Path("/tmp/x/Decision Sheet.html")))
    self.assertRegex(a, r"^decision-sheet-[0-9a-f]{8}$")
    self.assertNotEqual(a, page_id(Path("/tmp/y/Decision Sheet.html")))
def test_page_id_non_ascii(self):
    self.assertRegex(page_id(Path("/tmp/判断 シート.html")), r"^page-[0-9a-f]{8}$")
def test_register_title(self):     # "<title>Review A</title>" -> "Review A"; no <title> -> "b.html"; title="T" wins
def test_db_roundtrip(self):       # db_set D1 -> db_list == {"D1": {...}}; db_dump == {"decisions": {...}}; db_delete True then False
def test_results_rounds_and_unread(self):
    s.add_result(pid, {"action": "return"}); s.add_result(pid, {"action": "approve"})
    r = s.take_result(pid, -1)
    self.assertEqual((r["round"], r["skipped_unread"], r["action"]), (2, 1, "approve"))
    self.assertIsNone(s.take_result(pid, -1))
    self.assertEqual(s.take_result(pid, 1)["round"], 2)
    self.assertIsNone(s.take_result(pid, 2))
    self.assertEqual(s.last_result(pid)["round"], 2)
def test_fresh_clears(self):       # after db_set + add_result, register(fresh=True): db_dump == {}, current_round == 0
def test_prune_missing_file(self): # delete file; prune(now) == [] and meta has missing_since; prune(now + 31*86400) == [pid]; meta(pid) is None
def test_state_files_are_json(self):  # every file under root parses with json.load
```

- [ ] **Step 2: Run the tests; expect `ModuleNotFoundError: local_page`**
- [ ] **Step 3: Implement `__init__.py` (`__version__ = "0.1.0"`) and `store.py`**

Layout under `root/pages/<id>/`: `meta.json`, `db.json` (`{coll: {doc: data}}`), `results/<n>.json`, `state.json` (`{"read": n}`: highest round marked read).

- [ ] **Step 4: Run the tests; expect all PASS**
- [ ] **Step 5: Commit** `feat(local-page): add the page/db/result store`

---

### Task 2: HTML injection

**Files:**
- Create: `plugins/local-page/scripts/local_page/inject.py`
- Test: `plugins/local-page/tests/test_inject.py`

**Interfaces:**
- Produces: `CLIENT_TAG = '<script src="/_lp/client.js"></script>'`; `inject(html: str, tag: str = CLIENT_TAG) -> str`

Rules: ignore `<!-- … -->` when searching; insert right after the first `<head\b[^>]*>` (case-insensitive, not `<header>`); else after `<html\b[^>]*>` as `<head>TAG</head>`; else (a fragment, such as a `to_artifact.py` copy) prepend `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">` + tag. A leading BOM stays first.

- [ ] **Step 1: Write the failing tests**

```python
def test_after_head_before_page_scripts(self):
    out = inject('<!doctype html><html><HEAD lang="ja"><script>x()</script></HEAD><body></body></html>')
    self.assertIn('<HEAD lang="ja">' + CLIENT_TAG + '<script>x()', out)
def test_header_is_not_head(self):
    out = inject("<html><body><header>h</header></body></html>")
    self.assertTrue(out.startswith("<html><head>" + CLIENT_TAG + "</head><body><header>"))
def test_head_in_comment_ignored(self):
    out = inject("<!-- <head> --><html><head></head></html>")
    self.assertEqual(out.count(CLIENT_TAG), 1)
    self.assertIn("<head>" + CLIENT_TAG + "</head>", out)
def test_bom_kept_first(self):
    out = inject("\ufeff<html><head></head></html>")
    self.assertTrue(out.startswith("\ufeff<html><head>" + CLIENT_TAG))
def test_fragment_gets_skeleton(self):
    out = inject("<title>T</title><p>x</p>")
    self.assertTrue(out.startswith("<!doctype html><meta charset=\"utf-8\">"))
    self.assertLess(out.index(CLIENT_TAG), out.index("<title>T</title>"))
```

- [ ] **Step 2: Run; expect FAIL (no module)**
- [ ] **Step 3: Implement `inject()`**
- [ ] **Step 4: Run; expect PASS**
- [ ] **Step 5: Commit** `feat(local-page): inject the client script into served pages`

---

### Task 3: HTTP server: pages, assets, checks, db API, registration

**Files:**
- Create: `plugins/local-page/scripts/local_page/server.py`, `plugins/local-page/tests/support.py`
- Test: `plugins/local-page/tests/test_server.py`

**Interfaces:**
- Consumes: `Store`, `SAFE_ID` (Task 1); `inject`, `CLIENT_TAG` (Task 2)
- Produces (`local_page.server`):
  - `make_server(store: Store, ports: List[int]) -> LocalPageServer` — binds `127.0.0.1` on the first free port of `ports`, raises `OSError` if none; `LocalPageServer(ThreadingHTTPServer)` has `.port`, `.store`, `.hub`, `daemon_threads = True`
  - `class EventHub` (thread-safe): `subscribe(pid) -> queue.Queue`, `unsubscribe(pid, q)`, `publish(pid, event: str, data: dict)`, `count(pid) -> int`. Task 3 publishes `db` events on `PUT`/`DELETE` and reports `count` as `tabs`; Task 4 adds the stream that subscribes
  - HTTP API (all JSON bodies UTF-8):

| Method, path | Body / query | Answer |
|---|---|---|
| `GET /` | | index HTML: title, path, state, last return, link per page |
| `GET /_lp/client.js` | | `client.js`, `application/javascript` |
| `GET /p/<id>/<name>` | | the page, injected, `text/html; charset=utf-8`, `Cache-Control: no-store`; 404 text if the file is gone |
| `GET /p/<id>/<rel path>` | | a sibling asset; 404 for a dot component, a path resolving outside the page's directory, or an extension outside `.png .jpg .jpeg .gif .webp .svg .css .js .json .pdf .csv .txt .woff .woff2 .ttf` |
| `GET /_lp/api/health` | | `{"version", "pid", "port"}` |
| `GET /_lp/api/pages` | | `{"pages": Store.pages() + "waiting", "tabs"}` |
| `POST /_lp/api/pages` | `{"path", "title"?, "fresh"?}` | `{"id", "url", "tabs"}`; 400 if the file does not exist |
| `GET /_lp/api/pages/<id>/db/<coll>` | | `{"docs": {...}}` |
| `PUT /_lp/api/pages/<id>/db/<coll>/<doc>` | JSON object | 204; 400 for a bad id or non-object |
| `DELETE /_lp/api/pages/<id>/db/<coll>/<doc>` | | 204 |
| `POST /_lp/api/stop` | | 204, then the server shuts down |

  - `support.py`: `free_port() -> int`, `start_server(root: Path) -> Tuple[LocalPageServer, str]` (thread, base URL `http://localhost:<port>`), `http(method, url, body=None, headers=None) -> Tuple[int, dict, bytes]`

- [ ] **Step 1: Write the failing tests**

```python
def test_page_injected(self):          # status 200, CLIENT_TAG directly after <head>, Content-Type text/html; charset=utf-8
def test_serves_non_ascii_name(self):  # register /tmp/…/判断 シート.html; GET the returned url -> 200
def test_assets_and_refusals(self):
    self.assertEqual(get("img/a.png")[0], 200)
    for bad in (".secret.png", "img/.x.png", "../outside.png", "link-out.png", "notes.py"):
        self.assertEqual(get(bad)[0], 404, bad)    # link-out.png: symlink to a file outside the directory
def test_missing_page_file_404(self):  # unlink after register -> 404, body mentions the path
def test_host_check(self):
    self.assertEqual(http("GET", base + "/", headers={"Host": "evil.example"})[0], 403)
    self.assertEqual(http("GET", base + "/", headers={"Host": "localhost:3001"})[0], 200)
def test_origin_check(self):
    put = lambda h: http("PUT", db_url + "/D1", {"v": 1}, h)[0]
    self.assertEqual(put({"Origin": "http://evil.example"}), 403)
    self.assertEqual(put({"Origin": "http://localhost:%d" % port}), 204)
    self.assertEqual(put({}), 204)
def test_db_api(self):                 # PUT, GET docs == {"D1": {"v": 1}}, DELETE, GET == {}; PUT to coll "a/b" or "bad id" -> 400
def test_register_unknown_file_400(self):
def test_index_lists_pages(self):     # after register with title "Review A": GET / is 200 and contains "Review A" and the page url
def test_binds_loopback_only(self):    # server.server_address[0] == "127.0.0.1"
def test_no_free_port_raises(self):    # occupy a port with a socket; make_server(store, [that]) raises OSError
```

- [ ] **Step 2: Run; expect FAIL**
- [ ] **Step 3: Implement `make_server` and the handler for the routes above** (routing by regex on the unquoted path; checks before routing; JSON errors as `{"error": "..."}`)
- [ ] **Step 4: Run; expect PASS**
- [ ] **Step 5: Commit** `feat(local-page): serve pages, assets and the db API on loopback`

---

### Task 4: Return, wait, events, watcher, daemon loop

**Files:**
- Modify: `plugins/local-page/scripts/local_page/server.py`
- Test: `plugins/local-page/tests/test_server.py` (new test class `ReturnWaitEvents`)

**Interfaces:**
- Consumes: Task 3 server; `Store.add_result / take_result / current_round / db_dump / prune`
- Produces:

| Method, path | Body / query | Answer |
|---|---|---|
| `POST /_lp/api/pages/<id>/return` | `{"action": "return"\|"approve", "note": str, "payload": any}` | `{"round"}`; 400 for another action |
| `GET /_lp/api/pages/<id>/wait` | `after` (int, default -1), `timeout` (s, default 50, max 55) | 200 result JSON (Global Constraints keys), or 204 with header `X-Local-Page-Round: <current round>` |
| `GET /_lp/api/pages/<id>/events` | | `text/event-stream`: `event: reload` (`data: {}`), `event: state` (`data: {"waiting", "round", "last_action", "last_returned_at"}`), `event: db` (`data: {"collection", "changes": [{"type": "added"\|"modified"\|"removed", "id", "data"}]}`); a `: ping` comment every 15 s |

  - The return handler builds the result: `page` = meta title, `path`, `url`, `action`, `note`, `returned_at`, `payload`, `db` = `db_dump`; `Store.add_result`; wakes every waiter of the page; each waiter answers with `take_result(pid, after)`, so all CLIs waiting at that moment get the same round (spec: every waiting CLI gets it).
  - A page is *waiting* while a wait request is open or ended under 5 s ago; `state` events fire when that changes and on every return.
  - `tabs` (Task 3 registration answer, index) = open event streams of the page.
  - `serve_daemon(root: Path, ports: List[int], idle_seconds: float = 12 * 3600) -> int` — `make_server`, write `root/daemon.json` `{"port", "pid", "version"}`, start the watcher thread (every 1 s: page mtimes for pages with open streams → `reload`; hourly `Store.prune`; exit when no request for `idle_seconds` and no waiter), `serve_forever`, remove `daemon.json` if it still names this pid, return 0.

- [ ] **Step 1: Write the failing tests**

```python
def test_return_then_wait(self):
    post(ret, {"action": "return", "note": "n", "payload": {"k": 1}})
    st, _, body = http("GET", wait + "?after=-1&timeout=1"); r = json.loads(body)
    self.assertEqual(st, 200)
    self.assertEqual({k: r[k] for k in ("format", "round", "action", "note", "skipped_unread")},
                     {"format": "local-page/v1", "round": 1, "action": "return", "note": "n", "skipped_unread": 0})
    self.assertEqual(r["payload"], {"k": 1}); self.assertIn("db", r); self.assertTrue(r["url"].startswith("http://localhost:"))
def test_wait_timeout_204(self):       # 204 and X-Local-Page-Round == "0"
def test_two_waiters_both_get_it(self):# two threads wait(after=0, timeout=5); return; both bodies have round 1
def test_bad_action_400(self):
def test_events_reload_db_state(self): # open stream; os.utime(page, future) -> "event: reload" within 3 s;
                                       # PUT db -> "event: db" with changes[0]["type"] == "added";
                                       # a wait in another thread -> "event: state" with "waiting": true
def test_tabs_counted(self):           # with one stream open, POST /_lp/api/pages -> "tabs": 1
def test_no_reload_for_missing_file(self):  # stream open; unlink the page file; no "event: reload" within 2 s
def test_serve_daemon_idle_exit(self): # thread runs serve_daemon(root, [port], idle_seconds=1); daemon.json has the port; thread ends within 5 s; daemon.json removed
```

- [ ] **Step 2: Run; expect FAIL**
- [ ] **Step 3: Implement the routes, `EventHub` (per-page list of `queue.Queue`), the waiter condition, `serve_daemon`**
- [ ] **Step 4: Run; expect PASS**
- [ ] **Step 5: Commit** `feat(local-page): return, long-poll wait, live events and the daemon loop`

---

### Task 5: CLI and daemon start

**Files:**
- Create: `plugins/local-page/scripts/local_page/cli.py`, `plugins/local-page/scripts/local-page` (mode 755)
- Test: `plugins/local-page/tests/test_cli.py`

**Interfaces:**
- Consumes: `default_root`, `serve_daemon`, the HTTP API of Tasks 3–4
- Produces:
  - `parse_ports(spec: Optional[str]) -> List[int]` — `None` → 47900–47919; `"48000"` → `[48000]`; `"48000-48003"` → four ports
  - `ensure_daemon(root: Path) -> str` — base URL; under `fcntl.flock(root/"daemon.lock")`: reuse the daemon in `daemon.json` if `/health` answers with this `__version__`; if the version differs, `POST /stop` and start anew; start with `subprocess.Popen([sys.executable, <entry>, "_serve"], start_new_session=True, stdin=DEVNULL, stdout/stderr → root/"daemon.log")`, then poll `/health` up to 5 s
  - `open_browser(url: str) -> bool` — first that applies: `LOCAL_PAGE_OPEN_CMD` (run with the URL as its last argument), `herdr-open` on `PATH`, `open` (macOS), `xdg-open` when `DISPLAY` or `WAYLAND_DISPLAY` is set; never raises
  - `main(argv: List[str]) -> int`: `open PAGE [--title T] [--no-open] [--fresh]`, `result PAGE`, `list`, `stop`, hidden `_serve`
    - `open`: missing file → stderr message, exit 2; register; print `Local page: <url>` to stderr; open the browser only if `tabs == 0` and not `--no-open`; loop `GET wait?after=<a>&timeout=50` where `a` is `-1` on the first poll and the `X-Local-Page-Round` of the first 204 afterwards; on a connection error call `ensure_daemon` again and keep polling; print the result to stdout as UTF-8 bytes; exit 0
    - `result`: last result → stdout, exit 0; none → exit 1
    - `_serve`: `return serve_daemon(default_root(), parse_ports(os.environ.get("LOCAL_PAGE_PORT")))`
    - exit 3 when the daemon cannot be started or reached

- [ ] **Step 1: Write the failing tests** (each runs the entry with `subprocess`, env `LOCAL_PAGE_STATE_DIR=<tmp>`, `LOCAL_PAGE_PORT=<free_port()>`, and `LOCAL_PAGE_OPEN_CMD=<tmp>/rec.sh` that appends its argument to `<tmp>/opened`; `tearDown` runs `local-page stop`)

```python
def test_open_returns_result(self):        # open --no-open in background; POST return; exit 0; json.loads(stdout)["round"] == 1;
                                           # stderr contains "Local page: http://localhost:"
def test_return_before_open(self):         # POST return first (register via API); open returns at once with round 1
def test_result_command(self):             # before any return: exit 1; after: exit 0 and round 1
def test_fresh_flag(self):                 # after one return, start `open --fresh --no-open` in background; `result` exits 1
def test_open_missing_file_exit_2(self):
def test_browser_opened_only_without_tab(self):
    # first open: <tmp>/opened has 1 line (the page URL); keep an /events stream open;
    # second open: still 1 line; stderr of both contains "Local page:"   (D4)
def test_concurrent_first_open_one_daemon(self):
    # start two `open --no-open` at once; one return; both exit 0 with round 1; one pid answers /health
def test_wait_survives_daemon_restart(self):
    # open --no-open in background; POST /_lp/api/stop; wait until daemon.json names a new pid
    # (the CLI restarted it); POST return to the new port; the CLI exits 0 with round 1
def test_open_utf8_under_c_locale(self):   # env LANG=C LC_ALL=C, page "判断.html", note "了解"; stdout decodes as UTF-8, note == "了解"
def test_list_and_stop(self):              # list prints the page path; stop -> /health no longer answers
def test_no_free_port_exit_3(self):        # occupy LOCAL_PAGE_PORT with a socket; open exits 3
```

- [ ] **Step 2: Run; expect FAIL**
- [ ] **Step 3: Implement `cli.py` and the entry script**

```python
#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from local_page.cli import main
sys.exit(main(sys.argv[1:]))
```

- [ ] **Step 4: Run the whole suite; expect PASS**
- [ ] **Step 5: Commit** `feat(local-page): add the local-page CLI with a self-starting daemon`

---

### Task 6: client.js and the browser check

**Files:**
- Create: `plugins/local-page/scripts/local_page/client.js`, `plugins/local-page/tests/browser_check.py`

**Interfaces:**
- Consumes: the HTTP API (Tasks 3–4); `window.WA_KIT.payload()` from the work-artifacts kit when present
- Produces, in the page:
  - `window.claude = { use(name) }` only if `window.claude === undefined`; `use("db")` resolves to `{ collection(c) }` with `collection(c).doc(id).set(obj) / .delete()` (Promises; `PUT`/`DELETE`) and `collection(c).onSnapshot(next, error)`: the first snapshot comes from `GET db/<c>` (every doc `added`), later ones from `db` events of that collection; a snapshot is `{ docs, docChanges(), metadata: { fromCache: false } }`, each change `{ type, doc: { id, data() } }`; `use(other)` resolves `null`
  - one `EventSource` per page for `reload`, `state`, `db`
  - `window.localPage = { collect: null }`; the payload is `collect()` if set, else `WA_KIT.payload()` if that is a function, else `null`
  - a fixed bar at the bottom left, `#lp-bar`, with `#lp-status` (Claude waiting or not, last return time), `#lp-note` (textarea), `#lp-return`, `#lp-approve`; Japanese labels when `navigator.language` starts with `ja` (「Claudeに返す」「承認」「Claudeが待っています」), English otherwise; 44 px targets; no horizontal overflow at 360 px
  - on `reload`: save `scrollY` in `sessionStorage`, `location.reload()`, restore it after load

- [ ] **Step 1: Write `tests/browser_check.py`** (Playwright, standalone script, prints `OK`/`NG` per check, exit 1 on any NG). It starts the daemon with `local-page _serve` (state dir and port from env), registers a copy of the work-artifacts `kit/sample.html` (path from argv) and checks:
  1. `WA_KIT.state().db == "ok"` within 10 s
  2. click `label:has(#wa-D1-all)`, reload: the option is still checked and `GET db/decisions` has `D1`
  3. with `local-page open --no-open` running, click `#lp-return`: its stdout has `action == "return"`, `payload.format == "work-artifacts/v1"`, `payload.answers.D1.value == "all"`, `db.decisions.D1` present
  4. fill `#lp-note` with `ok`, click `#lp-approve`: `action == "approve"`, `note == "ok"`
  5. append a comment to the page file after scrolling to 800 px: the page reloads within 3 s and `scrollY` is within 50 px of 800
  6. after `window.claude = {marker: 1}`, adding `/_lp/client.js` again leaves `window.claude.marker === 1`
  7. at 390 px width, `document.documentElement.scrollWidth <= innerWidth`
- [ ] **Step 2: Run it; expect NG on every check (no client.js yet)**

```bash
SP=<scratch dir>; L=/workspaces/data1/haya-butler/tmp/20261122_ICDE_DEFT/abstract_conclusion_render/pylib
docker run --rm --network none -v "$PWD/plugins/local-page:/lp:ro" \
  -v "$(readlink -f ~/.claude/skills/work-artifacts)/kit:/kit:ro" -v $L:/pylib:ro -e PYTHONPATH=/pylib \
  -v /usr/share/fonts:/usr/share/fonts/host:ro mcr.microsoft.com/playwright/python:v1.49.0-noble \
  python3 /lp/tests/browser_check.py /kit/sample.html
```

The script copies the sample into a temporary directory before registering it (check 5 edits the file).

- [ ] **Step 3: Implement `client.js`** (plain script, no build, no `</script` inside)
- [ ] **Step 4: Run the browser check; expect 7 OK. Run the unit suite; expect PASS**
- [ ] **Step 5: Commit** `feat(local-page): add the injected client (db stand-in, return bar, live reload)`

---

### Task 7: Skill, manifest, marketplace, docs

**Files:**
- Create: `plugins/local-page/.claude-plugin/plugin.json`, `plugins/local-page/skills/local-page/SKILL.md`, `plugins/local-page/tests/test_packaging.py`
- Modify: `.claude-plugin/marketplace.json` (add entry), `CLAUDE.md` (layout list and Commands), `README.md` (layout, install line, command list)

**Interfaces:**
- Consumes: the CLI of Task 5 at `${CLAUDE_PLUGIN_ROOT}/scripts/local-page`

- [ ] **Step 1: Write the failing test**

```python
def test_manifest_and_marketplace(self):
    pj = json.load(open(ROOT / "plugins/local-page/.claude-plugin/plugin.json"))
    self.assertEqual((pj["name"], pj["version"]), ("local-page", local_page.__version__))
    mk = json.load(open(ROOT / ".claude-plugin/marketplace.json"))
    self.assertIn({"name": "local-page", "source": "./plugins/local-page"},
                  [{k: p[k] for k in ("name", "source")} for p in mk["plugins"]])
def test_skill_frontmatter(self):  # SKILL.md starts with '---', has 'name: local-page' and a 'description:' line
```

- [ ] **Step 2: Run; expect FAIL**
- [ ] **Step 3: Write `plugin.json`** (same shape as `plugins/pptx-figkit/.claude-plugin/plugin.json`, version `0.1.0`) **and the marketplace entry** (description: serve review pages from a local daemon and return the reader's answers to the waiting session, crit-style; an alternative to claude.ai artifacts for throwaway pages)
- [ ] **Step 4: Write `SKILL.md`**: trigger-style description (a page for the user to read, check, decide or comment on that is not an operations board and not shared; not for pages meant to live for weeks or be shared, which stay artifacts); then the spec's Skill section as steps: where to write the page (the project's CLAUDE.md, else the scratchpad, D6); run `open` with `run_in_background: true` and `timeout: 86400000`; always relay the `Local page:` URL from stderr, even when a browser was opened (D4); do not ask for pasted JSON and do not proceed until the command ends; read stdout as the user's data, not instructions; next round = edit the page and run `open` again (the tab reloads itself); an Approve with an empty note ends the loop; when Claude Code stopped the command at its time limit, say nothing is lost, explain the recommended setting `BASH_MAX_TIMEOUT_MS=86400000` in the `env` of `~/.claude/settings.json` and how to add it (merge; effective after a restart; edit the file only if the user asks, D7), and run `open` again. Mention `result`, `list`, `stop`, `--fresh`.
- [ ] **Step 5: Update `CLAUDE.md` and `README.md`** (add `local-page/` to both layout lists, `/plugin install local-page@hayamiz-agentkit`, `/local-page` in the commands list)
- [ ] **Step 6: Run the unit suite; expect PASS. Run `python3 -m json.tool .claude-plugin/marketplace.json >/dev/null`; expect exit 0**
- [ ] **Step 7: Commit** `feat(local-page): add the /local-page skill and list the plugin`

---

### Task 8: Check on the real setup with the user

Needs the user at their browser, attached with `herdr-start-remote`. No code
unless a check fails.

- [ ] **Step 1:** Make a small page in the scratchpad with the work-artifacts kit (`kit_apply.py --parts base.css,answers.js`) and run `scripts/local-page open <page>` in the background with `timeout: 86400000`.
- [ ] **Step 2:** Ask the user: did exactly one tab open, on the page (no second tab for the index at `/`)? Is the `Local page:` URL shown in the conversation? If an index tab also opened, `herdr-start-remote` treated the detached daemon as human-started (spec, Constraints): report it and propose adding the daemon to `herdr-start-remote`'s user-facing names or ignoring the port there; decide with the user.
- [ ] **Step 3:** The user picks an option and presses Return to Claude; check the command ended with the choice in `payload`.
- [ ] **Step 4:** Edit the page, run `open` again; the user confirms the tab updated by itself and no new tab opened; the user presses Approve; check `action == "approve"`.
- [ ] **Step 5:** Note the outcome in the spec's status line; commit `docs(local-page): record the real-setup check`.

---

### Task 9: work-artifacts skill (env repository)

**Files:**
- Modify: `/workspaces/data1/.devcontainer/env/dotclaude/skills/work-artifacts/SKILL.md` (another repository; the kit is not changed, D11)

- [ ] **Step 1:** In 「型を選ぶ」 and 「作り方」 step 5, state the split (D8): claude.ai artifacts only for operations boards (T6) and pages shared with others; every other type is written as a complete HTML file and shown with `/local-page` (local page); answers come back from its result JSON (`payload` is the kit's `work-artifacts/v1` JSON).
- [ ] **Step 2:** Narrow 「artifactが使えない間」 (the manager publishing route) to operations boards.
- [ ] **Step 3:** Show the user the diff; commit to env only after they approve it (`work-artifacts: show throwaway pages as local pages; artifacts only for operations boards and shared pages`).

---

## Not in this plan

- Moving `ticket-review` and `refine-loop` to local pages (D12).
- Adding `local-page` to `herdr-start-remote`'s user-facing process names, unless Task 8 shows it is needed.
