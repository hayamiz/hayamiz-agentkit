# Local pages: a conversation with Claude, a revocable approval, and Claude's real state

Status: approved by the user on 2026-12-25 on a local page with a working mock
("proceed with the implementation"). Extends
`doc/specs/2026-12-23-local-page-design.md`; plan
`doc/plans/2026-12-25-local-page-chat.md`.

## Intent and why

The user likes local pages but not the return bar:

- a note vanishes from the page once sent, although `results/<n>.json` keeps it;
- there is no answer to a question, and no word on what was changed or where;
- an approval leaves no trace on the page and cannot be taken back;
- while Claude works on a return the bar says "Claude is not waiting", which
  looks the same as a lost connection or a session that is gone.

Found while reading the code, and fixed with it: two returns in a row deliver
only the newest note (`skipped_unread` is a count); a live reload drops a
half-written note; a CLI killed while waiting still counts as waiting for up to
a minute, and a return in that minute is marked read though nobody got it.

## Goals

1. The bar becomes a conversation: every note the user sent and every reply from
   Claude stay on the page, across reloads and daemon restarts, including notes
   sent before this version.
2. Claude's reply answers questions in words, and names each change in one line
   with a link to the changed place.
3. Approval is a state of the page: visible, and revocable.
4. The page tells apart: Claude is waiting / is thinking / is not waiting for
   this page / its session is gone / the server cannot be reached.

Non-goals: threads per paragraph, streaming a reply, editing or deleting sent
messages, sharing. Anti-goals: a state shown that is not true; a message lost
without a word; slowing down sessions that never use a local page.

## Decisions (user, on the page)

| Question | Decision |
|---|---|
| Does Claude keep waiting after an approval? | Yes, in the background |
| Add hooks to the plugin to tell thinking from idle? | Yes |
| How far does the conversation open when a reply arrives? | The latest exchange only |
| Where is "approved" shown? | In the conversation box and as a band at the top of the page |
| Steps to revoke an approval | Two: a field for the reason opens, then "Revoke and return" |
| Send with the keyboard (default, unanswered) | Ctrl+Enter / Cmd+Enter; Enter stays a line break (IME) |
| Offer the resume command when the session is gone (default) | Yes |
| Show notes sent before this version (default) | Yes |

Also on the approved page: an approval not yet delivered says so; pressing
Approve with text in the box asks whether to approve with the comment or to
return it without approving; a box the user folded stays folded when a reply
arrives; an approval survives a later edit of the page but is marked "updated
since"; before an action that cannot be undone Claude checks the approval, stops
if it was revoked, and asks again if the page was updated since.

## Approaches

- **Reply path.** *Chosen: `open --reply FILE`*, one command that posts the reply
  and waits again, so a reply cannot be forgotten. Rejected: replies written into
  the page HTML (lost when the page is regenerated); a separate `reply` command
  (two steps).
- **Conversation box.** *Chosen: the bar at the bottom left grows upward.*
  Rejected: a column docked to a side (fights the page's own fixed bars and
  panes); threads inside the page (needs page-specific markup).
- **Claude's state.** *Chosen: delivery + hooks + a process check.* Rejected: the
  process check alone (cannot tell thinking from idle, and would show "thinking"
  forever after Esc).

## Design

### Messages

- A return is still one file `results/<n>.json`; `action` may now also be
  `unapprove`. It gains `page_mtime`, the version of the page the reader saw.
- Replies are kept in `pages/<id>/replies.json`: `[{"text", "at", "after"}]`,
  `after` being the newest round when the reply was posted. The thread is all
  returns and replies ordered by round, replies after the returns they follow.
- `wait` delivers **all** unread returns: the result JSON gains `messages`
  (`[{round, action, note, returned_at}]`, oldest first) and `approved`
  (`true`/`false` after them). `action`, `note`, `payload`, `db` stay those of
  the newest return; `skipped_unread` stays.
- A return counts as delivered once a waiting CLI took it. While it waits, the
  server watches the CLI's connection and drops the wait when it closes.

### Reply text

