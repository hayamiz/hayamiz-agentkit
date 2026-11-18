---
title: Add a multi-round, multi-agent idea-refinement skill (refine-loop)
type: feature
priority: medium
status: resolved
created: 2026-11-18
updated: 2026-11-18
---

## Description

Add a plugin skill that runs an iterative **refinement session** on a
user-given topic — brainstorming, organizing a research concept, planning an
experiment, designing software, and similar "sharpen this idea" work. The
session repeats **rounds** until a user-specified hard limit is reached:
a number of rounds, a wall-clock deadline, or a token budget. In each round
several subagents with distinct roles work the topic, a synthesizer writes the
round's conclusion, and (by default) a Fable subagent reviews that conclusion
from a big-picture view before it is finalized. The Fable review can be
skipped to save tokens.

The session produces two documents:

1. **Process log** — what happened in each round and why the conclusion moved.
2. **Conclusion document** — focused on the final result, **self-contained**:
   it must be understandable without the process log or any prior context.

The **conclusion document** defaults to **HTML**; the user can choose
Markdown or a Claude Code artifact instead. The **process log is always
Markdown**. It is an audit trail and is not meant to be read directly: when
the user wants to inspect it later, they ask Claude Code to expand it into a
readable form on demand (Implementation Notes, decision 4).

Motivation: a survey of 13 comparable tools (BMAD brainstorming / Party Mode,
superpowers brainstorming, mattpocock grilling, Karpathy llm-council, PAL MCP
consensus, Claude Code agent teams, council-of-high-intelligence,
adversarial-spec, design-council, agent-council, think-tank, ruflo hive-mind,
docflow) found **none that stops on a deadline or a token budget**, and few
that iterate with an explicit round-to-round delta. The literature (below)
also says multi-agent discussion is only worth its cost when conformity is
actively suppressed, so the round protocol is designed around that.

### Settled decisions (planning conversation, 2026-11-18)

- **Architecture: the main session is the facilitator**, driving subagents
  through the `Agent` tool and exchanging all content through files.
  Rejected: the `Workflow` tool (no user input mid-run, needs explicit
  opt-in — keep as a possible future unattended mode) and agent teams
  (experimental, not resumable, no `-p`).
- **Fresh role subagents every round**: they are not continued via
  `SendMessage` *across* rounds. Within a round, continuation is used — see
  Implementation Notes, decisions 2–3. The state files are the source of
  truth. Reasons: cost stays roughly linear in
  rounds, less anchoring / degeneration-of-thought, and resume works from
  files alone. Each role gets an excerpt of its own previous position so it
  stays consistent.
- **Between rounds: autonomous by default.** `--checkpoint` pauses after each
  round so the user can steer (continue / redirect / add a constraint / stop).
- **Models:**
  - role agents default to `sonnet`, and **at least one role runs on `opus`**
    (default: the critic). This applies in every mode; the user can reassign
    roles in the plan card;
  - synthesizer: `opus`;
  - big-picture reviewer: `fable`, skippable with `--no-fable` / `--economy`;
  - self-containedness reader and on-demand researcher: `sonnet`;
  - if a model alias fails (e.g. Bedrock `model_not_found`), fall back
    (`fable` → `opus`; others → the inherited main-session model) and record
    a warning (fail-warn, never fail-stop).
- **On detected convergence:** run **one stress-test round** (assumption
  reversal + pre-mortem). If that still produces no material change, stop
  early and record the reason. Never spend the remaining budget repeating the
  same discussion.
- **The conclusion document's format is asked up front** (in the plan card,
  see below), so an autonomous run never blocks at the end. The artifact option is offered
  **only when the Artifact tool is available**. That requires a claude.ai
  login on the Anthropic API — it is unavailable on Bedrock, Vertex, and
  Foundry.
- **This ticket is the spec of record** for the skill.

### Naming (settled)

Plugin **`refine`**, skill **`refine-loop`** (`/refine-loop`, fully
qualified `refine:refine-loop`), session output under **`refine-loops/`**.
This matches the `ticket` / `commit` pattern (plugin name + `<plugin>-`
prefixed skill) and leaves room for later sibling skills without renames.
Rejected alternatives:

- plugin = skill `refine-loop` (the `gardener` pattern);
- `refine-rounds`, which avoids any association with the built-in `/loop`;
- `refinery`, judged too opaque.

### Session flow

```
/refine-loop "<topic or brief file>" --rounds 4 --until 18:00 --budget 1.5M
 ├─ Model preflight (background, in parallel with intake): one tiny probe
 │  per distinct model the plan needs (sonnet / opus / fable) → fallbacks
 │  decided before round 1 (decision 9)
 ├─ R0 intake: goal, success criteria, constraints, materials → brief.md
 ├─ Plan card: roles, per-role models (with preflight results / fallbacks),
 │             estimated tokens/time, conclusion format
 │             → user answers go / swap / drop
 ├─ Round k
 │   1. Agenda (main): pick 2–3 questions from the open-question frontier
 │      and the previous review's suggestions, including at least one
 │      relevant-but-novel question (moderator duty, decision 1); spawn the
 │      researcher first if a frontier item is marked needs-research
 │   2. Independent generation: 3–4 roles in parallel, blind to each other
 │   3. Anonymized cross-critique: the step-2 role agents are resumed in
 │      parallel (SendMessage), ≤300 words each; changing a stance requires
 │      citing new evidence or a counterexample (skipped in --economy)
 │   4. Synthesis (synthesizer agent): draft conclusion + state-file update
 │   5. Big-picture review (fable): drift from the brief, premature
 │      convergence, missing perspectives, framing problems; suggests the
 │      next agenda (skipped with --no-fable / --economy)
 │   6. Finalize: the synthesizer is resumed with the review and revises
 │      (each point adopted / declined with reason); the main session
 │      appends to the log and checks limits and convergence
 ├─ The last round is always a "converge + pre-mortem" round, chosen by
 │  back-calculating from the remaining rounds / time / budget
 └─ Finalize: close the process log (stop reason, totals) → a fresh agent
    writes the conclusion doc → a fresh reader agent checks it is
    self-contained → fix pass
```

Round character changes over the session: round 1 diverges (reframe the
problem + generate options), middle rounds deepen and critique, and the final
round converges.

### Anti-conformity rules (baked into every prompt)

- The first pass of each round is written without seeing other roles' output.
- Critique is anonymized and shown in shuffled order; reasons are written
  before judgments.
- Roles hold their position by default. Changing stance requires naming the
  new evidence, and stance changes are logged.
- Integrity clause: even an assigned advocate must say an idea is bad if it is.
- The critic must attach a concrete alternative, not just objections.
- The synthesizer must not average opinions. It picks **one** recommendation
  and records the alternatives together with why they lost.
