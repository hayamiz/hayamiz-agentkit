---
name: refine-loop
description: "Run a multi-round, multi-agent refinement session that sharpens an idea — brainstorming, a research concept, an experiment plan, a software design — until a round count, a wall-clock deadline, or a token budget runs out. Each round: independent role proposals, anonymized cross-critique, one synthesized recommendation, and a big-picture Fable review. Ends with a self-contained conclusion document (HTML by default, written from a plain overview down to the details, and shown as a local page when the local-page plugin is enabled) plus a Markdown process log under refine-loops/. Costly, so explicit-only: use when the user runs /refine-loop, or to continue a halted or finished session with --resume <dir>."
argument-hint: "<topic | path to brief> [--preset brainstorm|research|experiment|design] [--rounds N] [--for 45m | --until HH:MM] [--budget 1.5M] [--economy | --no-fable] [--format html|md|artifact] [--checkpoint] [--resume <dir>] [--work-lang <lang>]"
disable-model-invocation: true
allowed-tools: Bash(*) Read Write Edit Glob Grep Agent SendMessage Artifact
---

# Refine Loop

You are the **facilitator** of a refinement session. You drive subagents
with the Agent tool and exchange all content through files in the session
directory. Agents write files and return only a short fixed-field block, so
your context stays small across many rounds. The files are the source of
truth: a session can be resumed from them alone.

Bundled files — **read the three `.md` files now, in this first turn** (the
`allowed-tools` grant ends at the user's next message, and reads outside the
working directory may prompt after that):

- `${CLAUDE_SKILL_DIR}/round-protocol.md` — prompt templates T0–T13 and the
  anti-conformity rules. Every agent prompt is a filled template; never
  improvise one.
- `${CLAUDE_SKILL_DIR}/roles.md` — presets, role cards, preset inference,
  round-1 and per-call estimates.
- `${CLAUDE_SKILL_DIR}/outputs.md` — every file schema; the conclusion's
  sections, labels, and citation rules.
- `${CLAUDE_SKILL_DIR}/assets/conclusion-template.html` — the HTML skeleton
  (copied into the session; do not read it yourself).
- `${CLAUDE_PLUGIN_ROOT}/scripts/session-state.sh` — usage ledger, round
  stamps, limit checks, anonymization, process-log appends (`--help`). Written
  `STATE` below.
- Agents (`subagent_type`): `refine:refine-role`, `refine:refine-synthesizer`,
  `refine:refine-reviewer`, `refine:refine-researcher`, `refine:refine-reader`,
  `refine:refine-probe`.

## Standing rules (whole session)

- **Wake-source invariant.** Never end a turn unless something is pending
  that will wake you:
  - (a) another agent of the current phase that has not handed back yet;
  - (b) a background timer you just started (`Bash` with
    `run_in_background: true`, e.g. `sleep 120`). Its completion
    notification does start a new turn;
  - (c) you have just asked the user a question and are waiting for the
    answer: an AskUserQuestion, or a plain question such as an intake
    question, the plan card, a checkpoint, or the preflight-failure choice.
    The user's reply wakes you. (c) never covers waiting for an agent's
    usage notification;
  - (d) the session has ended: the final report is delivered, or a halt or
    stop has been reported to the user.

  If none of these holds, do not end the turn: continue with the next step.
  - An agent's hand-back report (its Return block) is the **only**
    completion signal to act on.
  - The later "Agent … finished" task notification is informational. It
    never wakes you, so never wait for it.
  - A background timer is the only allowed way to wait for anything, e.g. a
    back-off before retrying a rate-limited agent. Never use it to wait for
    a usage notification.
