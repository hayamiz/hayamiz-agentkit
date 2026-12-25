/* local page client, injected by the local-page daemon at the top of <head>.
   - window.claude.use("db"): a stand-in for the artifact db, backed by the daemon (only when window.claude is undefined)
   - live reload when the page file changes, keeping the scroll position
   - window.localPage.__core, what chat.js (the conversation box, served as the second part of this script) builds on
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
  var localPage = window.localPage = window.localPage || {};
  localPage.__client = true;
  localPage.connected = false;
  if (!("collect" in localPage)) localPage.collect = null;

  // state: the daemon's last "state" event; changed listeners run when it or the connection changes;
  // holdReload: do not reload now (an input method is composing), reload when released
  var changed = [], beforeReload = [], holding = false, reloadWanted = false;
  var core = localPage.__core = {
    pid: m[1], api: api, call: call, loaded: LOADED,
    state: function () { return state; },
    offline: function () { return !connected && errored; },
    onChange: function (f) { changed.push(f); },
    beforeReload: function (f) { beforeReload.push(f); },
    holdReload: function (on) { holding = on; if (!on && reloadWanted) reloadNow(); }
  };
  function render() { changed.forEach(function (f) { f(); }); }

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
    if (holding) { reloadWanted = true; return; }
    beforeReload.forEach(function (f) { f(); });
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

  /* ---------------- scroll position across reloads ---------------- */
  function restoreScroll() {
    var saved = null;
    try { saved = sessionStorage.getItem(SCROLL_KEY); sessionStorage.removeItem(SCROLL_KEY); } catch (e) { /* storage blocked */ }
    if (saved === null) return;
    var y = Number(saved) || 0;
    function go() { window.scrollTo(0, y); }
    if (document.readyState === "complete") go();
    else window.addEventListener("load", function () { go(); requestAnimationFrame(go); });
  }
  restoreScroll();
})();