- Minority positions are preserved through to the conclusion document.
- Removing an idea from the ledger requires a quoted reason.
- Unanimity in an early round triggers an assumption-reversal prompt.
- The Fable review is **advice that reshapes the next agenda**, not a verdict.
  The reviewer is also told not to rubber-stamp.

### Roles and presets

Roles are generated for the topic and differentiated by **viewpoint,
evaluation criteria, and prohibitions** — not by job titles or celebrity
personas. Keep 3–4 roles. The critic is a fixed slot in every preset (and
is the default `opus` seat). The Socratic questioner/moderator function is
**not** a role agent — the facilitator performs it in the agenda step (see
Implementation Notes, decision 1).

| Preset | Example roles | Conclusion-doc appendix |
|---|---|---|
| brainstorm | divergent generator, cross-domain analogist, feasibility, critic | option portfolio + evaluation axes |
| research | terminology/definitions, prior-work mapper, methodologist, critic (reviewer #2) | concept map + glossary |
| experiment | hypothesis, statistics/confounders, resources/feasibility, critic (falsification/pre-mortem) | hypothesis / controls / metrics / falsification table |
| design | architect, user/requirements, ops/security, critic (YAGNI/simplicity) | ADR-style decision record |

### Stopping and budget

- **Hard limits:** `--rounds N`, `--for 45m` / `--until HH:MM`, `--budget <tokens>`.
  - At least one limit is required; if none is given, default to 3 rounds.
    A safety cap of 10 rounds always applies, even when only a time or
    token limit is given.
  - Before each round, estimate that round's tokens and duration from the
    previous rounds' measurements; round 1 uses a preset estimate.
  - Reserve roughly one round's worth for finalization. If the next round
    would not fit, make it the final converge round, or go straight to
    finalization.
- **Token accounting:** sum `subagent_tokens` from each subagent's
  task-notification `<usage>` block, plus an estimated overhead for the main
  session (start at +15% and calibrate). The main session cannot read its
  own usage — `/usage` is user-only.
- **Deadline:** check `date` between rounds; a round in flight is not
  interrupted, so keep a time reserve as well.
- **Soft signals** (any of these triggers the stress-test-then-stop rule):
  - the frontier is empty or contains only user decisions;
  - the synthesizer rates the conclusion delta as "none";
  - the round added zero new unique ideas to the ledger (decision 8.7).
- **State is written after every round.** An interrupted session is left as
  `status: halted` and continues with `--resume <dir>`. `--resume` also lets
  the user add rounds after reading the conclusion.

### State files and outputs

Session directory (in the current working directory):
`refine-loops/<YYYY-MM-DD>-<slug>/`

- `brief.md` — goal, success criteria, constraints, materials, and the term
  glossary (brief-language term ↔ English working term, decision 7).
  Re-injected into every prompt to prevent drift.
- `materials/` — `research-rNN.md` notes, and `papers/` (PDFs, `index.md`,
  `requests.md`, `.gitignore`) — decisions 5–6.
- `state.md` — current conclusion, the open-question frontier, the
  deduplicated idea ledger (with lineage and rejection reasons), minority
  positions, and recurring critiques. Recurring critiques are re-injected
  into all roles, as in co-scientist's meta-review.
- `session.json` — config, model fallbacks, stop reason, and status
  (`running` / `halted` / `done`). Written by the facilitator.
- `usage.tsv` — one row per subagent call (round, phase, agent,
  `subagent_tokens`, `duration_ms`). Summed by `session-state.sh`.
- `rounds/rNN/` — `agenda.md`, `role-*.md`, `critique-*.md`, `synthesis.md`,
  `review.md`.
- `process-log.md` (Markdown only), appended after every round:
  - a timeline at the top;
  - per round: agenda, each role's points (summary, linking to the full
    `rounds/rNN/` files), the critique, stance changes with their evidence,
    the synthesis, the Fable review dispositions, the delta from the previous
    round, and tokens and time;
  - the stop reason and totals at the end.
  - It uses a fixed, consistent heading and field structure so Claude Code
    can expand it on demand; it is not formatted for direct human reading.
- `conclusion.{html,md}`:
  - sections: TL;DR / problem and background / conclusion / rationale /
    alternatives considered and why they were rejected / risks, pre-mortem
    and kill criteria / open questions and minority positions / next
    actions / glossary, plus the preset appendix;
  - every claim is labelled FACT, INFERENCE, or ASSUMPTION;
  - it cites the supporting rounds by ID (e.g. "R3", with a relative path
    to `rounds/r03/synthesis.md`), but must read fine without them;
  - it is written by a fresh agent from `brief.md` + `state.md` + the round
    syntheses + `materials/` (for citations), not the raw transcripts. It is
    written in the brief's language. It is then checked by a fresh reader agent
    that sees only the document and lists anything it cannot understand;
    the writer fixes those items.
- The conclusion HTML is **written directly by the LLM writer**, starting
  from a bundled skeleton (`assets/conclusion-template.html`, inline CSS)
  so the look is consistent. It is a single self-contained file: no external
  requests, print-friendly. An artifact is the same HTML published through
  the Artifact tool.

Subagents write their output to these files and return only a short summary,
which keeps the facilitator's context small across many rounds.

### Plugin layout

```
plugins/refine/
├── .claude-plugin/plugin.json
├── skills/refine-loop/
│   ├── SKILL.md            facilitator procedure + stop rules
│   │                       (disable-model-invocation: true — costly, explicit only)
│   ├── round-protocol.md   per-phase prompt templates + anti-conformity rules
│   ├── roles.md            presets + role-design guidance
│   ├── outputs.md          structure of both documents, appendices, format notes
│   └── assets/conclusion-template.html   HTML skeleton + inline CSS for the conclusion doc
├── agents/
│   ├── refine-synthesizer.md   Read/Write, model: opus
│   ├── refine-reviewer.md      read-only, model: fable
│   ├── refine-researcher.md    on-demand web/literature research; fetches full-text PDFs
│   ├── refine-reader.md        read-only, model: sonnet
│   └── refine-probe.md         no tools; model set per call; preflight probe
└── scripts/session-state.sh    record usage / check limits; bash + awk only (no jq)
```

Role agents are generated per topic, so they run as `general-purpose` with
prompts built from `round-protocol.md`, not as fixed agent files. Also add a
`plugins/refine` entry to `.claude-plugin/marketplace.json`, and mention the
plugin in the root `CLAUDE.md` (layout + commands).