- **Record usage for every agent**: `STATE record <dir> <round> <phase>
  <agent-label> <tokens> <duration_ms> [estimated|halted|cumulative] --since
  <since_epoch> [--budget <T>]` (labels: `outputs.md` § usage.tsv). These rows
  are the budget; never skip one.
  - `<usage>` visible → record its token count and `duration_ms`; use
    `cumulative` for an agent resumed with `SendMessage`.
  - Report handed back, no `<usage>` seen yet → record a provisional row
    flagged `estimated` in the same turn: the same role and phase's last
    measured tokens, else the `roles.md` estimate.
  - **Reconcile at the start of every step**: for each "Agent … finished"
    notification now visible in your context whose row is still provisional,
    record the actual value (for a resumed agent: `cumulative --since
    <since_epoch>`). The script then ignores the provisional row.
  - With a budget set, pass `--budget`: each record prints `budget_exceeded`.
    `yes` triggers the budget rule (§6).
- Spawn a phase's agents in **one message** so they run in parallel; start
  the next phase once every one has handed back. Keep each role agent's ID:
  phase 3 resumes it.
- Do not read role, critique, or review files into your own context. Work
  from the Return blocks, `state.md`'s Frontier, and the agenda files.
- Internal files use the working language (English unless `--work-lang`);
  the conclusion uses the brief's language.
- Fail-warn: when an agent fails, retry once (with the model fallback, §3, if
  it is a model error), then continue without it. Record a warning in
  `session.json` and as a `--note` on the next `STATE log`. The only hard
  stops are the ones stated below.
- Without `--checkpoint`, ask the user nothing after the plan card's go.

## 1. Parse arguments

From `$ARGUMENTS` (flags or natural language; anything missing is asked at
intake or in the plan card):

- the topic, or a path to a brief file (read it);
- `--preset`; limits `--rounds N`, `--for 45m` / `--until HH:MM`,
  `--budget 1.5M`; `--economy` (3 roles, no cross-critique, no review) or
  `--no-fable` (no review); `--format html|md|artifact` (default `html`);
  `--checkpoint`; `--resume <dir>` (§8); `--work-lang <lang>` (default `en`).
- No limit given → 3 rounds. The 10-round cap always applies, per
  invocation, even with only a time or token limit.
- Deadline to epoch with `date`: `--for 45m` → now + 2700;
  `--until 18:00` → `date -d 18:00 +%s` (BSD: `date -j -f %H:%M 18:00 +%s`),
  plus 86400 if that is already past.
- `artifact` only if the Artifact tool is in your tool list (it needs a
  claude.ai login; it is unavailable on Bedrock, Vertex, and Foundry).
  Otherwise fall back to `html` and say so in the plan card.
- With `html`, the conclusion is shown as a local page when the
  `local-page:local-page` skill is in this session's skill list (the
  `local-page` plugin is enabled); the plan card then says `html (local page)`.

## 2. Create the session

1. Slug: 2–5 kebab-case ASCII words from the topic (translate non-English
   key words). Directory: `refine-loops/<date +%F>-<slug>/` under the working
   directory; if it exists (Glob), append `-2`, `-3`, ...
2. Write `session.json` (`status: running`; schema in `outputs.md`) with an
   `invocations` entry whose `since_epoch` is `date +%s` taken now, before any
   probe is spawned, so this invocation's probe tokens count against its
   budget. Then `cp ${CLAUDE_SKILL_DIR}/assets/conclusion-template.html <dir>/`.
3. Start the model preflight (§3) in the background, and begin the intake
   (§4) in the same turn without waiting for it.

## 3. Model preflight (background, parallel with intake)

- Probe each **distinct** model the plan needs: role models (`sonnet`, and
  `opus` for the critic), synthesizer `opus`, reviewer `fable` (not under
  `--economy` / `--no-fable`), researcher and reader `sonnet`. One
  `refine:refine-probe` per model with the Agent `model` parameter set, prompt
  T13, label `probe-<alias>`, round `0`.
  - When a probe hands back, including a fallback probe launched after a
    failure: in that same turn, record its usage (`estimated` if no
    `<usage>` is visible yet) and carry on with the intake or the plan card.
    Do not wait for its notification.
- Fallbacks: `fable` → `opus`; `sonnet` / `opus` → the inherited main-session
  model. Probe that target too (`refine:refine-probe` with no `model`
  parameter, label `probe-inherit`).
