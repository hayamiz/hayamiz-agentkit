#!/usr/bin/env python3
"""Browser check of the injected client against sample_page.html (Playwright).

sample_page.html saves its answer through window.claude.use("db"), hands its own JSON to
window.localPage.collect, and has its own toolbar fixed at the bottom right.

Usage: browser_check.py [--part base|chat] [SCREENSHOT_DIR]
"base" checks the db stand-in, the return and the live reload; "chat" the conversation box. Without --part, both;
the parts share nothing, so they can run at the same time. Prints OK/NG per check; exits 1 on any NG. Run it where the playwright Python package and Chromium are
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
        pg.click("text=コメントを付けて承認")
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
        sent = js_true(last, "/未読|届きました/.test(document.getElementById('lp-bar').shadowRoot.getElementById('lp-log').textContent)", 10)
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


REPLY = """answer: It reads **every row** <img src=x onerror="window.__xss = 1">

- change: named the storage in [Cost](#cost)
- see [the old part](#nope) and [this](javascript:alert(1)), `code`
"""


def run_chat_checks(pw, env, page_file, base, reg, shots, daemon):
    api = base + "/_lp/api/pages/" + reg["id"]
    env = dict(env, CLAUDE_CODE_SESSION_ID="s1", CLAUDE_PID=str(os.getpid()))
    reply = page_file.parent / "reply.md"
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1120, "height": 800}, locale="ja-JP")
    ctx.set_default_timeout(5000)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))

    def waiting():
        return any(p["id"] == reg["id"] and p["waiting"] for p in call("GET", base + "/_lp/api/pages")["pages"])

    def start_open(text=None):
        args = [sys.executable, str(ENTRY), "open", str(page_file), "--no-open"]
        if text:
            reply.write_text(text, encoding="utf-8")
            args += ["--reply", str(reply)]
        cli = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        clis.append(cli)
        poll(waiting, 10)
        return cli

    def finish(cli):
        return json.loads(cli.communicate(timeout=20)[0].decode("utf-8"))

    def hook(event):
        call("POST", base + "/_lp/api/session-event", {"session": "s1", "event": event, "at": time.time()}, daemon.token())

    def has(sel, text, timeout=5, page=None):
        return poll(lambda: text in (page or pg).inner_text(sel), timeout)

    def shot(name, page=None):
        if shots:
            (page or pg).screenshot(path=str(Path(shots) / ("chat-%s.png" % name)))

    def edit():
        pg.evaluate("window.__lpMark = 1")
        with open(str(page_file), "a", encoding="utf-8") as fh:
            fh.write("\n<!-- edited -->\n")
        return js_true(pg, "window.__lpMark === undefined && document.readyState === 'complete' && !!document.getElementById('lp-bar')", 5)

    def step(name, fn):
        try:
            bad = [k for k, ok in fn().items() if not ok]
            check(name, not bad and not errors, "failed: %s errors: %s" % (bad, errors[:3]))
        except Exception as e:
            check(name, False, e)

    clis = []
    pg.goto(base + "/p/%s/%s" % (reg["id"], page_file.name))
    pg.wait_for_selector("#lp-return")

    def conversation():
        empty = not pg.is_visible("#lp-log") and not pg.is_visible("#lp-open")
        cli = start_open()
        wait = has("#lp-status", "Claudeが待っています")
        pg.fill("#lp-note", "なぜ遅い？")
        pg.keyboard.press("Control+Enter")
        r = finish(cli)
        ok = {"no messages at first": empty, "waiting": wait, "note": r["note"] == "なぜ遅い？", "messages": len(r["messages"]) == 1,
              "stays": has("#lp-log", "なぜ遅い？") and has("#lp-log", "Claudeに届きました"), "thinking": has("#lp-status", "Claudeが考え中です") and has("#lp-status", "秒経過）"),
              "input cleared": pg.input_value("#lp-note") == ""}
        shot("thinking")
        return ok

    def replying():
        start_open(REPLY)
        ok = {"labels": has("#lp-log", "回答") and has("#lp-log", "修正"), "bold": pg.locator("#lp-log b").inner_text() == "every row",
              "html is text": "<img" in pg.inner_text("#lp-log") and pg.locator("#lp-log img").count() == 0 and pg.evaluate("window.__xss === undefined"),
              "missing target": "（今の版にはありません）" in pg.inner_text("#lp-log"), "no script link": pg.locator("#lp-log a").count() == 2,
              "waiting again": has("#lp-status", "Claudeが待っています")}
        shot("reply")
        pg.click("#lp-log a >> text=Cost")
        ok["link opens and shows the place"] = js_true(pg, "(() => { const c = document.getElementById('cost'), y = c.getBoundingClientRect().top; return c.open && y >= 0 && y < 200; })()", 3)
        return ok

    def draft():
        other = ctx.new_page()  # a second tab whose text is sent or cleared must not take this tab's text along
        other.goto(pg.url)
        pg.bring_to_front()
        pg.fill("#lp-note", "書きかけ")
        other.fill("#lp-note", "別のタブ")
        other.fill("#lp-note", "")
        other.close()
        pg.evaluate("document.getElementById('lp-bar').shadowRoot.getElementById('lp-note').setSelectionRange(2, 2)")
        ok = {"reloaded": edit()}
        ok["draft"] = pg.input_value("#lp-note") == "書きかけ"
        ok["caret"] = pg.evaluate("(() => { const n = document.getElementById('lp-bar').shadowRoot.activeElement; return !!n && n.id === 'lp-note' && n.selectionStart === 2; })()")
        ok["conversation"] = has("#lp-log", "なぜ遅い？")
        return ok

    def asking():
        pg.click("#lp-approve")
        ok = {"asks": has("#lp-strip", "コメントが入力されています")}
        shot("ask")
        pg.click("text=承認せずに返す")
        r = finish(clis[-1])
        ok["returned, not approved"] = (r["action"], r["note"], r["approved"]) == ("return", "書きかけ", False)
        return ok

    def approving():
        pg.click("#lp-approve")  # while Claude works on the return
        ok = {"not received yet": has("#lp-strip", "（Claudeには未着）"), "unread": has("#lp-log", "未読（Claudeが次に待つと届きます）")}
        cli = start_open()
        ok["delivered at once"] = finish(cli)["approved"] and poll(lambda: "未着" not in pg.inner_text("#lp-strip"), 5)
        ok["band"] = has("#lp-approved div", "承認済み")
        ok["tab title"] = pg.title().startswith("✓ ")
        shot("approved")
        ok["reloaded"] = edit()
        ok["updated since"] = has("#lp-strip", "承認後に更新あり") and has("#lp-approved div", "承認後に更新あり")
        shot("stale")
        pg.fill("#lp-note", "残る")
        pg.click("text=今の版を承認")
        ok["approved again"] = poll(lambda: "承認後に更新あり" not in pg.inner_text("#lp-strip"), 5)
        ok["draft kept"] = pg.input_value("#lp-note") == "残る"
        pg.fill("#lp-note", "")
        flex = ctx.new_page()
        flex.add_init_script("addEventListener('DOMContentLoaded', () => { document.body.style.display = 'flex'; })")
        flex.goto(pg.url)
        ok["no band in a flex body"] = has("#lp-strip", "承認済み", page=flex) and flex.locator("#lp-approved").count() == 0
        flex.close()
        return ok

    def revoking():
        finish(start_open())
        cli = start_open("承認を受け取りました。")
        ok = {"waits in the background": has("#lp-status", "Claudeは裏で待っています")}
        pg.click("#lp-unapprove")
        ok["asks for the reason"] = has("#lp-strip", "承認を解除します") and pg.inner_text("#lp-return") == "解除して返す" and pg.is_visible("#lp-approved")
        shot("revoke")
        pg.fill("#lp-note", "戻して")
        pg.click("#lp-return")
        r = finish(cli)
        ok["result"] = (r["action"], r["note"], r["approved"]) == ("unapprove", "戻して", False)
        ok["gone from the page"] = poll(lambda: pg.locator("#lp-approved").count() == 0 and not pg.title().startswith("✓") and pg.is_visible("#lp-approve"), 5)
        return ok

    def folding():
        pg.click("#lp-fold")
        cli = start_open("- change: put it back")
        ok = {"stays folded": has("#lp-bar .bar >> visible=true", "新着") and not pg.is_visible("#lp-log")}
        shot("folded")
        pg.click("#lp-open")
        ok["opens"] = has("#lp-log", "put it back")
        cli.kill()  # as at the time limit
        ok["not waiting soon after"] = has("#lp-status", "考え中", 6)
        return ok

    def states():
        hook("Stop")
        ok = {"away": has("#lp-status", "このページを待っていません")}
        shot("away")
        hook("SessionEnd")
        ok["gone"] = has("#lp-status", "セッションは終了しています")
        shot("gone")
        pg.click("text=再開コマンドをコピー")
        ok["resume command"] = has("#lp-status", "コピーしました") and "claude --resume s1" in pg.evaluate("navigator.clipboard.readText()")
        pg.fill("#lp-note", "切断中")
        daemon.stop()
        ok["offline"] = has("#lp-status", "サーバにつながりません", 8) and pg.is_disabled("#lp-return")
        shot("offline")
        daemon.start()
        ok["back"] = has("#lp-status", "セッションは終了しています", 10) and pg.is_enabled("#lp-return") and pg.input_value("#lp-note") == "切断中"
        return ok

    def narrow():
        ok = {}
        for scheme in ("light", "dark"):
            c = browser.new_context(viewport={"width": 390, "height": 844}, locale="ja-JP", color_scheme=scheme)
            p = c.new_page()
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.goto(pg.url)
            ok["latest reply shown " + scheme] = has("#lp-log", "put it back", page=p)
            ok["fits " + scheme] = p.evaluate("document.documentElement.scrollWidth <= innerWidth") and js_true(p, APART, 3)
            shot("390-" + scheme, p)
            if scheme == "light":
                p.click("text=会話全体")
                shot("390-all", p)
                p.click("#lp-log a >> text=Cost")
                ok["link folds the box"] = poll(lambda: not p.is_visible("#lp-log"), 3)
            c.close()
        return ok

    for name, fn in (("a conversation stays on the page", conversation), ("b a reply is drawn as text with links", replying),
                     ("c a live reload keeps the draft", draft), ("d approve with text asks first", asking),
                     ("e approval is a state of the page", approving), ("f an approval can be revoked", revoking),
                     ("g a folded box stays folded", folding), ("h Claude's states", states), ("i narrow screen", narrow)):
        step(name, fn)
    for c in clis:
        c.kill()
        c.communicate()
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


def run_part(run, shots):
    tmp = Path(tempfile.mkdtemp())
    page_file = tmp / "sample.html"
    shutil.copy(str(SAMPLE), str(page_file))
    port = free_port()
    outer = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
    env = dict(outer, LOCAL_PAGE_STATE_DIR=str(tmp / "state"), LOCAL_PAGE_PORT=str(port),
               LOCAL_PAGE_OPEN_CMD="true", PYTHONDONTWRITEBYTECODE="1")
    base = "http://localhost:%d" % port
    daemon = Daemon(env, base, tmp / "state")
    try:
        if not daemon.start():
            check("the daemon starts", False)
            return
        reg = call("POST", base + "/_lp/api/pages", {"path": str(page_file)}, daemon.token())
        with sync_playwright() as pw:
            run(pw, env, page_file, base, reg, shots, daemon)
    finally:
        daemon.stop()
        shutil.rmtree(str(tmp), ignore_errors=True)


def main(argv):
    parts = {"base": (run_checks, 9), "chat": (run_chat_checks, 9)}
    if argv[:1] == ["--part"]:
        parts = {argv[1]: parts[argv[1]]}
        argv = argv[2:]
    for run, _ in parts.values():
        run_part(run, argv[0] if argv else None)
    print("%d/%d OK" % (sum(results), len(results)))
    return 0 if len(results) == sum(n for _, n in parts.values()) and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
