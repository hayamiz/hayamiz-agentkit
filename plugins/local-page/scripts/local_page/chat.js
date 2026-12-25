/* local page conversation box, the second part of the injected script (see client.js).
   At the bottom left: the returns the reader sent and Claude's replies, whether the page is approved, what Claude
   is doing, and an input with Return to Claude / Approve. A return hands over the note, what
   window.localPage.collect() returns if the page sets it, and the page's db.
   The box lives in a shadow root, so the page's styles do not reach it. */
(function () {
  "use strict";
  var localPage = window.localPage, core = localPage && localPage.__core;
  if (!core || core.chat) return;
  core.chat = true;
  var ja = /^ja\b/i.test(navigator.language || "");
  var T = ja ? {
    region: "Claudeとの会話", you: "あなた", latest: "最新のやりとり", all: "会話（{n}件）", showAll: "会話全体（{n}件）", showLatest: "最新だけにする",
    fold: "畳む", isNew: "新着", ret: "Claudeに返す", approve: "承認", cancel: "やめる",
    note: "質問やコメント（任意）", reason: "直してほしい点（任意）", empty: "（コメントなし）",
    didApprove: "承認しました", didUnapprove: "承認を解除しました", answers: "ページの回答も送信 ・ ", got: "Claudeに届きました",
    unread: "未読", unreadThinking: "未読（Claudeが次に待つと届きます）", unreadKept: "未読（保存しました）",
    answer: "回答", change: "修正", missing: "（今の版にはありません）",
    approved: "承認済み", late: "（Claudeには未着）", stale: "承認後に更新あり", restamp: "今の版を承認", unapprove: "承認を解除",
    unapproving: "承認を解除します", unapproveSend: "解除して返す",
    ask: "コメントが入力されています", askApprove: "コメントを付けて承認", askReturn: "承認せずに返す",
    waiting: "Claudeが待っています", waitingBg: "Claudeは裏で待っています", waitingBgHint: "解除やコメントはすぐ届きます。",
    thinking: "Claudeが考え中です", thinkingHint: "続けてコメントを送れます。", sec: "（{n}秒経過）", min: "（{n}分経過）",
    away: "Claudeはこのページを待っていません", awayHint: "端末で入力を待っています。送ったコメントは保存され、端末で続きを頼むと届きます。",
    gone: "Claudeのセッションは終了しています", goneHint: "送ったコメントは保存され、再開して続きを頼むと届きます。",
    copy: "再開コマンドをコピー", copied: "コピーしました",
    unknown: "Claudeの様子は分かりません", unknownHint: "作業中か、止まっているかは分かりません。送ったコメントは保存され、Claudeが次に待つと届きます。",
    offline: "サーバにつながりません", offlineHint: "書きかけの文は、このブラウザに残ります。", sending: "送っています…", failed: "送れませんでした: "
  } : {
    region: "Conversation with Claude", you: "You", latest: "Latest exchange", all: "Messages ({n})", showAll: "All messages ({n})", showLatest: "Latest only",
    fold: "Fold", isNew: "New", ret: "Return to Claude", approve: "Approve", cancel: "Cancel",
    note: "Question or comment (optional)", reason: "What to change (optional)", empty: "(no comment)",
    didApprove: "Approved", didUnapprove: "Revoked the approval", answers: "With the page's answers · ", got: "Received by Claude",
    unread: "Unread", unreadThinking: "Unread (Claude gets it when it next waits here)", unreadKept: "Unread (saved)",
    answer: "Answer", change: "Changed", missing: " (not in this version)",
    approved: "Approved", late: " (not yet received by Claude)", stale: "Updated since", restamp: "Approve this version", unapprove: "Revoke approval",
    unapproving: "Revoking the approval", unapproveSend: "Revoke and return",
    ask: "There is a comment in the box", askApprove: "Approve with the comment", askReturn: "Return without approving",
    waiting: "Claude is waiting", waitingBg: "Claude is waiting in the background", waitingBgHint: "A comment or a revocation reaches it at once.",
    thinking: "Claude is thinking", thinkingHint: "You can send more comments.", sec: " ({n} s)", min: " ({n} min)",
    away: "Claude is not waiting for this page", awayHint: "It is at its prompt. What you send is saved; ask it to go on in the terminal.",
    gone: "The Claude session has ended", goneHint: "What you send is saved; resume the session and ask it to go on.",
    copy: "Copy the resume command", copied: "Copied",
    unknown: "Claude's state is not known", unknownHint: "It may be working or stopped. What you send is saved for the next time it waits.",
    offline: "Cannot reach the server", offlineHint: "Your draft stays in this browser.", sending: "Sending…", failed: "Could not send: "
  };

  /* ---------------- what is kept in the browser ---------------- */
  function recall(store, key, or) {
    try { var v = JSON.parse(window[store].getItem("lp-" + key + ":" + core.pid)); return v == null ? or : v; } catch (e) { return or; }
  }
  function keep(store, key, v) {
    try { window[store].setItem("lp-" + key + ":" + core.pid, JSON.stringify(v)); } catch (e) { /* storage blocked */ }
  }

  var items = [], read = 0, rev = null, loading = false;         // the thread, as of revision rev
  var view = recall("sessionStorage", "view", "closed");         // "closed" (one line), "latest" exchange, "all"
  var folded = recall("sessionStorage", "folded", false);        // the reader folded it: replies do not open it
  var seen = recall("localStorage", "seen", 0);                  // replies already shown
  var mode = null;                                               // null, "ask" (approve with text?), "revoke"
  var tall = false;  // the input grew when it got the focus; it does not shrink on blur, which would move what is being clicked
  var busy = false, failure = "", copied = false, thinkingFrom = 0, logKey = "", loaded = document.readyState === "complete";
  var host, root, ui = {}, band = null, spacer, ro = null, watched = [];

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function button(cls, text, fn) {
    var b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }
  function fmt(s, n) { return s.replace("{n}", n); }
  function time(iso) {
    var d = new Date(iso || ""), now = new Date();
    if (isNaN(d)) return "";
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return (d.toDateString() === now.toDateString() ? "" : (d.getMonth() + 1) + "/" + d.getDate() + " ") + p(d.getHours()) + ":" + p(d.getMinutes());
  }
  function claude() { var s = core.state(); return (s && s.claude) || {}; }
  function approval() { var s = core.state(); return (s && s.approval) || null; }

  /* ---------------- Claude's replies: a small Markdown subset, never HTML ---------------- */
  function target(id) {
    try { id = decodeURIComponent(id); } catch (e) { /* use it as it is */ }
    return document.getElementById(id);
  }
  function go(id) {
    var t = target(id);
    if (!t) { logKey = ""; render(); return; }
    for (var d = t; d; d = d.parentElement) if (d.tagName === "DETAILS") d.open = true;
    if (host.offsetWidth > window.innerWidth * 0.8) { view = "closed"; render(); }  // the box would hide the place
    var margin = t.style.scrollMarginTop, calm = window.matchMedia("(prefers-reduced-motion:reduce)").matches;
    t.style.scrollMarginTop = "72px";
    t.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
    t.style.scrollMarginTop = margin;
    if (t.animate) t.animate([{ backgroundColor: "#ffd95a", boxShadow: "0 0 0 6px #ffd95a", color: "#1d2329" },
      { backgroundColor: "#ffd95a", boxShadow: "0 0 0 6px #ffd95a", color: "#1d2329", offset: 0.7 }, {}], 2600);
  }
  function link(text, href) {
    var a = el("a", "", text), u;
    if (href.charAt(0) === "#") {
      a.href = href;
      a.addEventListener("click", function (e) { e.preventDefault(); go(href.slice(1)); });
      if (!loaded || target(href.slice(1))) return a;
      var s = el("span");
      s.appendChild(a);
      s.appendChild(el("span", "dim", T.missing));
      return s;
    }
    try { u = new URL(href, location.href); } catch (e) { return document.createTextNode(text); }
    if (u.protocol !== "http:" && u.protocol !== "https:") return document.createTextNode(text);
    a.href = u.href; a.target = "_blank"; a.rel = "noopener noreferrer";
    return a;
  }
  function inline(parent, text) {
    var re = /`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^()\s]+)\)/g, at = 0, x;
    while ((x = re.exec(text))) {
      parent.appendChild(document.createTextNode(text.slice(at, x.index)));
      parent.appendChild(x[1] ? el("code", "", x[1]) : x[2] ? el("b", "", x[2]) : link(x[3], x[4]));
      at = re.lastIndex;
    }
    parent.appendChild(document.createTextNode(text.slice(at)));
  }
  function block(tag, text) {
    var e = el(tag), x = /^(answer|change):\s*/i.exec(text);
    if (x) { e.appendChild(el("span", "tag", T[x[1].toLowerCase()])); text = text.slice(x[0].length); }
    inline(e, text);
    return e;
  }
  function markdown(parent, text) {
    var para = [], list = null;
    function flush() { if (para.length) parent.appendChild(block("p", para.join("\n"))); para = []; }
    text.split(/\r?\n/).forEach(function (line) {
      var x = /^\s*[-*]\s+(.*)$/.exec(line);
      if (x) {
        flush();
        if (!list) { list = el("ul"); parent.appendChild(list); }
        list.appendChild(block("li", x[1]));
        return;
      }
      list = null;
      if (!line.trim()) { flush(); return; }
      if (/^(answer|change):/i.test(line)) flush();
      para.push(line);
    });
    flush();
  }
  function plain(text) {
    return text.replace(/^\s*(?:[-*]\s+)?(?:answer|change):\s*/gim, "").replace(/\[([^\]]+)\]\([^()\s]+\)/g, "$1").replace(/[`*]/g, "").replace(/\s+/g, " ");
  }

  /* ---------------- messages ---------------- */
  function did(m) { return m.action === "approve" ? T.didApprove : m.action === "unapprove" ? T.didUnapprove : ""; }
  function message(m) {
    var box = el("div", "m " + m.who), b = el("div", "b");
    box.appendChild(el("div", "dim", (m.who === "you" ? T.you : "Claude") + " " + time(m.at)));
    if (m.who === "claude") markdown(b, m.text);
    else b.textContent = [did(m), m.note].filter(Boolean).join("\n") || T.empty;
    box.appendChild(b);
    if (m.who === "you") {
      var s = claude().status, got = m.round <= read;
      box.appendChild(el("div", got ? "dim" : "un", (m.answers ? T.answers : "") +
        (got ? T.got : s === "thinking" ? T.unreadThinking : s === "waiting" ? T.unread : T.unreadKept)));
    }
    return box;
  }
  function latestFrom() {  // the last exchange: the returns before the last replies, and those replies
    var i = items.length;
    while (i > 0 && items[i - 1].who === "claude") i--;
    while (i > 0 && items[i - 1].who === "you") i--;
    return i;
  }
  function replies() { return items.filter(function (m) { return m.who === "claude"; }).length; }
  function setView(v, byReader) {
    view = v;
    if (byReader) { folded = v === "closed"; keep("sessionStorage", "folded", folded); }
    if (folded) tall = false;
    keep("sessionStorage", "view", v);
  }
  function load() {
    var s = core.state();
    if (!s || s.rev === rev || loading) return;
    var want = s.rev;
    loading = true;
    core.call("GET", core.api + "/thread").then(function (r) { return r.json(); }).then(function (t) {
      items = t.items; read = t.read; rev = want;
      if (seen > replies()) seen = 0;  // the conversation was cleared (open --fresh)
      if (replies() > seen && !folded) setView("latest");
      loading = false;
      render();
      load();
    }, function () { loading = false; setTimeout(load, 2000); });
  }

  /* ---------------- sending ---------------- */
  function send(action, keepText) {
    if (busy) return;
    var data, text = keepText ? "" : ui.note.value;
    failure = "";
    try { data = typeof localPage.collect === "function" ? localPage.collect() : null; }
    catch (e) { failure = T.failed + e.message; render(); return; }
    busy = true; render();
    core.call("POST", core.api + "/return", { action: action, note: text.trim(), payload: data === undefined ? null : data, mtime: core.loaded })
      .then(function () {
        if (!keepText && ui.note.value === text) { ui.note.value = ""; keep("localStorage", "draft", ""); }
        mode = null;
        if (root.activeElement !== ui.note) tall = false;
        if (!folded) setView("latest");
      }, function (e) { failure = T.failed + e.message; })
      .then(function () { busy = false; render(); });
  }
  function approve() {
    if (ui.note.value.trim()) { mode = "ask"; render(); } else send("approve");
  }

  /* ---------------- drawing ---------------- */
  function elapsed() {
    var s = Math.max(0, Math.floor((Date.now() - thinkingFrom) / 1000));
    return s < 60 ? fmt(T.sec, s) : fmt(T.min, Math.floor(s / 60));
  }
  function put(e, text) { if (e.textContent !== text) e.textContent = text; }  // no needless aria-live announcements
  function renderStatus() {
    var c = claude().status, s = core.offline() ? ["offline", T.offline, T.offlineHint]
      : c === "waiting" ? (approval() ? ["waiting", T.waitingBg, T.waitingBgHint] : ["waiting", T.waiting, ""])
      : c && T[c] ? [c, T[c], T[c + "Hint"]] : ["", "", ""];
    ui.status.className = "st " + s[0];
    put(ui.label, s[1]);
    put(ui.elapsed, s[0] === "thinking" ? elapsed() : "");
    put(ui.hint, failure || (busy ? T.sending : s[2]));
    ui.hint.classList.toggle("bad", !!failure);
    ui.resume.hidden = !(s[0] === "gone" && claude().resume);
    put(ui.resume, copied ? T.copied : T.copy);
  }
  function renderLog() {
    var from = view === "latest" ? latestFrom() : 0, n = items.length, open = view !== "closed" && n > 0;
    ui.head.hidden = ui.log.hidden = !open;
    ui.peek.hidden = open || !n;
    if (open && replies() !== seen) { seen = replies(); keep("localStorage", "seen", seen); }
    put(ui.title, view === "all" ? fmt(T.all, n) : T.latest);
    put(ui.more, view === "all" ? T.showLatest : fmt(T.showAll, n));
    ui.more.hidden = view === "latest" && from === 0;
    put(ui.openAll, fmt(T.all, n));
    if (n) {
      var last = items[n - 1];
      ui.fresh.hidden = replies() <= seen;
      put(ui.line, (last.who === "you" ? T.you : "Claude") + " " + time(last.at) + "  " +
        (last.who === "claude" ? plain(last.text) : [did(last), last.note].filter(Boolean).join(" ") || T.empty));
    }
    ui.log.style.maxHeight = Math.max(120, Math.min(window.innerHeight * (view === "all" ? 0.55 : 0.4), window.innerHeight - 300)) + "px";
    var unread = items.some(function (m) { return m.who === "you" && m.round > read; });  // its label depends on the state
    var key = JSON.stringify([view, rev, unread && claude().status, loaded, open]);
    if (key === logKey) return;
    var moved = !logKey || JSON.parse(logKey)[0] !== view || JSON.parse(logKey)[1] !== rev;
    logKey = key;
    ui.log.textContent = "";
    if (!open) return;
    items.slice(from).forEach(function (m) { ui.log.appendChild(message(m)); });
    // show the end, but the beginning of a last message that is taller than the box
    if (moved) ui.log.scrollTop = Math.min(ui.log.scrollHeight, ui.log.lastChild.offsetTop - ui.log.offsetTop - 8);
  }
  function renderApproval() {
    var a = approval(), when = a ? T.approved + " " + time(a.at) : "", strip = ui.strip, off = busy || core.offline();
    var key = JSON.stringify([a, mode, off]);
    if (strip.dataset.key !== key) {
      strip.dataset.key = key;
      strip.textContent = "";
      strip.hidden = !a && mode !== "ask";
      strip.classList.toggle("ask", mode === "ask");
      var acts = [];
      if (mode === "ask") {
        strip.appendChild(el("span", "", T.ask));
        acts = [button("act", T.askApprove, function () { send("approve"); }), button("act", T.askReturn, function () { send("return"); }),
          button("act", T.cancel, function () { mode = null; render(); })];
      } else if (a && mode === "revoke") strip.appendChild(el("span", "", T.unapproving));
      else if (a) {
        strip.appendChild(el("span", "", "✓ " + when + (a.delivered ? "" : T.late)));
        if (a.stale) {
          strip.appendChild(el("span", "", T.stale));
          acts.push(button("act", T.restamp, function () { send("approve", true); }));
        }
        var u = button("act", T.unapprove, function () { mode = "revoke"; render(); ui.note.focus({ preventScroll: true }); });
        u.id = "lp-unapprove";
        acts.push(u);
      }
      var group = el("div", "acts");
      acts.forEach(function (b) { b.disabled = off; group.appendChild(b); });
      strip.appendChild(group);
    }
    var title = document.title.replace(/^✓ /, "");
    if (document.title !== (a ? "✓ " : "") + title) document.title = (a ? "✓ " : "") + title;
    var flow = /^(block|flow-root)$/.test(window.getComputedStyle(document.body).display);  // a flex or grid body: it would break the layout
    if (a && flow && !band) {
      band = el("div");
      band.id = "lp-approved";
      var s = band.attachShadow({ mode: "open" });
      s.appendChild(el("style", "", BAND_CSS));
      s.appendChild(el("div"));
      document.body.insertBefore(band, document.body.firstChild);
    } else if (!(a && flow) && band) { band.remove(); band = null; }
    if (band) put(band.shadowRoot.lastChild, "✓ " + when + (a.stale ? " ・ " + T.stale : ""));
  }
  function render() {
    if (!host) return;
    if (mode === "revoke" && !approval()) mode = null;
    renderLog();
    renderApproval();
    renderStatus();
    var off = busy || core.offline(), revoke = mode === "revoke";
    put(ui.ret, revoke ? T.unapproveSend : T.ret);
    ui.note.placeholder = revoke ? T.reason : T.note;
    ui.note.classList.toggle("tall", tall || !!ui.note.value || revoke);
    ui.approve.hidden = !!approval();
    ui.cancel.hidden = !revoke;
    ui.ret.disabled = ui.approve.disabled = off || mode === "ask";
    ui.box.classList.toggle("waiting", claude().status === "waiting" && !core.offline());
    ui.box.classList.toggle("approved", !!approval());
  }
  core.onChange(function () {
    if (claude().status === "thinking") thinkingFrom = Date.now() - claude().elapsed * 1000;
    if (claude().status !== "gone") copied = false;
    load();
    render();
  });
  setInterval(function () { if (host && claude().status === "thinking") renderStatus(); }, 1000);

  /* ---------------- the box ---------------- */
  var CSS = ":host{--bg:#fff;--ink:#1d2329;--dim:#4b5560;--line:#c9d0d8;--blue:#2f6fdb;--blue-t:#1f57b8;--blue-s:#e8f0fd;--ok:#1f5a31;--ok-s:#dff0e3;--ok-l:#7db98c;--amber:#8a5200;--red:#a3362b}" +
    "@media (prefers-color-scheme:dark){:host{--bg:#1e2329;--ink:#e5e9ee;--dim:#a9b3bd;--line:#3a434d;--blue-t:#8fb0ee;--blue-s:#24324a;--ok:#93d6a3;--ok-s:#1a3221;--ok-l:#3f7a50;--amber:#f0b062;--red:#f08a7e}}" +
    "*{box-sizing:border-box}[hidden]{display:none!important}" +
    ".box{display:flex;flex-direction:column;overflow:hidden;border-radius:10px;background:var(--bg);color:var(--ink);border:1px solid var(--line);box-shadow:0 4px 14px rgba(0,0,0,.16);" +
    "font:13px/1.5 system-ui,-apple-system,'Segoe UI','Hiragino Sans','Meiryo',sans-serif;text-align:left;letter-spacing:normal}" +
    ".box.waiting{border-color:var(--blue);box-shadow:0 0 0 2px rgba(47,111,219,.25),0 4px 14px rgba(0,0,0,.16)}.box.approved{border-color:var(--ok-l);box-shadow:0 0 0 2px var(--ok-s),0 4px 14px rgba(0,0,0,.16)}" +
    "button{font:inherit;cursor:pointer}button:disabled{opacity:.55;cursor:default}button:focus-visible,a:focus-visible,textarea:focus-visible{outline:2px solid var(--blue);outline-offset:1px}" +
    ".lk{color:var(--blue-t);background:none;border:0;padding:4px 0;font-size:12.5px;text-decoration:underline;text-underline-offset:2px;white-space:nowrap}" +
    ".bar{display:flex;gap:10px;align-items:center;padding:4px 10px;border-bottom:1px solid var(--line);font-size:12.5px}.bar b,.bar .line{flex:1;min-width:0}.line{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}" +
    ".new{font-size:11px;font-weight:700;padding:0 6px;border-radius:4px;background:var(--blue);color:#fff}" +
    ".log{overflow-y:auto;overscroll-behavior:contain;padding:10px;display:grid;gap:10px;align-content:start}.m{display:grid;gap:2px;max-width:92%;min-width:0}.m.you{justify-self:end}.m.you>.dim,.m.you>.un{text-align:right}" +
    ".dim,.un{font-size:11.5px;color:var(--dim)}.un{color:var(--amber)}.b{overflow-wrap:anywhere;white-space:pre-wrap;min-width:0}.you .b{justify-self:end;background:var(--blue-s);border-radius:10px 10px 2px 10px;padding:6px 10px}" +
    ".claude .b{display:grid;gap:5px;white-space:normal}.b p{margin:0;white-space:pre-wrap}.b ul{margin:0;padding-left:1.3em;display:grid;gap:3px}.b a{color:var(--blue-t)}.b code{font:12px ui-monospace,Menlo,monospace;background:var(--blue-s);padding:0 4px;border-radius:3px}" +
    ".tag{display:inline-block;font-size:11px;line-height:1.6;padding:0 6px;margin-right:5px;border-radius:4px;border:1px solid var(--line);color:var(--dim)}" +
    ".strip{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;padding:7px 10px;background:var(--ok-s);color:var(--ok);font-weight:600}.acts{display:flex;flex-wrap:wrap;gap:6px;margin-left:auto}.strip.ask{background:var(--blue-s);color:var(--blue-t)}" +
    ".act{min-height:34px;padding:0 10px;border:1px solid currentColor;border-radius:6px;background:transparent;color:inherit;font-size:12.5px;font-weight:600}" +
    ".st{padding:7px 10px 0;font-size:12px;color:var(--dim)}.st .lk{display:block}.st .l{display:flex;align-items:center;gap:7px;font-size:12.5px;font-weight:600}.st:not([class*=' ']) .l,.st[class='st '] .l{display:none}" +
    ".waiting .l{color:var(--blue-t)}.thinking .l{color:var(--amber)}.offline .l,.bad{color:var(--red)}" +
    ".ic{flex:none;width:9px;height:9px;border-radius:50%;border:2px solid var(--dim)}.waiting .ic{border-color:var(--blue);background:var(--blue)}.gone .ic{border-radius:1px;background:var(--dim)}.unknown .ic{border-style:dotted}" +
    ".offline .ic{border-color:var(--red);border-radius:1px;transform:rotate(45deg)}.thinking .ic{border-color:var(--amber);border-right-color:transparent;animation:lp-turn 1s linear infinite}@keyframes lp-turn{to{transform:rotate(360deg)}}" +
    ".row{display:flex;gap:6px;align-items:flex-end;padding:8px 10px 10px}textarea{flex:1;min-width:0;height:44px;margin:0;resize:none;padding:6px 8px;border-radius:6px;border:1px solid var(--line);background:transparent;color:inherit;font:inherit}" +
    "textarea.tall{height:88px}.row button{min-height:44px;min-width:44px;padding:0 12px;border-radius:6px;border:1px solid var(--blue);font-weight:600;white-space:nowrap}" +
    ".pri{background:var(--blue);color:#fff}.sec{background:transparent;color:var(--blue-t)}.row .quiet{background:transparent;color:var(--dim);border-color:var(--line)}" +
    "@media (prefers-reduced-motion:reduce){.thinking .ic{animation:none}}";
  var BAND_CSS = "div{padding:7px 16px;background:#dff0e3;color:#1f5a31;border-bottom:1px solid #7db98c;font:600 13px/1.5 system-ui,-apple-system,'Segoe UI','Hiragino Sans','Meiryo',sans-serif;text-align:left}" +
    "@media (prefers-color-scheme:dark){div{background:#1a3221;color:#93d6a3;border-color:#3f7a50}}";
  function place() {
    if (!host) return;
    // sit above the page's own fixed bars at the bottom of the screen (a toolbar, a reply bar) where the box
    // would cover them, as on a narrow screen; overlays that cover much of the screen are not bars
    var b = host.getBoundingClientRect(), vh = window.innerHeight, lift = 0, kids = document.body.children;
    for (var i = 0; i < kids.length; i++) {
      var e = kids[i];
      if (e === host || e === spacer || e === band || window.getComputedStyle(e).position !== "fixed") continue;
      if (ro && watched.indexOf(e) < 0) { watched.push(e); ro.observe(e); }
      var r = e.getBoundingClientRect();
      if (!r.width || !r.height || r.height > vh / 3 || r.bottom < vh - 80) continue;
      if (r.right <= b.left || r.left >= b.right) continue;
      lift = Math.max(lift, vh - r.top + 8);
    }
    host.style.bottom = lift ? lift + "px" : "max(12px,env(safe-area-inset-bottom,0px))";
    spacer.style.height = (host.offsetHeight + lift + 24) + "px";
  }
  function copyResume() {
    var cmd = claude().resume || "", ta = el("textarea");
    function done() { copied = true; renderStatus(); }
    function old() {  // no clipboard API (or it was refused): select and copy
      ta.value = cmd; root.appendChild(ta); ta.select();
      try { if (document.execCommand("copy")) done(); } finally { ta.remove(); }
    }
    if (navigator.clipboard) navigator.clipboard.writeText(cmd).then(done, old); else old();
  }
  function build() {
    if (document.getElementById("lp-bar")) return;
    var style = el("style", "", "@media print{#lp-bar,#lp-spacer,#lp-approved{display:none!important}}");
    style.id = "lp-style";
    document.head.appendChild(style);
    host = el("div");
    host.id = "lp-bar";
    host.style.cssText = "position:fixed;left:max(12px,env(safe-area-inset-left,0px));width:min(400px,calc(100vw - 24px));z-index:2147483000;margin:0;padding:0";
    root = host.attachShadow({ mode: "open" });
    root.appendChild(el("style", "", CSS));
    var box = ui.box = el("div", "box");
    box.setAttribute("role", "region"); box.setAttribute("aria-label", T.region);
    ui.head = el("div", "bar"); ui.title = el("b");
    ui.more = button("lk", "", function () { setView(view === "all" ? "latest" : "all", true); render(); });
    ui.fold = button("lk", T.fold, function () { setView("closed", true); render(); });
    ui.fold.id = "lp-fold";
    [ui.title, ui.more, ui.fold].forEach(function (e) { ui.head.appendChild(e); });
    ui.log = el("div", "log"); ui.log.id = "lp-log"; ui.log.setAttribute("role", "log"); ui.log.tabIndex = 0;
    ui.peek = el("div", "bar"); ui.fresh = el("span", "new", T.isNew); ui.line = el("span", "line");
    ui.openAll = button("lk", "", function () { setView(replies() > seen ? "latest" : "all", true); render(); });
    ui.openAll.id = "lp-open";
    [ui.fresh, ui.line, ui.openAll].forEach(function (e) { ui.peek.appendChild(e); });
    ui.strip = el("div", "strip"); ui.strip.id = "lp-strip";
    ui.status = el("div", "st"); ui.status.id = "lp-status";
    var l = el("div", "l"); ui.label = el("span"); ui.label.setAttribute("aria-live", "polite");
    ui.elapsed = el("span"); ui.elapsed.setAttribute("aria-hidden", "true"); ui.elapsed.style.marginLeft = "-7px";
    [el("span", "ic"), ui.label, ui.elapsed].forEach(function (e) { l.appendChild(e); });
    ui.hint = el("span"); ui.hint.setAttribute("aria-live", "polite");
    ui.resume = button("lk", "", copyResume);
    [l, ui.hint, ui.resume].forEach(function (e) { ui.status.appendChild(e); });
    var row = el("div", "row");
    ui.note = el("textarea"); ui.note.id = "lp-note"; ui.note.setAttribute("aria-label", T.note);
    // localStorage has the draft of the tab that typed last; after a reload, this tab's own text goes first
    var own = recall("sessionStorage", "draft", null);
    ui.note.value = own === null ? recall("localStorage", "draft", "") : own;
    keep("sessionStorage", "draft", null);
    window.addEventListener("pagehide", function () { keep("sessionStorage", "draft", ui.note.value); });
    ui.note.addEventListener("input", function () { keep("localStorage", "draft", ui.note.value); });
    ui.note.addEventListener("focus", function () { tall = true; render(); });
    ui.note.addEventListener("compositionstart", function () { core.holdReload(true); });
    ui.note.addEventListener("compositionend", function () { setTimeout(function () { core.holdReload(false); }, 0); });
    ui.note.addEventListener("keydown", function (e) {
      if (e.isComposing) return;
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!ui.ret.disabled) ui.ret.click(); }
      else if (e.key === "Escape" && mode) { mode = null; render(); }
    });
    ui.ret = button("pri", "", function () { send(mode === "revoke" ? "unapprove" : "return"); }); ui.ret.id = "lp-return";
    ui.approve = button("sec", T.approve, approve); ui.approve.id = "lp-approve";
    ui.cancel = button("quiet", T.cancel, function () { mode = null; render(); }); ui.cancel.id = "lp-cancel";
    [ui.note, ui.ret, ui.approve, ui.cancel].forEach(function (e) { row.appendChild(e); });
    [ui.head, ui.log, ui.peek, ui.strip, ui.status, row].forEach(function (e) { box.appendChild(e); });
    root.appendChild(box);
    spacer = el("div");
    spacer.id = "lp-spacer"; spacer.setAttribute("aria-hidden", "true");
    document.body.appendChild(spacer);
    document.body.appendChild(host);
    load();
    render();
    if (window.ResizeObserver) { ro = new ResizeObserver(place); ro.observe(host); }
    if (window.MutationObserver) new MutationObserver(place).observe(document.body, { childList: true });
    place();
    window.addEventListener("resize", function () { render(); place(); });
    var caret = recall("sessionStorage", "caret", null);
    if (caret) { keep("sessionStorage", "caret", null); ui.note.focus({ preventScroll: true }); ui.note.setSelectionRange(caret[0], caret[1]); }
  }
  core.beforeReload(function () {
    if (root && root.activeElement === ui.note) keep("sessionStorage", "caret", [ui.note.selectionStart, ui.note.selectionEnd]);
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
  else build();
  window.addEventListener("load", function () { loaded = true; render(); place(); });
})();