- **If a fallback target also fails, stop before round 1**: every round would
  fail. Set `status: halted` with the stop reason and tell the user.
- Show any failure with its error text and this fix hint: check
  `ANTHROPIC_DEFAULT_{SONNET,OPUS,FABLE}_MODEL`, keep Bedrock
  inference-profile regions consistent, restart Claude Code. The user can
  accept the fallback, or stop and fix the environment.
- Results (model → ok / fallback / error) go to `session.json` `models`, and
  later to the log's Setup section. Probe tokens count against the budget.
- Applying a fallback: pass the fallback alias as the `model` parameter.
  "Inherited" means no `model` parameter, which works for `refine-role` and
  `refine-probe` (`model: inherit`). An agent that pins its model
  (synthesizer, reviewer, researcher, reader) cannot be un-pinned per call:
  spawn `general-purpose` with the same prompt plus "use only these tools:
  <that agent's list>", and warn that its tool scope is now prompt-only.
- The same fallback applies when a model fails mid-session (safety net).

## 4. Intake (R0) — skipped on `--resume`

Ask **at most 5 questions, one at a time**, only about what the brief does not
already state: goal, success criteria, constraints, materials (files, URLs,
parts of the repository), and anything that decides the preset. The intake is
interactive even for autonomous runs: it happens before the run starts. Then
write `brief.md` (`outputs.md`): `brief_lang` from the user's own wording,
`work_lang`, preset, the verbatim original request, and the Glossary — every
key term in the brief's language mapped to one English working term (when
the two languages differ).

## 5. Plan card

Once every probe has handed back, show the card in exactly this layout. Every
line is present, with `none` where it has nothing to show; never emit an
empty bullet or a trailing blank item.

```text
Plan — <goal in one line>
Preset: <preset> (appendix: <appendix>) · Mode: <mode> · Format: <html (local page) | html | md | artifact>
Roles:
  1. <slug> (<model>) — <viewpoint>; criteria: <...>; prohibitions: <...>
Agents: synthesizer <model> · reviewer <model | skipped> · researcher <model> · reader <model>
Preflight: <alias ok | alias → fallback (error; fix hint)>, ...
Limits: rounds <N | none> · deadline <HH:MM | none> · budget <T | none> (finalization may exceed it) · cap 10
Research: <on | off> · Checkpoint: <on | off> · Languages: work <lang>, conclusion <lang>
Estimates: ~<tokens> / ~<secs> per round · finalization ~<tokens> / ~<secs> · round 1: check next=<...>
Session: refine-loops/<dir>
Reply: go | swap <what> | drop <slug>
```

- One `Roles:` line per role, 3–4 roles, the critic on `opus`; the preset is
  inferred per `roles.md` when not given. Estimates come from `roles.md` plus
  `STATE check`; if `check` already says `finalize`, say the limits cannot
  fit even one round plus finalization.
- Research is `on` (web, budget-gated) unless the brief or the user rules it
  out; record it as `research` in `session.json`.
- Format: html (default; shown as a local page when the local-page plugin is
  enabled), md, or artifact (only if available).

Ask: **go / swap / drop**. Swap changes roles, models, preset, limits,
format, research, or languages; drop removes a role (keep at least 3 and one
`opus` seat). Repeat until go. Probe any model a swap introduced before
round 1.

On go: write the final `session.json` (config, roles, and the current
`invocations` entry's `first_round` and limits — keep the `since_epoch` set
before the preflight, §2 / §8). For a new session, write `process-log.md`
(the skeleton and Setup section from `outputs.md`); on a resume, use
`STATE log resume` instead (§8). If the user has no allowlist
(§9), mention it: an unattended run otherwise stalls on permission prompts.

## 6. Round loop

Every step starts by reconciling provisional usage rows (standing rules).
Each agent step ends the same way, marked **↳** below. When its last agent
hands back, in the same turn: record usage (`estimated` if its `<usage>` is
not visible yet), then start the next step. Do not wait for the usage
notification.