**Gotcha:** do **not** add the plugin to `apm.yml`. Step 3 of
`plugins/CLAUDE.md` ("Adding a New Plugin") says to, but that contradicts the
root `CLAUDE.md` rule that plugins ship only through `marketplace.json`.
Follow the root rule. The stale step in `plugins/CLAUDE.md` is a separate
cleanup.

### Invocation

```
/refine-loop <topic | path to brief> [--preset brainstorm|research|experiment|design]
             [--rounds N] [--for 45m | --until HH:MM] [--budget 1.5M]
             [--economy | --no-fable] [--format html|md|artifact]
             [--checkpoint] [--resume <dir>] [--work-lang <lang>]
```

Natural-language arguments are also accepted. Anything missing is asked at
intake or in the plan card.

### Cost reference (calibrate during implementation)

- Measured: spawning any subagent costs about **23k tokens of fixed
  overhead**, even for a one-word reply (sonnet and fable probes,
  2026-11-18). Web-researching subagents used 85k–157k each.
- Estimates: standard mode ≈ 150k–250k tokens per round; `--economy` (3 roles,
  no critique pass, no Fable) ≈ 60k–100k per round; finalization ≈ 100k.

### Research basis

- Independent proposals carry most of the gain; debate alone can drift
  through conformity and sycophancy:
  - Debate or Vote (NeurIPS 2025): https://arxiv.org/abs/2508.17536
  - Peacemaker or Troublemaker: https://arxiv.org/abs/2509.23055
  - BenchForm: https://arxiv.org/abs/2501.13381
- 3–4 roles is the sweet spot, and more turns do not help:
  - ChatEval: https://arxiv.org/abs/2308.07201
  - Du et al. 2023: https://arxiv.org/abs/2305.14325
- A moderator that injects novel questions matters more than extra experts:
  - Co-STORM: https://arxiv.org/abs/2408.15232
- The round-synthesis template (agenda recap, per-member input, one
  recommendation, next steps):
  - Virtual Lab (Nature 2025): https://www.nature.com/articles/s41586-025-09442-9
- Meta-review re-injection, and deriving new ideas instead of overwriting:
  - AI co-scientist: https://arxiv.org/abs/2502.18864
- Idea diversity collapses (≈5% unique after dedup), and LLM judges agree
  with humans only ~53% of the time:
  - Si et al.: https://arxiv.org/abs/2409.04109
- Token volume explains ~80% of performance variance, so pass work through
  files:
  - Anthropic, "How we built our multi-agent research system":
    https://www.anthropic.com/engineering/multi-agent-research-system