Plain text with a small Markdown subset, built with DOM calls, never as HTML:
paragraphs, `- ` items, `` `code` ``, `**bold**`, `[text](#id)`,
`[text](https://…)`. A paragraph or item starting with `answer:` or `change:`
gets a label (回答 / 修正). A `#id` link opens any closed `<details>` around the
target, scrolls to it and tints it for a moment; a missing target is marked "not
in this version".

### Claude's state

`open` sends the session with the registration: `CLAUDE_CODE_SESSION_ID`,
`CLAUDE_PID` with the process start time, and the process's working directory.
The daemon keeps it in `sessions/<session id>.json` with the phase.

| Shown | When |
|---|---|
| waiting | a CLI waits on this page |
| thinking (with elapsed time) | the session is in a turn: from the delivery of a return, or a `UserPromptSubmit` |
| not waiting for this page | the turn ended (`Stop`, `StopFailure`, `Interrupt`) and no CLI waits |
| session gone | `SessionEnd`, or the process is no longer there (pid and start time) |
| unknown | `open` was not run by Claude Code, or no hook of the session was ever heard and it has been "thinking" for 10 minutes (the plugin was updated while the session ran, so its hooks are not loaded) |
| server unreachable | the event stream is down (known only to the page) |

A `Stop` whose `background_tasks` still has a running task that is not a shell
command (a subagent) does not end the thinking. Events carry the time the hook
started, and an older one never overrides a newer one.

Measured on Claude Code 2.1.358 (2026-12-25): when a background command ends,
`UserPromptSubmit` fires for the turn it starts, and `Stop` at its end; `Stop`
lists `{"id","type":"shell","status":"running",…}`; hooks get the same
`CLAUDE_CODE_SESSION_ID` and `CLAUDE_PID` as Bash commands.

Hooks (`hooks/hooks.json`: the five events above and `SessionStart`, which marks
a resumed session as back; all `async` but `SessionEnd`) run a `/bin/sh` script
that exits at once unless `sessions/$CLAUDE_CODE_SESSION_ID.json` exists.

Checked with a real session and `--plugin-dir` (2026-12-25): waiting; thinking
0.1 s after a return; waiting again with the reply shown; "not waiting" 0.2 s
after Esc; "gone" 3 s after SIGKILL.

### Approval

The state is the newest `approve` or `unapprove` among the returns. The page
shows a green strip in the box, a band at the top of the page (left out when
`<body>` is a flex or grid container, where it would break the layout), and "✓"
before the tab title. "Approve this version" after an update is a new `approve`.
`local-page status PAGE` prints
`{"approved", "approved_at", "changed_since", "unanswered"}` for the check before an
action that cannot be undone.

### The box

Order from the top: messages (folded: one line of the newest), approval strip,
Claude's state, input and buttons. It lives in a shadow root, so page styles
cannot reach it. The draft is kept in `localStorage` per page, and focus and
caret survive a live reload; a reload waits while an input method is composing.
The input grows on focus and does not shrink on blur: shrinking moved the button
being pressed, and the click was lost.

### Changes after the review of the implementation (2026-12-25)

- One wait per page and session: a newer `open` ends the older one (HTTP 410, exit
  code 4), or both would get the next return. Waits of other sessions go on.
- A wait ends when its Claude process is gone, which is looked up again before a
  return is handed over: the CLI outlives a killed Claude and would swallow it.
- `status` lists `unanswered`: the returns Claude had not received when it last
  replied. A count of undelivered ones missed a comment that the background wait
  had already taken.
- An approval made by 0.1.x has no page version; it counts as changed when the file
  is newer than the approval.
- `--fresh` keeps the round numbers going, so a wait from before gets the next return.
- "Thinking" after `Stop` only while a `subagent` or `workflow` runs (a `monitor` may
  never end), and a return delivered after `/clear` does not revive the old session.
- `session-hook` takes the time before it starts Python, so that a `Stop` and the
  next turn's `UserPromptSubmit` keep their order.
- The receipt during a turn reads 「未読（Claudeが次に待つと届きます）」 instead of
  「作業が終わると届きます」: with several pages of one session, Claude may not wait on
  this one again.
- A tab keeps its own draft over a reload; the shared one is for a new tab.

## Left to the builder

Wording of hints, sizes and colours, poll intervals, file split of the client.