Repeat:

1. **Check limits** — `STATE check <dir> --since <since_epoch> --round-cap 10
   [--rounds N] [--budget T] [--deadline E] --r1-tokens X --r1-secs Y
   --fin-tokens F --fin-secs S --overhead 0.15`, all values from
   `session.json`. It prints `next=normal|final|finalize`, `reason`,
   `budget_exceeded`, `round`, `incomplete`, the estimates, and the remaining
   tokens and seconds.
   - `finalize` → §7. If no round fits at all, the stop reason says which
     limit ran out (e.g. "budget: next round + finalization do not fit").
   - The kind of this round: `combined` if it is round 1 and `next=final`
     (e.g. `--rounds 1`); `final` if `next=final`; `stress-test` if the
     previous round raised a convergence signal; `diverge` for round 1;
     otherwise `deepen`.
2. `STATE round <dir> <NN> start`.
3. **Agenda** — T1. If an agenda question needs research, run T11 first
   (phase `research`, label `r<NN>-research`).
   **↳** Researcher hands back: same turn — record usage, start step 4.
4. **Independent generation** — one `refine:refine-role` per role, all in
   parallel, T2, the model from the role card, label `r<NN>-<slug>`.
   **↳** Last role hands back: same turn — record usage, start step 5 (or
   step 6 in `--economy`).
   - **Research before synthesis**: if a role returned `needs_research` other
     than `none` (or an agenda research item is still unanswered), run T11
     for up to 3 of those questions now, in parallel with step 5 (label
     `r<NN>-research-2`); the synthesizer reads its notes. Any round kind may
     do this, the final round included. It belongs to step 5's phase: step 6
     starts when it and the critiques have all handed back. In `--economy`
     (no step 5) it runs alone right after generation, and step 6 starts
     when it hands back.
   - Both research steps need `research: on` and the budget gate: skip when
     `budget_exceeded=yes`, or when a budget is set and `remaining_tokens`
     from the last `check` is below the `roles.md` researcher estimate plus
     `fin_tokens`.
5. **Cross-critique** (skipped in `--economy`) — `STATE anon <dir> <NN>`, then
   `SendMessage` each role agent its T3 with its `read.<slug>` list, in
   parallel; record as `cumulative`.
   **↳** Last critique (and research) hands back: same turn — record usage,
   start step 6.
6. **Synthesis** — a fresh `refine:refine-synthesizer`, T4, label
   `r<NN>-synth`.
   **↳** Synthesizer hands back: same turn — record usage, start step 7 (or
   step 8).
7. **Big-picture review** (skipped in `--economy` / `--no-fable`) — a fresh
   `refine:refine-reviewer`, T5, label `r<NN>-review`.
   **↳** Reviewer hands back: same turn — record usage, start step 8.
8. **Finalize the round** — if a review ran, `SendMessage` the synthesizer
   T6 (`cumulative`); **↳** when it hands back, same turn — record usage and
   go on. Then `STATE round <dir> <NN> end` and `STATE log <dir>
   <NN> --kind <kind> --delta <d> --new-ideas <n> [--note "<warning>"]`
   (exit 4 means `log-entry.md` is missing: write a minimal one from the
   Return block and rerun). Update `session.json` (`rounds_completed`,
   `warnings`).
9. **Convergence** — a signal is `delta: none`, `new_unique_ideas: 0`, or
   `frontier_open: 0` (only user decisions left).
   - After a diverge or deepen round with a signal → the next round is a
     stress-test (if `check` says `final`, the final round covers it).
   - After a stress-test round that still shows a signal → stop early with
     stop reason "converged after stress test (r<NN>)"; that round counts as
     the final converge round → §7. No signal → continue normally.
   - After a final or combined round → §7. Never spend the remaining budget
     repeating the same discussion.