- Patterns borrowed from existing tools:
  - append-only log as source of truth; a fresh agent writes the final doc
    (BMAD, https://github.com/bmad-code-org/BMAD-METHOD);
  - a fresh reader checks the doc (superpowers brainstorming);
  - anti-conformity gates and FACT/ASSUMPTION labels
    (https://github.com/0xNyk/council-of-high-intelligence);
  - suspicion of early agreement, and quoted reasons for deletions
    (https://github.com/zscole/adversarial-spec);
  - a pre-run plan card and halted partial logs
    (https://github.com/sjsyrek/design-council);
  - anonymized peer review (https://github.com/karpathy/llm-council);
  - the open-question frontier (mattpocock grilling).

### Environment notes

- On this repo's Bedrock environment, the `sonnet` / `fable` aliases first
  failed with `model_not_found`. Claude Code rewrote mixed `jp` / `global`
  inference-profile ARNs to `jp`. The fix was to align the ARN regions in
  the env settings; after a restart both aliases work (verified 2026-11-18).
  The fail-warn fallback above covers environments that are not fixed.
- The artifact output cannot be exercised on Bedrock. Verify it in a session
  that is signed in to claude.ai.

### Verification

Run the repo's standard checks (`doc/tickets/CLAUDE.md` § Verification), then
these behavior checks:

1. An end-to-end run on a small topic with `--economy --rounds 2` produces
   both documents.
2. A tiny `--budget` and a near `--until` correctly switch to a final
   converge round and then to finalization, with the reserve respected.
3. Interrupting mid-session, then running `--resume <dir>`, continues from the
   saved state. `--resume` on a finished session adds rounds.
4. Model preflight:
   - with a deliberately broken alias mapping (e.g. an invalid
     `ANTHROPIC_DEFAULT_FABLE_MODEL`), the preflight catches the failure
     before round 1;
   - the plan card shows the fallback (`fable` → `opus`, others → the
     inherited model) and the fix hint;
   - the warning is recorded in `session.json` and the log;
   - preflight reruns on `--resume`.
5. The reader agent's questions about `conclusion.html` are empty or
   user-decision-only, and the HTML opens with no external requests.
6. `--checkpoint` pauses after each round. The default run does not pause.
7. Artifact publishing: checked separately in a claude.ai-signed-in session.
8. Researcher:
   - an open-access paper ends up as a PDF in `materials/papers/`, with an
     `index.md` row;
   - a paywalled one is recorded as `needs-user` with access URLs in
     `requests.md` and surfaced at the end (or at a checkpoint);
   - after the PDF is dropped in, `--resume` re-checks the claims that
     depend on it.
9. Language: a Japanese brief yields English internal files and a Japanese
   conclusion doc; `--work-lang ja` makes the internal files Japanese.

Follow the superpowers `writing-skills` approach: pressure-test the skill
with subagents.

### Out of scope (possible follow-ups)

- A Codex CLI participant as a cross-model critic (fail-warn). Reported to be
  high-value, but a separate dependency.
- Tuning the soft-convergence thresholds after real use.
- An unattended mode built on the `Workflow` tool.
- Virtual-Lab-style parallel meetings merged into one (high cost).

## Triage

- Complexity: high
- Mechanical fix: yes (re-triaged 2026-11-18 after the user accepted all 13
  plan defaults below; first pass was `no`)
- Requires user decision: no
- Affected files: ~16
  - 13 new under `plugins/refine/`: plugin.json, SKILL.md, round-protocol.md,
    roles.md, outputs.md, conclusion-template.html, 6 agents including the
    proposed `refine-role`, session-state.sh;
  - edits to `.claude-plugin/marketplace.json`, root `CLAUDE.md`, and
    `README.md`;
  - not `apm.yml`.
- Fix strategy: worktree
- Notes:
  - The behaviour is settled by the grill (decisions 1–9).
  - Not mechanical yet: the file schemas, the `session-state.sh` CLI, the
    anonymisation mechanism, and the phase prompt templates were unspecified.
    Several reasonable variants exist, and the triage found 19
    contradictions or gaps.
  - The plan below proposes a default for each gap. Once those defaults are
    accepted, the static build is mechanical.
  - Behaviour checks 1–9 need an interactive main session with the plugin
    loaded. A worktree subagent cannot spawn subagents, and intake and the
    plan card are interactive.

## Implementation Notes

### Decisions (grill, 2026-11-18)

1. **Questioner / moderator → the facilitator's agenda step, not a role
   agent.**
   - Every round's agenda (step 1) must include at least one question that
     is relevant but unlike anything already asked (the Co-STORM moderator
     behaviour).
   - It is drawn from the open-question frontier, the Fable review's
     missing-perspective notes, and unused material in `brief.md`.
   - This keeps role agents at 3–4, with the critic as the only fixed slot,
     and saves one spawn (≥23k tokens) per round.
   - Accepted risk: the facilitator's questions are biased by its own
     overview. The Fable reviewer's missing-perspectives check is the
     counterweight.
   - Rejected: a dedicated questioner role in every preset (uses a role slot
     and adds cost); a per-preset choice (adds complexity).

2. **Cross-critique (round step 3) resumes the same role agents within the
   round via `SendMessage`.**
   - Each role agent from step 2 is resumed and handed the other roles'
     proposals, anonymized ("Proposal A/B/C") and shuffled.
   - It answers in ≤300 words: its strongest objection, what it would adopt,
     and whether it keeps or changes its stance (a change must cite new
     evidence).
   - Because the agent still holds its own proposal, keeping or defending a
     stance is natural.
   - Across rounds, roles are still spawned fresh (Description, "Settled
     decisions"): continuation is **within a round only**. `--economy` skips
     this step.
   - Token savings from resuming are unmeasured — a resumed agent re-sends
     its context — so measure during implementation. The main benefit is
     stance continuity, not cost.
   - Rejected: a fresh spawn per critique (no memory of its own proposal,
     with the same ~23k fixed cost); critic-only cross-examination (cheapest,
     but loses the "discuss, then synthesize" character the user asked for).

3. **The Fable review is applied by resuming the synthesizer via
   `SendMessage`** (round step 6).
   - The synthesizer receives `review.md` and revises its conclusion and the
     `state.md` update, marking each review point **adopted** or
     **declined, with a reason**. The review is advice, so declining is
     allowed.
   - The disposition list goes into `synthesis.md` and the process log.
   - The facilitator receives only the revised short summary plus the
     suggested next agenda, so its context stays small however many rounds
     run.
   - Rejected: the facilitator applying the edits itself (grows the main
     context by several thousand tokens per round, and blurs the
     facilitator / synthesizer separation); review-only-feeds-next-agenda
     (cheapest, but contradicts "Fable reviews when the round conclusion is
     made").

4. **Output rendering: the conclusion HTML is LLM-written; the process log
   is Markdown only.**
   - The conclusion writer emits the HTML directly from
     `assets/conclusion-template.html` (inline CSS, no external requests).
     It is a one-time cost of roughly 10–15k output tokens, in exchange for
     the best presentation.
   - The process log (`process-log.md` + `rounds/`) is never rendered to
     HTML by the skill. It is an audit trail; when the user wants to read it,
     they ask Claude Code to expand it on demand. It therefore keeps a fixed,
     machine-friendly heading and field structure rather than reader-friendly
     prose.
   - The `--format html|md|artifact` choice and the plan-card question apply
     to the conclusion document only.
   - No Markdown renderer is bundled, and there is no HTML-assembly script.
   - Rejected: canonical Markdown plus a vendored client-side renderer
     (marked.js) for both documents (adds a vendored dependency, and an
     unverified JS-in-artifact risk); LLM-written HTML for the process log
     too (output cost grows with the log and risks dropping content).

5. **Research access: roles read local material only; web research goes to
   an on-demand researcher agent.**
   - Role agents may read the materials named in `brief.md` and the working
     repository (Read / Grep / Glob). They have **no web access**, which
     keeps round cost predictable.
   - When a round marks a frontier item as `needs-research`, the facilitator
     spawns `refine-researcher` (budget-gated, like any other spawn).
     Findings go to `materials/research-rNN.md` with source URLs and feed the
     next round. A conclusion-doc claim labelled FACT must cite such a
     source or a user-supplied material.
   - **Papers: fetch and keep the full text.** When the researcher relies on
     a paper, it tries to download the full-text PDF and store it under
     `materials/papers/`:
     - try arXiv / open-access copies first (e.g. `arxiv.org/pdf/<id>`, the
       OpenAlex `open_access.oa_url`);
     - download with `curl`. The file is untrusted data — it is never
       executed;
     - read it with the built-in Read tool, which reads PDFs directly, so
       there is no hard dependency on `pdftotext`.
   - `materials/papers/index.md` tracks each paper: citation, DOI, URL,
     status (`stored` / `needs-user` / `user-supplied`), local filename.
   - **No access** (paywall, login, captcha): the paper is recorded as
     `needs-user` with every access URL found (DOI resolver, publisher page,
     any alternative copies) and added to a request list asking the user to
     obtain it (timing: decision 6). Until then, claims from it are based on
     the abstract only and labelled as such.
   - `materials/papers/` gets its own `.gitignore` (`*.pdf`), so copyrighted
     full texts are not committed by accident if the session directory sits
     inside a git repo.
   - The skill's docs list the permission allowlist an autonomous run needs
     (`curl` into the session dir, WebFetch), so permission prompts do not
     stall it.
   - Rejected: web access for every role (research-style agents cost
     85k–157k tokens each, which makes rounds unpredictable); per-preset
     access rules (more complexity for little gain once an on-demand
     researcher exists).

6. **Unavailable PDFs never pause the session; requests are batched.**
   - A paper whose full text cannot be fetched is used at abstract level.
     Every claim resting on it is labelled "abstract only", and the session
     continues.
   - The request list (`materials/papers/requests.md`: citation + all access
     URLs) is presented to the user at the round boundary when
     `--checkpoint` is on; otherwise it is presented in the end-of-session
     report.
   - The conclusion doc's references mark such papers "full text not
     verified".
   - When the user drops the PDFs into `materials/papers/` and runs
     `--resume <dir>`, the researcher re-checks the affected claims against
     the full text before new rounds start, and updates the index status to
     `user-supplied`.
   - Rejected: pausing on every miss (incompatible with autonomous and
     deadline-bound runs); pausing only for papers judged critical (adds a
     judgment step whose errors either stall the run or hide important
     gaps).

7. **Working language: English internally by default; the conclusion doc in
   the brief's language.**
   - Role outputs, critiques, syntheses, reviews, research notes, and
     `process-log.md` are written in English. This is expected to save
     roughly 20–40% of tokens on Japanese topics.
   - `conclusion.*` is written in the language of the brief (e.g. Japanese).
   - `--work-lang <lang>` (e.g. `--work-lang ja`) forces the internal
     language, for topics whose nuance does not survive translation.
   - Drift guard:
     - `brief.md` keeps a **term glossary** mapping each key term in the
       brief's language to its fixed English working term;
     - every prompt uses the glossary terms, and the conclusion writer maps
       them back through the glossary;
     - user quotes and source-material excerpts stay verbatim in their
       original language.
   - Rejected: everything in the brief's language as the default (higher
     cost — kept available via `--work-lang`).

8. **Defaults (confirmed as a batch).**
   1. Token budget unit: the sum of `subagent_tokens`, plus a +15% estimate
      for the main session (calibrate). Cached context is included, so the
      numbers run large (~23k per spawn minimum).
   2. Rounds: 3 when no limit is given. A safety cap of 10 rounds always
      applies.
   3. R0 intake: at most 5 questions, asked one at a time, covering only
      what the brief does not already state; the plan card then gives the
      final go. Intake is interactive even for autonomous runs, because it
      happens before the run.
   4. Preset: inferred from the topic when `--preset` is omitted; shown and
      changeable in the plan card.
   5. Models:
      - researcher and reader run on `sonnet` (`haiku` is not yet verified
        on this Bedrock setup);
      - an unavailable `fable` falls back to `opus`, with a warning.
   6. Helper script: bash + awk only, no `jq`.
      - `usage.tsv` is the usage ledger;
      - `session-state.sh` does the deterministic sums and limit checks;
      - the facilitator writes `session.json`.
   7. Convergence signal: the synthesizer reports the conclusion delta as
      `none` / `minor` / `major`. A delta of `none`, or zero new unique
      ideas in the round, counts as a convergence signal (which triggers the
      stress-test-then-stop rule).
   8. `--economy`: 3 roles, no cross-critique, no Fable — the
      at-least-one-`opus` rule still applies.
   9. A round interrupted mid-way is marked incomplete; `--resume` redoes
      that round.
   10. The skill never edits the project's `.gitignore`. Whether
       `refine-loops/` is committed is the user's call; the only exception
       is the `materials/papers/.gitignore` from decision 5.
   11. Release: plugin `version` starts at 0.1.0. Add the
       `.claude-plugin/marketplace.json` entry, and update the root
       `CLAUDE.md` layout and commands sections.

9. **Model preflight before round 1** (added at the user's request).
   - At skill start, spawn one minimal probe per **distinct** model the plan
     will use (`sonnet`, `opus`, `fable`; skip `fable` under `--no-fable` /
     `--economy`).
   - The probes run in the background **in parallel with the R0 intake**,
     so they add no wall-clock time.
   - The probe is the bundled `refine-probe` agent:
     - it has no tools, which keeps its system prompt (and so its fixed
       token cost) minimal — measure it against the ~23k of a
       `general-purpose` spawn;
     - the model is set per call;
     - it must reply with a fixed token.
   - Outcomes:
     - **All pass:** the plan card shows the models as planned.
     - **Some fail:** apply the fallback (`fable` → `opus`; `sonnet` /
       `opus` → the inherited main-session model) and show it in the plan
       card with the error text and a fix hint (alias env vars
       `ANTHROPIC_DEFAULT_{SONNET,OPUS,FABLE}_MODEL`, consistent Bedrock
       inference-profile regions, restart Claude Code). The user can accept
       the fallback, or stop, fix the environment, and restart.
     - **The fallback target itself fails:** stop before round 1. Every
       round would fail, so do not burn the budget.
   - Results (model → ok / fallback / error) go to `session.json`, and the
     probe tokens are recorded in `usage.tsv`, so they count against the
     budget.
   - Preflight reruns on `--resume`, because the environment may have
     changed since the session was halted.
   - The runtime fail-warn fallback (Description, "Models") stays as a
     safety net for failures that happen mid-session.

### Implementation plan (triage, 2026-11-18)

**Files** (all new unless marked *edit*):

- `plugins/refine/.claude-plugin/plugin.json`: `name: refine`,
  `version: 0.1.0`, description, and author, matching `plugins/commit`.
- `plugins/refine/skills/refine-loop/SKILL.md`:
  - Frontmatter: `name`, a trigger-style `description`, `argument-hint` (the
    Invocation line), `disable-model-invocation: true`, and
    `allowed-tools: Bash(*) Read Write Edit Glob Grep Agent SendMessage Artifact`
    (the `/ticket-review` `Artifact` precedent).
  - Body: the facilitator procedure only, with no prompt text inline, about
    250 lines:
    - argument parsing;
    - creating the session dir (on a same-day slug collision, add `-2`,
      `-3` suffixes);
    - background preflight, then intake, then the plan card;
    - the round loop (phases 1–6, each pointing into `round-protocol.md`);
    - limit and convergence checks through the script;
    - finalization, `--resume`, and `--checkpoint`;
    - the permission allowlist, and a Gotchas section.
- `round-protocol.md`: one template per phase:
  - agenda (the facilitator's duty, including the novel question);
  - generation, cross-critique, synthesis, Fable review, review disposition;
  - the stress-test round and the final converge round;
  - the conclusion writer, the reader, and the fix pass;
  - the researcher, and the re-check on resume.

  Each template states its input paths, its output file, and a fixed return
  contract (short fields such as `delta:`, `new_unique_ideas:`,
  `needs_research:`), and carries the anti-conformity clauses that apply to
  it.
- `roles.md`:
  - the four presets;
  - the role-card schema (viewpoint / evaluation criteria / prohibitions /
    model), with the critic slot fixed and on `opus`;
  - the preset-inference rules;
  - round-1 token and time estimates per preset × mode.
- `outputs.md`: schemas for:
  - `brief.md`, including the glossary;
  - `state.md`:
    - frontier items with `needs-research` / `user-decision` tags;
    - ledger rows: ID, lineage, status, a quoted rejection reason, and
      source keys;
    - minority positions and recurring critiques;
  - the `session.json` keys, and the columns of `usage.tsv` and
    `rounds.tsv`;
  - the fixed headings and fields of `process-log.md`;
  - `synthesis.md` fields: `delta: none|minor|major`, `new_unique_ideas: N`,
    and the disposition list;
  - the conclusion sections and preset appendices;
  - the FACT/INFERENCE/ASSUMPTION rules;
  - the citation format: `R3` → `rounds/r03/synthesis.md`, `P2` → a row in
    `materials/papers/index.md`;
  - the formats of `papers/index.md` and `requests.md`.
- `assets/conclusion-template.html`:
  - one file, laid out in conclusion-section order;
  - inline CSS plus `@media print`;
  - no `<script>`, and no external `src=` / `<link>` / `@import` / `url(`;
  - label badges; the writer sets `<html lang>`.
- `agents/` (least-privilege tool scopes):
  - `refine-role`: Read, Glob, Grep, Write; model set per call. It is
    generic: the role content is still built per topic from
    `round-protocol.md`.
  - `refine-synthesizer`: `model: opus`; Read, Write, Edit, Glob, Grep. Also
    used as the conclusion writer.
  - `refine-reviewer`: `model: fable`; Read, Glob, Grep, Write. The prompt
    restricts writing to `rounds/rNN/review.md`.
  - `refine-researcher`: `model: sonnet`; Read, Write, Glob, Grep, WebSearch,
    WebFetch, Bash. The prompt restricts Bash to `curl` into
    `materials/papers/`, and the PDFs are untrusted data.
  - `refine-reader`: `model: sonnet`; Read only.
  - `refine-probe`: no tools. Omitting `tools:` inherits **all** tools, so
    verify how to declare an empty tool set, and measure the probe's fixed
    cost.
- `scripts/session-state.sh` (bash + awk):
  - The facilitator passes the limits as flags, taken from the
    `session.json` it wrote, so the script never parses JSON.
  - `record <dir> <round> <phase> <agent> <tokens> <duration_ms> [estimated]`:
    appends to `usage.tsv`.
  - `round <dir> <NN> start|end`: stamps wall-clock times in `rounds.tsv`.
  - `totals <dir> [--overhead 0.15]`.
  - `check <dir> --round-cap 10 --rounds N --budget T --deadline EPOCH --r1-tokens X --r1-secs Y`:
    prints `next=normal|final|finalize` with the estimates and the remaining
    tokens and seconds. The reserve is about one round plus finalization.
  - `anon <dir> <NN>`: writes shuffled `rounds/rNN/anon/proposal-X.md` copies
    plus a mapping file that the roles never see.
- *edit* `.claude-plugin/marketplace.json` (add the `refine` entry), the root
  `CLAUDE.md` (layout and commands), and `README.md` (layout, install line,
  command list — all three list every plugin today).

**Order:**

1. Write the schemas in `outputs.md`.
2. Write the script against them: `bash -n`, then a dry run on a synthetic
   `usage.tsv`.
3. Write the phase templates.
4. Write `SKILL.md`, the agents, and the HTML template.
5. Edit the manifests and docs.

**Defaults for the gaps triage found** (adopted unless the user objects):

1. **The reviewer has Write**, so `review.md` is written by the reviewer and
   never passes through the facilitator's context. This removes the
   "read-only" contradiction.
2. **Role agents run as the generic `refine-role` agent, not
   `general-purpose`.** Decision 5's "no web access" is then enforced by tool
   scope rather than by prompt, and the per-spawn fixed cost is likely lower.
   Fallback: `general-purpose` with a prompt-only web ban.
3. **Conclusion writer:** a fresh `refine-synthesizer` spawn (opus) with the
   writer template. The post-reader fix pass resumes that writer via
   `SendMessage`.
4. **Anonymised critique** reads the `anon/` copies; role names are stripped
   from the proposal bodies.
5. **Time estimates** use round wall-clock from `rounds.tsv`, not the sum of
   `duration_ms`, which over-counts parallel agents.
6. **Usage of resumed turns:** a resumed agent's completion notification
   appears to report **cumulative** `subagent_tokens`. Observed once:
   84,592 → 105,477 for the same agent after a `SendMessage`. Record the
   per-agent delta, and verify this. When no usage is reported, record an
   estimate flagged `estimated`.
7. **If `SendMessage` is unavailable** (fail-warn): spawn fresh, inject the
   role's own proposal, and log a warning.
8. **Halt detection:** a session not marked `done`, or a round with a `start`
   and no `end` in `rounds.tsv`, counts as halted. That round is redone
   (decision 8.9). `status: halted` cannot be written when the process is
   killed.
9. **`--resume` on a `done` session:**
   - skip intake; rerun preflight; show the plan card again;
   - limits given on resume are *additional* (`--rounds 2` means two more);
     with none given, ask in the plan card;
   - the 10-round cap applies per invocation;
   - the conclusion is rewritten, and the previous one is kept as
     `conclusion.prev.<ext>`.
10. **Round character:**
    - `--rounds 1` gives one combined diverge + converge + pre-mortem round;
    - after an early stop, the stress-test round counts as the final
      converge round;
    - "go straight to finalization" happens only when no round fits, and the
      stop reason is recorded.
11. **Models newly introduced by plan-card swaps** are probed before round 1.
12. **Papers are cited by `P<n>` keys** from `index.md` in research notes and
    ledger rows, so the re-check on resume (decision 6) can find the claims
    that depend on a paper.
13. **The documented permission allowlist** also covers:
    - Write/Edit under `refine-loops/**`;
    - `Bash(${CLAUDE_PLUGIN_ROOT}/scripts/session-state.sh:*)`;
    - `Bash(date:*)`, `Bash(curl:*)`;
    - WebFetch, WebSearch.

**Verification split:**

- Static (inside `/ticket-fix`):
  - the repo checks in `doc/tickets/CLAUDE.md`;
  - `bash -n`, and a dry run of `session-state.sh` on synthetic data
    (`record` / `totals` / `check` under each limit type, and `anon`);
  - grep the template for `src=|<link|@import|url\(|<script`;
  - frontmatter sanity for the skill and the agents.
- Behaviour checks 1–9, plus one **standard-mode** check (1–2 rounds: the
  cross-critique, the Fable review, the dispositions):
  - they run in an interactive main session with the plugin loaded from the
    working copy (`claude --plugin-dir <path>/plugins/refine`), at review
    time;
  - check 4 needs a restart with a broken alias env var; check 7 needs a
    claude.ai login;
  - writing-skills pressure tests run against single phase templates — for
    example, a synthesizer that averages opinions, a reviewer that
    rubber-stamps, a critic with no alternative, a stance change without
    evidence.
- Re-calibrate "Cost reference" from these runs. Resumed agents re-send
  their context, so standard mode may be closer to 300k–450k tokens per round
  than the 150k–250k estimate.

## Resolution

Implemented the `refine` plugin (`/refine-loop`) on branch
`ticket/0010-multi-agent-refinement-loop` (worktree fix; the branch carries
source only). Commits:

- `52082af` feat(refine): add refine plugin with /refine-loop multi-round
  refinement skill
- `de823d1` docs: list the refine plugin and /refine-loop in CLAUDE.md and
  README
- `ce7c3f7` fix(refine): count preflight probe tokens against the invocation
  budget

Files (+2135 lines in total):

- `plugins/refine/.claude-plugin/plugin.json` — `refine`, 0.1.0.
- `plugins/refine/skills/refine-loop/`:
  - `SKILL.md` — the facilitator procedure;
  - `round-protocol.md` — templates T0–T13;
  - `roles.md`, `outputs.md`;
  - `assets/conclusion-template.html`.
- `plugins/refine/agents/` — `refine-role`, `refine-synthesizer`,
  `refine-reviewer`, `refine-researcher`, `refine-reader`, `refine-probe`.
- `plugins/refine/scripts/session-state.sh` — bash + awk. Subcommands:
  `record`, `round`, `totals`, `check`, `anon`, `log`.
- Edits: `.claude-plugin/marketplace.json`, `CLAUDE.md`, `README.md`.
- Untouched: `apm.yml`, `apm.lock.yaml`, `plugins/CLAUDE.md`.

Deviations from the plan, accepted at review:

- **A `log` subcommand + `rounds/rNN/log-entry.md`.** A process-log append
  without permission prompts during autonomous runs.
- **Extra script flags:**
  - `record … cumulative` stores a resumed agent's cumulative usage as a
    delta;
  - `--since` gives per-invocation limits;
  - `--fin-tokens` / `--fin-secs` / `--overhead` size the reserve;
  - `anon --seed` makes the shuffle reproducible.
- **Models:** `model: inherit` on `refine-role` / `refine-probe`. Pinned
  agents fall back to `general-purpose`, because a per-call `model` cannot be
  `inherit`.
- **`omitClaudeMd: true` on probe and reader.** Documented in sub-agents.md
  (requires Claude Code ≥ v2.1.271).
- **`refine-probe` declares `tools: []`.** errors.md: an empty list launches
  without tools; only unresolvable entries are refused.
- **The first turn copies the templates into the session dir.**
- **`SKILL.md` is 281 lines.** No inline prompt text.
- **The `roles.md` round-1 estimate is 300k tokens in standard mode** (400k
  for the research preset).

Verification (run by the generator, then by the evaluators):

- the repo checks in `doc/tickets/CLAUDE.md` (`bash -n`, JSON, lint — 0
  errors, 0 warnings);
- the template contains no external references or scripts;
- a `session-state.sh` dry run covering:
  - unit parsing (`30k`, `1.5M`, `38,000`) and error exits;
  - `cumulative` deltas;
  - `check` under rounds, round-cap, budget and deadline (normal → final →
    finalize), and with multiple limits at once;
  - `--since` scoping, `anon` masking, and `log`;
  - gawk and mawk.

Review:

- The Codex CLI was tried first and returned no usable result (`401
  Unauthorized` — not logged in), so the review fell back to the Sonnet
  evaluator.
- First evaluator: REJECT on one blocking defect. Preflight probe rows were
  excluded from the budget, because `since_epoch` was set at the plan-card
  go, after the probes.
- The fix (`ce7c3f7`) takes `since_epoch` at invocation start, before the
  probes, for a new session and for a resume of a done session.
- Re-review by a fresh Sonnet evaluator: PASS.

Evaluator: PASS — fresh Sonnet evaluator (Codex CLI unavailable: 401
unauthenticated). It verified that `git diff de823d1..HEAD` touches only
`SKILL.md` and `outputs.md`, re-ran the four declared verification commands,
and showed by experiment that probe rows recorded after `--since` are counted
(`used_tokens=13800` for 12000 probe tokens + 15%) and rows before it are not.
It traced the `since_epoch` lifecycle through SKILL.md §2/§5/§6/§7/§8 and
outputs.md, and found no contradiction.
human-review: recommended
Review-state: ready-to-apply

Deferred to human review — the interactive behaviour checks 1–9 plus one
standard-mode check:

- Run them in a main session with the plugin loaded from the worktree:
  `claude --plugin-dir <worktree>/plugins/refine`.
- Check 4 needs a restart with a broken alias env var. Check 7 (artifact)
  needs a claude.ai login.
- Then re-calibrate the "Cost reference" figures and the `roles.md`
  estimates from the measured runs.

Follow-ups (non-blocking findings):

- `--rounds 0` / `--budget 0` silently mean "no limit", and `--rounds 1.5`
  rounds to 2.
- A halted-session resume charges the rerun preflight probes to the same
  (original) budget. This is consistent with "original limits continue".
- A done-session resume relies on the facilitator writing the new
  `invocations` entry before preflight. No script enforces it.
- A cosmetic line wrap at SKILL.md:233–236.
- `/tmp/refine-eval-0010` and `/tmp/refine-reeval-0010` are evaluator scratch
  directories. Their removal was denied by permissions, so they are still
  there.

### Human-review behaviour checks (2026-11-18)

The checks were run in a separate interactive session, driven through Herdr,
with the plugin loaded via `--plugin-dir` from the worktree. One session
(`refine-loops/2026-11-18-kinoko-vs-takenoko-taste/`) covered all of them:

- **Run 1** (checks 1–2): `--economy --rounds 2`.
- **Done-session resume**: `--resume <dir> --rounds 1`, killed mid-r03 with
  two Ctrl-C.
- **Halted resume**: restarted with
  `ANTHROPIC_DEFAULT_SONNET_MODEL=invalid-model-for-check4`, then
  `--resume <dir>`.

Results:

1. **Check 1 — pass, with a stall.**
   - Both documents were produced: `conclusion.html` (`lang="ja"`, no
     external refs or scripts) and `process-log.md` with its fixed structure.
   - `session.json` reached `status: done`.
   - `usage.tsv` and `rounds.tsv` were written; the `cumulative` delta worked
     within invocation 1.
   - The anti-conformity behaviour worked: logged stance changes with
     evidence, and the synthesizer picked the better-evidenced side over a
     2–1 head count.
   - The reader raised 16 items: 13 fixed, 3 routed to user decisions.
2. **Check 2 — not exercised live** (the run had no budget or deadline). The
   `--rounds` path → final round → finalize worked. The budget and deadline
   paths were covered only by the evaluators' script dry runs.
3. **Check 3 — pass.**
   - Halt detection: "halted r03 found (start …, no end); redone from its
     agenda" was recorded in `session.json` warnings and in the r03
     facilitator notes.
   - The done-session resume:
     - added invocation 2 (`since_epoch`, `first_round: 3`, `limits.rounds: 1`
       as additional);
     - kept the round numbering;
     - kept `conclusion.prev.html` and rewrote `conclusion.html`;
     - recorded `previous_stop_reason`.
4. **Check 4 — pass.**
   - Preflight reran on resume and caught the sonnet failure (HTTP 404
     `model_not_found`).
   - The plan card showed the per-seat fallback to the inherited model, the
     error text, and the fix hint.
   - The warning was recorded in `session.json` and in the log.
   - The pinned reader and researcher fell back to `general-purpose`, noted
     as "tool scope prompt-only".

Findings to fix:

- **R1 (blocking for autonomous use) — facilitator stall.**
  - When a subagent's report arrives via message hand-back first, the
    facilitator ends its turn "waiting for the usage notification". That
    later task-notification does **not** start a new turn, so the run
    stalls.
  - Seen 3 times across 2 runs; each needed an external nudge.
  - Fix: never end a turn to wait for a notification. Proceed on the report,
    and record usage when the notification is seen, or as `estimated`, to be
    reconciled later.
- **R2 — estimates far too low.**
  - Economy, estimated 100k/round: measured 215k / 303k per round. With the
    sonnet seats on the opus fallback, r03 measured 472k.
  - Finalization, estimated 100k: measured 270k / 415k.
  - Durations: estimated 7 min/round, measured 18–27 min; estimated 10 min
    finalization, measured 26–35 min.
  - The opus calls dominate: synthesizer 104k–174k, critic up to 115k,
    writer 148k–198k, each 10–19 min.
  - Totals: run 1 ≈ 790k (910k with +15%); the resume invocation ≈ 914k,
    plus about 109k unrecorded (R4).
  - Fix: re-calibrate `roles.md`, the plan-card estimates, and the
    fallback-to-opus scaling.
- **R3 — `session-state.sh record … cumulative` computes the delta against
  every same-label row in the whole session**, including earlier
  invocations. The writer's fix pass in invocation 2 was recorded as 0; the
  facilitator hand-corrected it and logged a warning. Fix: scope the delta to
  the current invocation (`--since`), or use per-invocation agent labels.
- **R4 — usage of in-flight agents killed at a halt is lost** (about 109k in
  this test: three role agents). Budget accounting under-counts after a
  halt. Fix: on a halted resume, add `estimated` rows for the incomplete
  round's started agents.
- **R5 — research unreachable with `--rounds ≤ 2`.** The researcher is only
  allowed at the agenda step, and never in the final round. The facilitator
  improvised a "protocol exception" in both runs. Fix: allow a research step
  between generation and synthesis, or in the final round when intake
  allowed research.
- **R6 (minor) — cosmetic and log-structure issues.**
  - An empty trailing bullet in the run-1 plan card.
  - After a resume, `process-log.md` keeps a stale Setup "warnings: none" and
    the old `## Stop` section mid-log; Round 03 was appended after it.

Note: the restarted interactive session reported that the Artifact tool was
available, so check 7 may be runnable in this environment.

### Fix rounds after the behaviour checks (2026-11-18)

**Fix round 2** — commits `a50a966` and `78dbc43`. They address R1 and R3–R6,
plus the user-decided budget rule that replaces the R2 re-calibration:

- If usage exceeds the budget at any point (checked after every recorded
  row), the current round becomes the last. It finishes through synthesis,
  then the session finalizes with the stop reason
  `budget exceeded during rNN`.
- Finalization may overrun the budget.
- `check` and `record --budget` report `budget_exceeded`.
- The `roles.md` estimates were deliberately left as they were, at the user's
  request.

A fresh Sonnet evaluator gave PASS, with script dry runs of supersession,
`cumulative --since`, budget thresholds, and `log resume`.

**Live re-check** of the round-2 fixes. Run
`refine-loops/2026-11-18-morning-coffee-or-tea`: economy, 1 combined round,
budget 240k (raised from 200k by a plan-card override, because the pre-round
estimate gate refused to start any round at 200k), `--format artifact`.

- **Check 7 (artifact) — pass.** Published at
  https://claude.ai/artifact/DHW86oz7eWY5zVkZJNn1rs, recorded in
  `session.json`.
- **Budget:** r01 cost about 140k (160k with the overhead), so the
  mid-round overrun rule did not fire live. Finalization (about 203k) pushed
  the total to about 394k with the overhead, and the stop reason states that
  finalization was expected to exceed the budget.
- **R1 — still failing.** Three stalls. Each time the facilitator wrote
  「使用量を記録するため、完了通知を待ちます」 and ended the turn; the
  standing rule alone did not prevent it.

**Fix round 3** — `b37d09d`. It makes R1 structural:

- a wake-source invariant: end a turn only if (a) an agent of the current
  phase is still running, or (b) a background timer was just started;
- step-local "↳" lines on every agent step;
- reconciliation of provisional rows;
- a Gotcha that quotes the forbidden phrase;
- `Bash(sleep:*)` added to the allowlist.

Evaluator: REJECT. The invariant forbade legitimate waits on the user and
the end of the session.

**Fix round 4** — `13eb2e4` adds:

- (c) waiting for the user's answer to a question just asked — never for a
  usage notification;
- (d) the session has ended;
- a ↳ line for the fallback probe;
- the explicit `--economy` research-2 order.

A fresh Sonnet evaluator gave PASS. Non-blocking findings:

- "A background timer is the only allowed way to wait for anything" now
  reads at odds with (a), (c) and (d); "wait for time" is the intended
  meaning.
- The plan card is not explicitly re-shown after a swap re-probe.
- There is no ↳ line for economy research-2.
- The ordering of the preflight-failure choice is unspecified.

Evaluator: PASS — fresh Sonnet evaluator on `13eb2e4`. It ran the four
standard checks, `session-state.sh --help`, a full read of SKILL.md, and a
grep cross-check.
human-review: recommended
Review-state: ready-to-apply

Still open: whether the round-3/4 wording actually prevents the stall in a
live run has not been re-verified. The mid-round budget-overrun rule has
been verified only by script dry runs.

**Live re-check after fix round 4** (2026-11-18). Run
`refine-loops/2026-11-18-wfh-lunch-break-length`: economy, `--rounds 2`,
budget 70k. The user overrode the pre-start gate to exercise the budget
rule.

- **R1 — pass: 0 stalls.** No external nudge was needed. On every hand-back
  the facilitator recorded a provisional `estimated` row and carried on in
  the same turn, and the actual values were recorded moments later. At the
  end, `totals` reports `estimated_calls=0`: every provisional row was
  superseded.
- **Budget-overrun rule — pass.** Usage crossed 70k during r01's generation
  phase. r01 still ran through synthesis and then became the last round:
  `rounds_completed: 1`, and the planned r02 was skipped. Finalization
  followed, with the stop reason `budget exceeded during r01`, recorded in
  `session.json` and in `process-log.md`. The total was 319k subagent tokens
  (367k with the overhead) — the overrun from finalization that the rule
  accepts.
- The conclusion HTML has no external refs or scripts.
