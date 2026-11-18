---
title: Add a multi-round, multi-agent idea-refinement skill (refine-loop)
type: feature
priority: medium
status: open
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

Output format defaults to **HTML**; the user can choose Markdown or a
Claude Code artifact instead.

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
- **Fresh role subagents every round**, not continued via `SendMessage`. The
  state files are the source of truth. Reasons: cost stays roughly linear in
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
  - self-containedness reader: a lightweight model;
  - if a model alias fails (e.g. Bedrock `model_not_found`), fall back to the
    inherited model and record a warning (fail-warn, never fail-stop).
- **On detected convergence:** run **one stress-test round** (assumption
  reversal + pre-mortem). If that still produces no material change, stop
  early and record the reason. Never spend the remaining budget repeating the
  same discussion.
- **Output format is asked up front** (in the plan card, see below), so an
  autonomous run never blocks at the end. The artifact option is offered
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
 ├─ R0 intake: goal, success criteria, constraints, materials → brief.md
 ├─ Plan card: roles, per-role models, estimated tokens/time, output format
 │             → user answers go / swap / drop
 ├─ Round k
 │   1. Agenda (main): pick 2–3 questions from the open-question frontier
 │      and the previous review's suggestions
 │   2. Independent generation: 3–4 roles in parallel, blind to each other
 │   3. Anonymized cross-critique: parallel, ≤300 words each; changing a
 │      stance requires citing new evidence or a counterexample
 │      (skipped in --economy)
 │   4. Synthesis (synthesizer agent): draft conclusion + state-file update
 │   5. Big-picture review (fable): drift from the brief, premature
 │      convergence, missing perspectives, framing problems; suggests the
 │      next agenda (skipped with --no-fable / --economy)
 │   6. Finalize (main): apply the review, append to the log, check limits
 │      and convergence
 ├─ The last round is always a "converge + pre-mortem" round, chosen by
 │  back-calculating from the remaining rounds / time / budget
 └─ Finalize: render the process log → a fresh agent writes the conclusion
    doc → a fresh reader agent checks it is self-contained → fix pass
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
personas. Keep 3–4 roles. A critic and a Socratic questioner/moderator are
fixed slots in every preset.

| Preset | Example roles | Conclusion-doc appendix |
|---|---|---|
| brainstorm | divergent generator, cross-domain analogist, feasibility, critic | option portfolio + evaluation axes |
| research | terminology/definitions, prior-work mapper, reviewer #2, questioner | concept map + glossary |
| experiment | hypothesis, statistics/confounders, resources/feasibility, falsification/pre-mortem | hypothesis / controls / metrics / falsification table |
| design | architect, user/requirements, ops/security, YAGNI simplifier | ADR-style decision record |

### Stopping and budget

- **Hard limits:** `--rounds N`, `--for 45m` / `--until HH:MM`, `--budget <tokens>`.
  - At least one limit is required; if none is given, default to 3 rounds.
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
  - the idea ledger's new-unique rate is low.
- **State is written after every round.** An interrupted session is left as
  `status: halted` and continues with `--resume <dir>`. `--resume` also lets
  the user add rounds after reading the conclusion.

### State files and outputs

Session directory (in the current working directory):
`refine-loops/<YYYY-MM-DD>-<slug>/`

- `brief.md` — goal, success criteria, constraints, terms. Re-injected into
  every prompt to prevent drift.
- `state.md` — current conclusion, the open-question frontier, the
  deduplicated idea ledger (with lineage and rejection reasons), minority
  positions, and recurring critiques. Recurring critiques are re-injected
  into all roles, as in co-scientist's meta-review.
- `session.json` — config, per-round tokens and duration, model fallbacks,
  stop reason, and status (`running` / `halted` / `done`).
- `rounds/rNN/` — `agenda.md`, `role-*.md`, `critique-*.md`, `synthesis.md`,
  `review.md`.
- `process-log.{html,md}`:
  - a timeline at the top;
  - per round: agenda, each role's points (summary, with the full text
    collapsed), the critique, stance changes with their evidence, the
    synthesis, the Fable review and what was applied, the delta from the
    previous round, and tokens and time;
  - the stop reason at the end.
- `conclusion.{html,md}`:
  - sections: TL;DR / problem and background / conclusion / rationale /
    alternatives considered and why they were rejected / risks, pre-mortem
    and kill criteria / open questions and minority positions / next
    actions / glossary, plus the preset appendix;
  - every claim is labelled FACT, INFERENCE, or ASSUMPTION;
  - it links to the relevant rounds in the process log, but must read fine
    without them;
  - it is written by a fresh agent from `brief.md` + `state.md` + the round
    syntheses (not the raw transcripts), then checked by a fresh reader agent
    that sees only the document and lists anything it cannot understand;
    the writer fixes those items.
- HTML is a single self-contained file: inline CSS, no external requests,
  print-friendly. An artifact is the same HTML published through the
  Artifact tool.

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
│   └── assets/report.css   shared HTML style (inlined into outputs)
├── agents/
│   ├── refine-synthesizer.md   Read/Write, model: opus
│   ├── refine-reviewer.md      read-only, model: fable
│   └── refine-reader.md        read-only, lightweight model
└── scripts/session-state.sh    init / record usage / check limits (jq), deterministic arithmetic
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
             [--checkpoint] [--resume <dir>]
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
4. A forced model failure falls back to the inherited model and records a
   warning in `session.json` and the log.
5. The reader agent's questions about `conclusion.html` are empty or
   user-decision-only, and the HTML opens with no external requests.
6. `--checkpoint` pauses after each round. The default run does not pause.
7. Artifact publishing: checked separately in a claude.ai-signed-in session.

Follow the superpowers `writing-skills` approach: pressure-test the skill
with subagents.

### Out of scope (possible follow-ups)

- A Codex CLI participant as a cross-model critic (fail-warn). Reported to be
  high-value, but a separate dependency.
- Tuning the soft-convergence thresholds after real use.
- An unattended mode built on the `Workflow` tool.
- Virtual-Lab-style parallel meetings merged into one (high cost).