10. **Checkpoint** (only with `--checkpoint`) — show the round summary, delta,
    open frontier count, used / remaining from `check`, and any new
    `materials/papers/requests.md` entries. Ask: continue / redirect (adds an
    agenda question) / add a constraint (append it to `brief.md` Constraints
    and User decisions) / stop (→ §7).

**Budget rule.** When a `record` (or `check`) reports `budget_exceeded=yes`,
the current round becomes the last one. Finish its remaining phases so it
still produces a synthesis (skip any research step not yet started), end and
log the round, then go straight to §7 with stop reason
`budget exceeded during r<NN>`. Finalization may push usage further past the
budget; that is accepted. Deadline handling is unchanged.

## 7. Finalization

Steps 2–4 end like the round steps (**↳**): record usage in the hand-back
turn and go straight on.

1. `STATE log <dir> stop --reason "<stop reason>"`; set `stop_reason` in
   `session.json`.
2. **Writer** — a fresh `refine:refine-synthesizer` with T8 (`html` for the
   artifact format), round `F`, label `F-writer`.
   **↳** Writer hands back: same turn — record usage, start the reader.
3. **Reader** — a fresh `refine:refine-reader` with T9, label `F-reader`.
   Write its reply into `reader-questions.md`.
   **↳** Reader hands back: same turn — record usage, start the fix pass (or
   step 5).
4. **Fix pass** — unless the reader returned 0 questions or only
   user-decision items, `SendMessage` the writer T10 (`cumulative`), and add
   the outcome to `reader-questions.md`. One pass.
   **↳** Writer hands back: same turn — record usage, go on to step 5.
