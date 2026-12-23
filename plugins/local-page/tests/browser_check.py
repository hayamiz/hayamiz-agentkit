#!/usr/bin/env python3
"""Browser check of the injected client against sample_page.html (Playwright).

sample_page.html saves its answer through window.claude.use("db"), hands its own JSON to
window.localPage.collect, and has its own toolbar fixed at the bottom right.

Usage: browser_check.py [SCREENSHOT_DIR]
Prints OK/NG per check; exits 1 on any NG. Run it where the playwright Python package and Chromium are
installed, e.g. the mcr.microsoft.com/playwright/python image.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ENTRY = HERE.parent / "scripts" / "local-page"
SAMPLE = HERE / "sample_page.html"
DB_OK = "window.sample && window.sample.dbReady === true"
APART = """(() => { const p = document.getElementById('page-bar'); if (!p) return false;
    const a = document.getElementById('lp-bar').getBoundingClientRect(), b = p.getBoundingClientRect();
    return a.bottom <= b.top || a.top >= b.bottom || a.right <= b.left || a.left >= b.right; })()"""
AT_BOTTOM = "innerHeight - document.getElementById('lp-bar').getBoundingClientRect().bottom <= 16"
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("OK  " if ok else "NG  ") + name + ("" if ok or not detail else "  (%s)" % detail), flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(method, url, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Local-Page-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def poll(fn, timeout):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def js_true(page, expr, timeout):
    return poll(lambda: page.evaluate(expr), timeout)


HIDE = """Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true});
Object.defineProperty(document, 'hidden', {value: true, configurable: true});
document.dispatchEvent(new Event('visibilitychange'));"""
SHOW = """Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true});
Object.defineProperty(document, 'hidden', {value: false, configurable: true});
document.dispatchEvent(new Event('visibilitychange'));"""


def run_checks(pw, env, page_file, base, reg, shots, daemon):
    api = base + "/_lp/api/pages/" + reg["id"]
    url = reg["url"]

    def waiting():
        return any(p["id"] == reg["id"] and p["waiting"] for p in call("GET", base + "/_lp/api/pages")["pages"])

    def start_open():
        cli = subprocess.Popen([sys.executable, str(ENTRY), "open", str(page_file), "--no-open"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        poll(waiting, 10)
        return cli

    def finish(cli):
        try:
            out, _ = cli.communicate(timeout=20)
            return json.loads(out.decode("utf-8"))
        except Exception:
            cli.kill()
            cli.communicate()
            return {}

    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1120, "height": 800}, locale="ja-JP")
    ctx.set_default_timeout(5000)
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(url)

    # 1: the page sees the db stand-in and gets its first snapshot
    check("1 the page's db is ready", js_true(pg, DB_OK, 10))

    # 2: an answer reaches the daemon's db and survives a reload
    try:
        pg.click("label:has(#D1-all)")
        stored = poll(lambda: "D1" in call("GET", api + "/db/decisions")["docs"], 5)
        pg.reload()
        js_true(pg, DB_OK, 10)
        check("2 answer kept in the db across a reload", stored and pg.is_checked("#D1-all"), "stored=%s" % stored)
    except Exception as e:
        check("2 answer kept in the db across a reload", False, e)

    # 3: the return button hands the page's collect() and the db to the waiting command
    cli = start_open()
    try:
        pg.click("#lp-return")
        r = finish(cli)
        ok = (r.get("action") == "return" and r["payload"]["format"] == "sample/v1"
              and r["payload"]["answers"]["D1"]["value"] == "all" and "D1" in r["db"].get("decisions", {}))
        check("3 return carries the page's payload and the db", ok, json.dumps(r, ensure_ascii=False)[:200])
    except Exception as e:
        cli.kill()
        check("3 return carries the page's payload and the db", False, e)

    # 4: approve with a note
    cli = start_open()
    try:
        pg.fill("#lp-note", "ok")
        pg.click("#lp-approve")
        r = finish(cli)
        check("4 approve carries the note", r.get("action") == "approve" and r.get("note") == "ok", r)
    except Exception as e:
        cli.kill()
        check("4 approve carries the note", False, e)

    if shots:
        pg.screenshot(path=str(Path(shots) / "lp-1120-light.png"))

    # 5: editing the page file reloads the tab and keeps the scroll position
    try:
        pg.evaluate("window.scrollTo(0, 800); window.__lpMark = 1")
        time.sleep(0.3)
        with open(str(page_file), "a", encoding="utf-8") as fh:
            fh.write("\n<!-- edited -->\n")
        reloaded = js_true(pg, "window.__lpMark === undefined && document.readyState === 'complete'", 3)
        time.sleep(0.5)
        y = pg.evaluate("window.scrollY")
        check("5 live reload keeps the scroll position", reloaded and abs(y - 800) <= 50, "reloaded=%s y=%s" % (reloaded, y))
    except Exception as e:
        check("5 live reload keeps the scroll position", False, e)

    # 6: an existing window.claude (as in an artifact) is left alone
    try:
        pg2 = ctx.new_page()
        pg2.add_init_script("window.claude = {marker: 1}")
        pg2.goto(url)
        pg2.wait_for_selector("#lp-bar")
        first = pg2.evaluate("window.claude.marker === 1 && !('use' in window.claude)")
        pg.evaluate("window.claude = {marker: 1}")
        pg.add_script_tag(url=base + "/_lp/client.js")
        second = pg.evaluate("window.claude.marker === 1 && document.querySelectorAll('#lp-bar').length === 1")
        check("6 an existing window.claude is kept", first and second, "first=%s second=%s" % (first, second))
        pg2.close()
    except Exception as e:
        check("6 an existing window.claude is kept", False, e)

    # 7: narrow screen: the bar fits, nothing overflows sideways, it sits above the page's own toolbar instead of
    #    covering it, no page errors; on a wide screen, where they do not meet, it stays at the bottom
    try:
        low = js_true(pg, AT_BOTTOM, 3)
        apart = True
        for scheme in ("light", "dark"):
            ctx2 = browser.new_context(viewport={"width": 390, "height": 844}, locale="ja-JP", color_scheme=scheme)
            pg3 = ctx2.new_page()
            pg3.on("pageerror", lambda e: errors.append(str(e)))
            pg3.goto(url)
            pg3.wait_for_selector("#lp-bar")
            js_true(pg3, DB_OK, 10)
            fits = pg3.evaluate("""(() => { const r = document.getElementById('lp-bar').getBoundingClientRect();
                return document.documentElement.scrollWidth <= innerWidth && r.left >= 0 && r.right <= innerWidth; })()""")
            apart = apart and js_true(pg3, APART, 3)
            if shots:
                pg3.screenshot(path=str(Path(shots) / ("lp-390-%s.png" % scheme)))
            ctx2.close()
            if not fits:
                break
        check("7 the bar fits at 390 px above the page's toolbar, stays low at 1120 px, no page errors",
              fits and apart and low and not errors, "fits=%s apart=%s low=%s errors=%s" % (fits, apart, low, errors[:3]))
    except Exception as e:
        check("7 the bar fits at 390 px above the page's toolbar, stays low at 1120 px, no page errors", False, e)

    # 8: the daemon restarts and the page changes meanwhile: the open tab still reloads itself
    try:
        pg.evaluate("window.__lpMark = 1")
        daemon.restart(lambda: open(str(page_file), "a", encoding="utf-8").write("\n<!-- edited while down -->\n"))
        reloaded = js_true(pg, "window.__lpMark === undefined && document.readyState === 'complete'", 15)
        check("8 the tab reloads after a daemon restart", reloaded)
    except Exception as e:
        check("8 the tab reloads after a daemon restart", False, e)

    # 9: seven tabs, each hidden when the next opens (as when switching tabs): the seventh still loads and returns,
    #    and the hidden ones still count as open tabs
    tabs = []
    try:
        pg.evaluate(HIDE)
        for i in range(7):
            t = ctx.new_page()
            t.goto(url, timeout=10000)
            t.wait_for_selector("#lp-bar", timeout=10000)
            tabs.append(t)
            if i < 6:
                t.evaluate(HIDE)
        last = tabs[-1]
        js_true(last, DB_OK, 10)
        last.click("#lp-return")
        sent = js_true(last, "/返しました|Returned/.test(document.getElementById('lp-status').textContent)", 10)
        count = [p for p in call("GET", base + "/_lp/api/pages")["pages"] if p["id"] == reg["id"]][0]["tabs"]
        tabs[0].evaluate(SHOW)
        back = js_true(tabs[0], "window.localPage.connected === true", 10)
        check("9 seven tabs: the seventh loads and returns; hidden tabs still count",
              sent and count >= 8 and back, "sent=%s tabs=%s reconnected=%s" % (sent, count, back))
    except Exception as e:
        check("9 seven tabs: the seventh loads and returns; hidden tabs still count", False, e)
    for t in tabs:
        t.close()
    browser.close()


class Daemon:
    """The daemon under test, run directly with `local-page _serve`."""

    def __init__(self, env, base, state):
        self.env, self.base, self.state, self.proc = env, base, state, None

    def token(self):
        return json.loads((self.state / "daemon.json").read_text())["token"]

    def start(self):
        self.proc = subprocess.Popen([sys.executable, str(ENTRY), "_serve"], env=self.env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return poll(lambda: call("GET", self.base + "/_lp/api/health") and (self.state / "daemon.json").exists(), 5)

    def stop(self):
        try:
            call("POST", self.base + "/_lp/api/stop", token=self.token())
        except Exception:
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def restart(self, while_down):
        self.stop()
        while_down()
        return self.start()


def main(argv):
    shots = argv[0] if argv else None
    tmp = Path(tempfile.mkdtemp())
    page_file = tmp / "sample.html"
    shutil.copy(str(SAMPLE), str(page_file))
    port = free_port()
    env = dict(os.environ, LOCAL_PAGE_STATE_DIR=str(tmp / "state"), LOCAL_PAGE_PORT=str(port),
               LOCAL_PAGE_OPEN_CMD="true", PYTHONDONTWRITEBYTECODE="1")
    base = "http://localhost:%d" % port
    daemon = Daemon(env, base, tmp / "state")
    try:
        if not daemon.start():
            print("NG  daemon did not start")
            return 1
        reg = call("POST", base + "/_lp/api/pages", {"path": str(page_file)}, daemon.token())
        with sync_playwright() as pw:
            run_checks(pw, env, page_file, base, reg, shots, daemon)
    finally:
        daemon.stop()
        shutil.rmtree(str(tmp), ignore_errors=True)
    print("%d/%d OK" % (sum(results), len(results)))
    return 0 if len(results) == 9 and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
