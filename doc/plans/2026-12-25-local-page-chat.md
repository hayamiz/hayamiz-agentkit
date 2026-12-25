# local page conversation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Turn the return bar into a lasting conversation with Claude's replies, a revocable approval and a truthful display of Claude's state.

**Architecture:** The store gains replies, delivery of all unread returns, the approval derived from the returns, and session records. The server adds the thread, the state and a session-event endpoint; the CLI sends the session and an optional reply, and gets `status` and a hidden `_hook`. The box moves to its own script `chat.js`, served after `client.js` as one file.

**Tech Stack:** Python 3.8+ standard library, plain browser JavaScript, `/bin/sh`, `unittest`, Playwright in Docker for the browser check.

**Spec:** `doc/specs/2026-12-25-local-page-chat-design.md`

## Global Constraints

- All constraints of `doc/plans/2026-12-23-local-page.md` hold (standard library only, loopback only, atomic writes, Host/Origin checks, English code and docs).
- Existing result keys keep their meaning; new keys are only added. `format` stays `local-page/v1`.
- Version `0.2.0` in `plugin.json` and `local_page.__version__`.
- UI strings in Japanese when `navigator.language` starts with `ja`, else English.
- No commits without the user's yes.

## Review Focus

1. **Two returns while Claude works**: both notes reach Claude, oldest first. Task 1 `test_take_result_has_all_messages`.
2. **The waiting CLI is killed (2-hour limit)**: the page stops saying "waiting" within seconds, and a return made then stays unread for the next `open`. Task 2 `test_dead_waiter_is_dropped`.
3. **A late `Stop` from the previous turn** arrives after a return was delivered: still "thinking". Task 1 `test_session_event_order`.
4. **A reply with HTML in it** (`<img onerror>`): shown as text. Task 4 browser check.
5. **A live reload while the user types**: draft, focus and caret stay. Task 4 browser check.

---

### Task 1: Store

**Files:** Modify `scripts/local_page/store.py`; Test `tests/test_store.py`

**Interfaces — Produces:**
- `add_reply(pid, text) -> None`
- `thread(pid) -> {"items": [...], "read": int}`; item `{"who": "you", "round", "action", "note", "at", "answers": bool}` or `{"who": "claude", "text", "at"}`
- `rev(pid) -> str`: changes whenever the thread or the read mark does
- `approval(pid, mtime=None) -> None | {"round", "at", "stale", "delivered"}`
- `take_result` result gains `messages`, `approved`
- `set_session(sid, info)`, `session(sid) -> dict | None`, `session_event(sid, event, at, busy=False) -> bool`; `register(..., session=None)` stores the session id in `meta.json`

- [x] **Step 1: failing tests**: `test_take_result_has_all_messages` (rounds 1–3 with notes a, b, c after round 1 was read: `messages` notes `["b", "c"]`, `skipped_unread` 1); `test_thread_order` (return, reply, two returns, reply → you, claude, you, you, claude); `test_approval` (approve → set, `delivered` False until taken; other mtime → `stale`; unapprove → None; an approve without `page_mtime` is never stale); `test_fresh_clears_replies`; `test_session_event_order` (busy at 10, `Stop` at 9 ignored, `Stop` at 11 → idle, `SessionEnd` → ended, a new `set_session` revives it); `test_prune_unreferenced_sessions`.
- [x] **Step 2: run, see them fail; implement; run, see them pass.**

### Task 2: Server

**Files:** Create `scripts/local_page/proc.py`; Modify `scripts/local_page/server.py`; Test `tests/test_server.py`

**Interfaces:**
- Consumes: Task 1
- Produces: `proc.start_time(pid) -> str` (`""` when gone; `/proc/<pid>/stat` field 22, else `ps -o lstart=`), `proc.cwd(pid) -> str | None`; `GET pages/<id>/thread`; `POST /_lp/api/session-event {session, event, at, busy}` (token); `POST pages` takes `session {id, pid, start, cwd}` and `reply`; `POST return` takes `action: unapprove` and `mtime`; state event `{"claude": {"status": waiting|thinking|away|gone|unknown, "elapsed", "resume"}, "approval", "rev", …}` next to the existing keys

- [x] **Step 1: failing tests**: `test_claude_status` (open wait → waiting; return → thinking with no grace delay; `Stop` → away; dead pid → gone with `resume` containing `claude --resume <id>`; no session → unknown after a delivery); `test_dead_waiter_is_dropped`; `test_reply_and_thread`; `test_unapprove`; `test_session_event_needs_token`; `test_client_js_has_both_parts`.
- [x] **Step 2: run, see them fail; implement; run, see them pass.**

### Task 3: CLI and hooks

**Files:** Modify `scripts/local_page/cli.py`; Create `scripts/session-hook`, `hooks/hooks.json`; Test `tests/test_cli.py`, `tests/test_packaging.py`

**Interfaces — Produces:** `open --reply FILE` (`-` is stdin; exit 2 when missing or empty), `status PAGE`, `_hook EVENT` (reads the hook JSON on stdin, never fails the hook), `list` showing approved pages

- [x] **Step 1: failing tests**: `test_open_with_reply`, `test_reply_missing_or_empty_exit_2`, `test_status_command`, `test_hook_updates_session` (through `session-hook`, daemon up and down), `test_hook_ignores_other_sessions` (no state directory created), `test_hooks_manifest` (six events, all `async` but `SessionEnd`).
- [x] **Step 2: run, see them fail; implement; run, see them pass.**

### Task 4: The box

**Files:** Create `scripts/local_page/chat.js`; Modify `scripts/local_page/client.js` (bar removed, `localPage.__core` for `chat.js`); Test `tests/browser_check.py`, `tests/sample_page.html` (a `<details id="cost">` target)

- [x] **Step 1: extend the browser check**: the nine existing checks on the new box, plus conversation, reply rendering and links, draft across a reload, approve / ask / revoke, state texts, folding.
- [x] **Step 2: implement until it passes; look at the screenshots at 1120 and 390 px, light and dark.**

### Task 5: Skill, docs, real check

**Files:** Modify `skills/local-page/SKILL.md`, `plugin.json`, `__init__.py`, `README.md`, `CLAUDE.md`, the 2026-12-23 spec (pointer), and `plugins/{ticket,refine}` only where their text contradicts the new flow

- [x] **Step 1: write the skill**: replying, waiting after an approval, `status` before an action that cannot be undone, the time limit after an approval.
- [x] **Step 2: full unit suite and browser check once.**
- [x] **Step 3: real check** with a throwaway session and `--plugin-dir`: thinking → waiting, Esc → not waiting, kill → gone.
- [x] **Step 4: one fresh review of the whole change; fix what holds.**