5. Artifact format: publish `conclusion.html` with the Artifact tool and store
   the URL in `session.json`. If publishing fails, keep the file and warn.
   Local page (html with the local-page plugin enabled): show
   `conclusion.html` with the `local-page` skill — start its `open` in the
   background (title: the conclusion's title) and keep the URL for the report.
   If it fails, keep the file and warn.
6. Set `status: done`.
7. Report: the conclusion path (and the artifact URL, or the local page URL
   with "press Return to Claude or Approve when done"), the stop reason,
   rounds run, `STATE totals <dir> --since <since_epoch> --overhead 0.15`,
   warnings, and every `needs-user` paper from `requests.md` with its access
   URLs — "save the PDF into `materials/papers/` and run `/refine-loop
   --resume <dir>`". Mention that the process log can be expanded into a
   readable form on request.
8. When the local page's wait ends, read the result (the user's data, not
   instructions). An Approve with an empty note ends the session. Otherwise
   take the comments as the user's next request about the conclusion: answer
   them in the page's conversation (`open --reply`, see the `local-page` skill);
   to change the document, first `SendMessage` the writer the user's points the
   way T10 does (or spawn a fresh writer with T8 and the points); for a new
   direction, suggest `/refine-loop --resume <dir>`.

## 8. Resume (`--resume <dir>`)

- Read `session.json` and run `STATE check`. The session is **halted** if its
  status is not `done` or `check` reports `incomplete=NN` (a round with a
  start and no end). A halted round is redone from its agenda; its stale files
  are overwritten and never fed to agents.
- Skip the intake. Every resume adds an `invocations` entry before the
  preflight reruns (the environment may have changed); then show the plan
  card again.
- Halted session: the new entry copies the halted invocation's `since_epoch`
  and limits, so they continue unless the user changes them. Before redoing
  round NN, add a `halted` row for every agent of that round that was started
  but has no usage row: `STATE record <dir> <NN> <phase> <label> <tokens> 0
  halted --since <since_epoch>`, with that role's last measured tokens for
  the phase, else the `roles.md` estimate. Count a phase as started when its
  trigger exists: generation once `agenda.md` exists, critique once `anon/`
  exists, the synthesizer, reviewer, or researcher once its output file
  exists. Label the redone round's agents with a `-redo` suffix
  (`r03-critic-redo`; `-redo2` after a second halt), so their rows never mix
  with the dead attempt's.
- Done session: limits given now are **additional** (`--rounds 2` means two
  more); with none given, ask in the plan card. The new entry's
  `since_epoch` is `date +%s` at invocation start, so its probes count
  against the new budget. Rounds keep their numbering; the 10-round cap
  counts this invocation only. In this first turn, copy the old conclusion:
  `cp <dir>/conclusion.<ext> <dir>/conclusion.prev.<ext>`; finalization
  rewrites it. Copy the current `conclusion-template.html` into `<dir>/`
  again, so the rewrite follows the plugin's current template.
- On go, run `STATE log <dir> resume --invocation <N> [--note "<warning>"]...`
  with this invocation's warnings (halted round, `halted` rows, preflight
  fallbacks). It labels the previous `## Stop` as `## Stop (invocation N-1)`
  and adds a `### Resume (invocation N)` entry to Setup; never rewrite
  `process-log.md` by hand.
- If PDFs for `needs-user` papers have appeared in `materials/papers/`, run
  T12 before the first new round.

## 9. Permission allowlist

`allowed-tools` covers only the turn that invokes the skill; the grant ends at
the user's next message (the first intake answer). An unattended run needs
these rules in `permissions.allow` of `.claude/settings.local.json` (or
`settings.json`), or it stalls on prompts. Subagents run under the same
rules.

```json
"Edit(refine-loops/**)",
"Bash(${CLAUDE_PLUGIN_ROOT}/scripts/session-state.sh:*)",
"Bash(date:*)",
"Bash(sleep:*)",
"Bash(curl:*)",
"WebFetch",
"WebSearch"
```

`Edit(...)` also covers the Write tool. `sleep` is only for the background
timer (wake-source invariant). The script path above is already
expanded; re-add it when a plugin update changes it. Add `Artifact` when
using `--format artifact`. Showing the conclusion as a local page runs the
local-page `open` command (its path is in that skill): allow it too, or it
prompts once at the end.

## Gotchas

- Token totals are approximate: `subagent_tokens` include cached context
  (≈23k fixed per spawn), and your own usage cannot be read (`/usage` is
  user-only), so it is estimated as +15% (`--overhead`). Calibrate it.
- A resumed agent's notification reports **cumulative** usage. Always record
  resumed completions with `cumulative --since <since_epoch>`, or the budget
  double-counts (or, across invocations, records 0).
- **Forbidden pattern**: 「使用量を記録するため、完了通知を待ちます」 ("I will
  wait for the completion notification to record usage"), then ending the
  turn.
  - A live run stalled this way three times, once each after a role, the
    synthesizer, and the writer.
  - The "Agent … finished" notification arrives after the hand-back and does
    not start a new turn, so nothing wakes you and the run stops until a
    human types something.
  - An exact usage figure is never worth stopping for: record `estimated`,
    continue, and reconcile at the next step.
- A round in flight is never interrupted. The time and token reserve in
  `check` (one more round plus finalization) is what keeps the limits.
- The budget stops new rounds, not finalization: a round that crosses the
  budget is finished, and finalization may push usage further past it.
- `status: halted` cannot be written when the process is killed; halt is
  detected from `rounds.tsv` instead.
- Agent `tools:` lists take tool names only. Path limits — the reviewer writes
  only `review.md`, the researcher's Bash is only `curl` into
  `materials/papers/` — are enforced by prompt, not by tool scope.
- `refine-probe` declares an empty tool list (`tools: []`), which the docs say
  launches with no tools. If a Claude Code version refuses it ("would be
  spawned with zero tools"), that is a probe-definition problem, not a model
  failure: rerun the probes as `general-purpose` with T13 and note it.
- `SendMessage` unavailable or the agent gone: use T3's fresh-spawn fallback
  and warn.
- Never edit the project's `.gitignore`. Whether `refine-loops/` is committed
  is the user's call; the skill only writes `materials/papers/.gitignore`.
- Unavailable papers never pause the session: claims stay "abstract only" and
  the request list is shown at a checkpoint or in the final report.
