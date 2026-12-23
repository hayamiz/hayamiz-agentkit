/* local page client, injected by the local-page daemon at the top of <head>.
   - window.claude.use("db"): a stand-in for the artifact db, backed by the daemon (only when window.claude is undefined)
   - a bar at the bottom left that returns the page's answers to the waiting Claude session: what
     window.localPage.collect() returns, if the page sets it, and the page's db
   - live reload when the page file changes, keeping the scroll position
   One event stream per visible tab: a hidden tab closes it (browsers allow only six connections per host)
   and sends a heartbeat instead, so it still counts as open; it reconnects, and reloads if the file
   changed meanwhile, when it is shown again. */
(function () {
  "use strict";
  if (window.localPage && window.localPage.__client) return;
  var m = location.pathname.match(/^\/p\/([^\/]+)\//);
  if (!m) return;
  var api = "/_lp/api/pages/" + m[1];
  var LOADED = (document.currentScript && document.currentScript.getAttribute("data-mtime")) || null;
  var TAB = Math.random().toString(36).slice(2, 12);
  var SCROLL_KEY = "lp-scroll:" + location.pathname;
  var ja = /^ja\b/i.test(navigator.language || "");
  var T = ja ? {
    ret: "Claudeに返す", approve: "承認", waiting: "Claudeが待っています", idle: "Claudeは待っていません（返した内容は次に開いたときに届きます）",
    note: "Claudeへのメモ（任意）", sending: "送っています…", sent: "返しました（{n}回目）", failed: "送れませんでした: ",
    offline: "サーバにつながりません", last: "前回: ", region: "Claudeへの返却"
  } : {
    ret: "Return to Claude", approve: "Approve", waiting: "Claude is waiting", idle: "Claude is not waiting (it gets this the next time it opens the page)",
    note: "Note to Claude (optional)", sending: "Sending…", sent: "Returned (round {n})", failed: "Could not send: ",
    offline: "Cannot reach the server", last: "Last: ", region: "Return to Claude"
  };

  var localPage = window.localPage = window.localPage || {};
  localPage.__client = true;
  localPage.connected = false;
  if (!("collect" in localPage)) localPage.collect = null;

  function clone(v) { return v == null ? v : JSON.parse(JSON.stringify(v)); }
  function call(method, url, body) {
    var init = { method: method, headers: {} };
    if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
    return fetch(url, init).then(function (r) {
      if (!r.ok) {
        var e = new Error("HTTP " + r.status);
        e.code = "http_" + r.status;
        throw e;
      }
      return r;
    });
  }

  /* ---------------- live events ---------------- */
  var dbListeners = {};   // collection -> [fn(changes)]
  var resyncers = [];     // fn() run after the event stream reconnects
  var state = null, connected = false, errored = false, lostOnce = false, es = null, beat = null;
  function setConnected(v) { connected = localPage.connected = v; }
  function reloadNow() {
    try { sessionStorage.setItem(SCROLL_KEY, String(window.scrollY)); } catch (e) { /* storage blocked */ }
    location.reload();
  }
  function isNewer(mtime) { return mtime != null && LOADED !== null && String(mtime) !== LOADED; }
  function connect() {
    if (es) return;
    var s = es = new EventSource(api + "/events?tab=" + TAB);
    s.addEventListener("open", function () {
      setConnected(true); errored = false;
      if (lostOnce) resyncers.forEach(function (f) { f(); });
      render();
    });
    s.addEventListener("error", function () {
      setConnected(false); errored = true; lostOnce = true;
      if (s.readyState === EventSource.CLOSED && es === s) {  // the browser gave up: retry while visible
        es = null;
        setTimeout(function () { if (document.visibilityState !== "hidden") connect(); }, 3000);
      }
      render();
    });
    s.addEventListener("reload", function (ev) {
      var d = JSON.parse(ev.data || "{}");
      if (d.mtime == null || isNewer(d.mtime)) reloadNow();
    });
    s.addEventListener("state", function (ev) {
      state = JSON.parse(ev.data);
      if (isNewer(state.mtime)) reloadNow();
      else render();
    });
    s.addEventListener("db", function (ev) {
      var d = JSON.parse(ev.data);
      (dbListeners[d.collection] || []).slice().forEach(function (f) { f(d.changes); });
    });
  }
  function disconnect() {
    if (es) { es.close(); es = null; }
    setConnected(false); lostOnce = true;
  }
  function tabSignal(gone) {
    var body = JSON.stringify({ tab: TAB, gone: !!gone });
    if (gone && navigator.sendBeacon && navigator.sendBeacon(api + "/tab", body)) return;
    fetch(api + "/tab", { method: "POST", headers: { "Content-Type": "application/json" }, body: body, keepalive: true })
      .catch(function () {});
  }
  function onVisibility() {
    if (document.visibilityState === "hidden") {
      tabSignal(false);
      disconnect();
      if (!beat) beat = setInterval(function () { tabSignal(false); }, 30000);
    } else {
      if (beat) { clearInterval(beat); beat = null; }
      connect();
    }
  }
  document.addEventListener("visibilitychange", onVisibility);
  window.addEventListener("pagehide", function () { tabSignal(true); disconnect(); });
  window.addEventListener("pageshow", function (ev) { if (ev.persisted) onVisibility(); });
  onVisibility();

  /* ---------------- db stand-in ---------------- */
  function snapshot(cur, changes) {
    var docs = Object.keys(cur).map(function (id) { return { id: id, data: function () { return clone(cur[id]); } }; });
    return {
      docs: docs, size: docs.length, empty: docs.length === 0,
      docChanges: function () {
        return changes.map(function (c) { return { type: c.type, doc: { id: c.id, data: function () { return clone(c.data); } } }; });
      },
      metadata: { fromCache: false, hasPendingWrites: false }
    };
  }
  function collection(name) {
    var base = api + "/db/" + encodeURIComponent(name);
    return {
      doc: function (id) {
        var url = base + "/" + encodeURIComponent(id);
        return {
          id: id,
          set: function (obj) { return call("PUT", url, obj).then(function () {}); },
          delete: function () { return call("DELETE", url).then(function () {}); }
        };
      },
      onSnapshot: function (next, error) {
        var cur = {}, ready = false, held = [], stopped = false;
        function apply(changes) {
          changes.forEach(function (c) { if (c.type === "removed") delete cur[c.id]; else cur[c.id] = c.data; });
          if (!stopped && changes.length) next(snapshot(cur, changes));
        }
        function listener(changes) { if (ready) apply(changes); else held.push(changes); }
        function load(first) {
          return call("GET", base).then(function (r) { return r.json(); }).then(function (j) {
            var docs = j.docs || {}, changes = [];
            Object.keys(docs).forEach(function (id) {
              if (!(id in cur)) changes.push({ type: "added", id: id, data: docs[id] });
              else if (JSON.stringify(cur[id]) !== JSON.stringify(docs[id])) changes.push({ type: "modified", id: id, data: docs[id] });
            });
            Object.keys(cur).forEach(function (id) { if (!(id in docs)) changes.push({ type: "removed", id: id, data: cur[id] }); });
            cur = docs;
            ready = true;
            if (!stopped && (first || changes.length)) next(snapshot(cur, changes));
            held.splice(0).forEach(apply);
          });
        }
        (dbListeners[name] = dbListeners[name] || []).push(listener);
        resyncers.push(function () { if (!stopped) load(false).catch(function () {}); });
        load(true).catch(function (e) { if (error) error(e); });
        return function () {
          stopped = true;
          var l = dbListeners[name] || [], i = l.indexOf(listener);
          if (i >= 0) l.splice(i, 1);
        };
      }
    };
  }
  var DB = { collection: collection };
  if (window.claude === undefined) {
    window.claude = { use: function (name) { return Promise.resolve(name === "db" ? DB : null); } };
  }

  /* ---------------- return bar ---------------- */
  var bar, statusEl, noteEl, buttons = [], spacer, ro = null, watched = [], busy = false, message = "";
  // a page (or its script library) hands its own answers JSON over by setting window.localPage.collect
  function payload() {
    return typeof localPage.collect === "function" ? localPage.collect() : null;
  }
  function fmtTime(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return iso;
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return (d.getMonth() + 1) + "/" + d.getDate() + " " + p(d.getHours()) + ":" + p(d.getMinutes());
  }
  function render() {
    if (!bar) return;
    var parts = [];
    if (message) parts.push(message);
    else if (!connected && errored) parts.push(T.offline);
    else if (state) parts.push(state.waiting ? T.waiting : T.idle);
    if (!message && state && state.last_returned_at) parts.push(T.last + fmtTime(state.last_returned_at) + " " + (state.last_action === "approve" ? T.approve : T.ret));
    statusEl.textContent = parts.join(" ・ ");
    bar.classList.toggle("lp-waiting", !!(state && state.waiting && connected));
    buttons.forEach(function (b) { b.disabled = busy; });
  }
  function send(action) {
    if (busy) return;
    var data;
    try { data = payload(); } catch (e) { message = T.failed + e.message; render(); return; }
    busy = true; message = T.sending; render();
    call("POST", api + "/return", { action: action, note: noteEl.value, payload: data === undefined ? null : data })
      .then(function (r) { return r.json(); })
      .then(function (j) { noteEl.value = ""; message = T.sent.replace("{n}", j.round); },
            function (e) { message = T.failed + e.message; })
      .then(function () { busy = false; render(); setTimeout(function () { message = ""; render(); }, 6000); });
  }
  function button(id, label, action) {
    var b = document.createElement("button");
    b.type = "button"; b.id = id; b.textContent = label;
    b.addEventListener("click", function () { send(action); });
    buttons.push(b);
    return b;
  }
  var CSS = "#lp-bar{position:fixed;left:max(12px,env(safe-area-inset-left,0px));bottom:max(12px,env(safe-area-inset-bottom,0px));" +
    "z-index:2147483000;box-sizing:border-box;width:min(400px,calc(100vw - 24px));padding:8px;border-radius:10px;" +
    "background:#fff;color:#1d2329;border:1px solid #c9d0d8;box-shadow:0 4px 14px rgba(0,0,0,.14);" +
    "font:13px/1.4 system-ui,-apple-system,'Segoe UI','Hiragino Sans','Meiryo',sans-serif}" +
    "#lp-bar.lp-waiting{border-color:#2f6fdb;box-shadow:0 0 0 2px rgba(47,111,219,.25),0 4px 14px rgba(0,0,0,.14)}" +
    "#lp-status{margin:0 2px 6px;color:#4b5560;font-size:12.5px}" +
    "#lp-bar.lp-waiting #lp-status{color:#1f57b8;font-weight:600}" +
    "#lp-bar .lp-row{display:flex;gap:6px;align-items:stretch}" +
    "#lp-note{flex:1;min-width:0;min-height:44px;height:44px;box-sizing:border-box;resize:none;padding:6px 8px;border-radius:6px;" +
    "border:1px solid #c9d0d8;background:inherit;color:inherit;font:inherit}" +
    "#lp-note:focus{height:88px}" +
    "#lp-bar button{min-height:44px;min-width:44px;padding:0 12px;border-radius:6px;border:1px solid #2f6fdb;font:inherit;font-weight:600;cursor:pointer;white-space:nowrap}" +
    "#lp-return{background:#2f6fdb;color:#fff}#lp-approve{background:transparent;color:#1f57b8}" +
    "#lp-bar button:disabled{opacity:.55;cursor:default}" +
    "@media (prefers-color-scheme:dark){#lp-bar{background:#1e2329;color:#e5e9ee;border-color:#3a434d}" +
    "#lp-status{color:#a9b3bd}#lp-bar.lp-waiting #lp-status{color:#8fb0ee}#lp-note{border-color:#3a434d}" +
    "#lp-approve{color:#8fb0ee;border-color:#8fb0ee}}";
  function place() {
    if (!bar) return;
    // sit above the page's own fixed bars at the bottom of the screen (a toolbar, a reply bar) where the bar
    // would cover them, as on a narrow screen; overlays that cover much of the screen are not bars
    var b = bar.getBoundingClientRect(), vh = window.innerHeight, lift = 0, kids = document.body.children;
    for (var i = 0; i < kids.length; i++) {
      var el = kids[i];
      if (el === bar || el === spacer || window.getComputedStyle(el).position !== "fixed") continue;
      if (ro && watched.indexOf(el) < 0) { watched.push(el); ro.observe(el); }
      var r = el.getBoundingClientRect();
      if (!r.width || !r.height || r.height > vh / 3 || r.bottom < vh - 80) continue;
      if (r.right <= b.left || r.left >= b.right) continue;
      lift = Math.max(lift, vh - r.top + 8);
    }
    bar.style.bottom = lift ? lift + "px" : "";
    spacer.style.height = (bar.offsetHeight + lift + 24) + "px";
  }
  function build() {
    if (document.getElementById("lp-bar")) return;
    var style = document.createElement("style");
    style.id = "lp-style"; style.textContent = CSS;
    document.head.appendChild(style);
    bar = document.createElement("div");
    bar.id = "lp-bar"; bar.setAttribute("role", "region"); bar.setAttribute("aria-label", T.region);
    statusEl = document.createElement("div");
    statusEl.id = "lp-status"; statusEl.setAttribute("aria-live", "polite");
    noteEl = document.createElement("textarea");
    noteEl.id = "lp-note"; noteEl.rows = 1; noteEl.placeholder = T.note; noteEl.setAttribute("aria-label", T.note);
    var row = document.createElement("div");
    row.className = "lp-row";
    row.appendChild(noteEl);
    row.appendChild(button("lp-return", T.ret, "return"));
    row.appendChild(button("lp-approve", T.approve, "approve"));
    bar.appendChild(statusEl);
    bar.appendChild(row);
    spacer = document.createElement("div");
    spacer.id = "lp-spacer"; spacer.setAttribute("aria-hidden", "true");
    document.body.appendChild(spacer);
    document.body.appendChild(bar);
    render();
    if (window.ResizeObserver) {
      ro = new ResizeObserver(place);
      ro.observe(bar);
    }
    if (window.MutationObserver) new MutationObserver(place).observe(document.body, { childList: true });
    place();
    window.addEventListener("resize", place);
  }
  function restoreScroll() {
    var saved = null;
    try { saved = sessionStorage.getItem(SCROLL_KEY); sessionStorage.removeItem(SCROLL_KEY); } catch (e) { /* storage blocked */ }
    if (saved === null) return;
    var y = Number(saved) || 0;
    function go() { window.scrollTo(0, y); }
    if (document.readyState === "complete") go();
    else window.addEventListener("load", function () { go(); requestAnimationFrame(go); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
  else build();
  window.addEventListener("load", place);
  restoreScroll();
})();
