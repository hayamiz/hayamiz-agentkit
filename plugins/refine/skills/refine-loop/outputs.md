# refine-loop — file schemas and output formats

The reference for every file a session writes. Paths are relative to the
session directory `refine-loops/<YYYY-MM-DD>-<slug>/` unless stated otherwise.
The prompt templates in `round-protocol.md` repeat the parts each agent needs,
so agents never have to read this file.

## Session directory

```
refine-loops/<YYYY-MM-DD>-<slug>/
├── session.json              config, models, status (facilitator only)
├── brief.md                  goal, criteria, constraints, materials, glossary
├── state.md                  conclusion, frontier, idea ledger, minority, critiques
├── usage.tsv  rounds.tsv     ledgers (session-state.sh only)
├── process-log.md            append-only audit trail (Markdown only)
├── conclusion-template.html  copy of assets/conclusion-template.html
├── conclusion.html | conclusion.md   (+ conclusion.prev.<ext> after a re-run)
├── reader-questions.md       reader findings and how the fix pass handled them
├── materials/
│   ├── research-rNN.md       researcher notes for round NN
│   └── papers/               index.md, requests.md, .gitignore (*.pdf), P<n>-*.pdf
└── rounds/rNN/               two-digit round numbers: r01, r02, ...
    ├── agenda.md             facilitator
    ├── role-<slug>.md        one per role (independent generation)
    ├── anon/proposal-<X>.md  anonymized, shuffled copies (session-state.sh anon)
    ├── anon-map.tsv          label → role mapping; never shown to roles
    ├── critique-<slug>.md    cross-critique (skipped in --economy)
    ├── synthesis.md          synthesizer
    ├── review.md             big-picture reviewer (skipped in --economy / --no-fable)
    └── log-entry.md          synthesizer's process-log entry for the round
```

## brief.md

Written by the facilitator after intake; re-read by every agent.

```markdown
# Brief: <title in the brief's language>

brief_lang: <ja | en | ...>      # language of the user's brief; the conclusion uses it
work_lang: <en | ...>            # language of all internal files (default en)
preset: <brainstorm | research | experiment | design>

## Goal
## Success criteria
## Constraints
## Materials
- <path or URL> — <what it is, what it is for>
## Original request (verbatim)
## Glossary
| brief-language term | working term | note |
|---|---|---|
## User decisions
- <YYYY-MM-DD> <rNN | intake | checkpoint>: <decision or added constraint>
```

The glossary fixes one working term per key concept. Every prompt uses the
working term; the conclusion writer maps it back. When `brief_lang` equals
`work_lang`, keep the table for definitions only. User quotes and source
excerpts stay verbatim in their original language everywhere.

## state.md

Rewritten by the synthesizer every round (phase 4, revised in phase 6).

```markdown
# State
updated: rNN

## Current conclusion
<the one current recommendation, ≤200 words>

## Frontier
| id | question | tag | source | status |
|---|---|---|---|---|
| F3 | ... | needs-research | R2 review | open |
| F4 | ... | user-decision | R2 synthesis | open |
| F5 | ... | - | R1 role | answered R3 |

## Idea ledger
| id | idea | lineage | status | reason | sources |
|---|---|---|---|---|---|
| I7 | ... | from I2 + I5 | active | - | R2, P1 |
| I8 | ... | new R3 | rejected | "quoted reason" (R3 critique-feasibility) | R3 |

## Minority positions
- M1 (<role slug>, since R2): <position> — lost because <...> — would win if <...>

## Recurring critiques
- C2 (R1, R2, R3): <critique> — <addressed | open>

## Role positions
- <role slug>: <latest stance in one line> (rNN)
```

- Frontier `tag`: `needs-research` (the researcher can answer it),
  `user-decision` (only the user can), or `-`. `status`: `open`,
  `answered rNN`, or `dropped rNN: "<quoted reason>"`.
- Ledger `status`: `active`, `merged into I<n>`, or `rejected`. Removing or
  rejecting an idea requires a quoted reason with its source file; ideas are
  never deleted from the table. New ideas derive from existing ones (record the
  lineage) rather than overwriting them.
- `sources`: round IDs (`R3`) and paper keys (`P2`), so claims that depend on a
  paper can be found when its full text arrives.
- `new_unique_ideas` for a round = ledger rows added that round that are not a
  rewording of an existing row.

## session.json

Written only by the facilitator (Write the whole file each time).

```json
{
  "schema": 1,
  "topic": "one line",
  "slug": "2026-11-18-example-topic",
  "status": "running | halted | done",
  "preset": "design",
  "mode": "standard | no-fable | economy",
  "format": "html | md | artifact",
  "checkpoint": false,
  "research": true,
  "brief_lang": "ja",
  "work_lang": "en",
  "limits": { "rounds": 4, "deadline_epoch": 0, "budget_tokens": 1500000, "round_cap": 10 },
  "estimates": { "r1_tokens": 300000, "r1_secs": 900, "fin_tokens": 100000, "fin_secs": 600, "overhead": 0.15 },
  "invocations": [ { "since_epoch": 1795000000, "first_round": 1, "limits": { "rounds": 4 } } ],
  "roles": [ { "slug": "critic", "model": "opus", "card": "one-line viewpoint" } ],
  "agents": { "synthesizer": "opus", "reviewer": "fable", "researcher": "sonnet", "reader": "sonnet" },
  "models": { "fable": { "result": "ok | fallback | error", "used": "fable | opus | inherit", "error": "" } },
  "warnings": [ "rNN: text" ],
  "rounds_completed": 3,
  "stop_reason": "",
  "artifact": ""
}
```

`0` means "not set" for a limit. `invocations[-1].since_epoch` is the epoch at
invocation start, taken before the preflight probes are spawned, so each
invocation's budget includes its own probes. It is the `--since` value for
`check`, `totals`, and `record`, so limits added on `--resume` count only the
new invocation. Every resume appends an entry; a halted resume copies the
halted entry's `since_epoch` and limits, so they continue. `research` is the
plan card's research on/off.

## usage.tsv and rounds.tsv

Maintained by `session-state.sh`; never edit them by hand.

- `usage.tsv` — `ts  round  phase  agent  tokens  duration_ms  note`. `round` is
  `00` for setup (preflight probes), `NN` for a round (researcher calls count
  toward the round they feed), `F` for finalization. `note` is one of:
  - `-` — measured;
  - `estimated` — provisional, no usage seen yet;
  - `estimated halted` — an agent lost in a halt; never superseded;
  - `cumulative:<raw>` — a resumed agent's cumulative report, stored as the
    delta over its measured rows since `--since`.
- The file is append-only. `totals`, `check`, and `log` ignore a provisional
  `estimated` row once the same round/phase/agent has a measured row, or once
  a later `cumulative:` row for the same round/agent covers it.
- `rounds.tsv` — `round  start  end` (epoch seconds; `end` is `-` while a round
  runs). A round with a start and no end is incomplete and is redone.

Use one stable `agent` label per spawn and reuse it for its resumes, e.g.
`r03-critic`, `r03-synth`, `r03-review`, `r03-research`, `r03-research-2`,
`F-writer`, `F-reader`, `probe-fable`. A redone halted round adds `-redo`
(`r03-critic-redo`, then `-redo2`).

## Round files

`rounds/rNN/agenda.md` (facilitator):

```markdown
# Agenda rNN
kind: diverge | deepen | stress-test | final | combined
## Questions
1. <frontier item F3 or review suggestion> (source)
2. ...
3. <novel question> (novel: <why it is unlike anything asked so far>)
## Focus materials
- <paths or research notes to read>
## Facilitator notes
- <e.g. assumption reversal requested: round 1 was unanimous>
```

`role-<slug>.md` (frontmatter is stripped by `anon`; the body must not name the
role):

```markdown
---
role: <slug>
round: NN
model: <alias>
---
## Reasons
## Position
<one paragraph, ≤120 words — the excerpt the next round re-injects>
## Proposals
- NEW: <idea> | I7+: <extension of a ledger idea>
## Objections and alternatives
## Open questions
- <question> [needs-research | user-decision]
```

`critique-<slug>.md` (≤300 words):

```markdown
---
role: <slug>
round: NN
stance: kept | changed
---
## Reasons
## Strongest objection
<to Proposal X, with a concrete alternative>
## What I would adopt
<from Proposal Y>
## Stance
kept | changed — evidence: <the new evidence or counterexample>
```

`synthesis.md` (synthesizer; the frontmatter is the convergence signal):

```markdown
---
round: NN
kind: <kind>
delta: none | minor | major
new_unique_ideas: N
unanimous: yes | no
frontier_open: N            # open frontier items not tagged user-decision
needs_research: none | F3, F7
---
# Synthesis rNN
## Agenda recap
## Per-role input
## Recommendation             (exactly one)
## Alternatives and why they lost
## Minority positions
## Stance changes             (role, from → to, evidence)
## Delta from the previous round
## Next steps
## Review dispositions        (phase 6: V1 adopted — ... / V2 declined — <reason>)
```

`review.md` (reviewer):

```markdown
---
round: NN
drift: none | minor | major
points: N
---
## Points
- V1 [drift | premature-convergence | missing-perspective | framing | other]: <observation> — suggestion: <...>
## Suggested next agenda
1. ...
```

`log-entry.md` (synthesizer; appended to the process log by
`session-state.sh log`, which adds the `## Round NN — <kind>` heading and the
usage block):

```markdown
### Agenda
### Roles
- <slug> (<model>): <≤40-word summary> → rounds/rNN/role-<slug>.md
### Critique
- <slug>: <objection → Proposal X; adopts ...> → rounds/rNN/critique-<slug>.md
### Stance changes
### Synthesis
<recommendation in ≤80 words> → rounds/rNN/synthesis.md
### Review dispositions
### Delta
delta: <none|minor|major>; new_unique_ideas: N; <what moved and why>
```

Write `none` under a heading that does not apply (e.g. `### Critique` in
`--economy`); never drop a heading.

## process-log.md

Markdown only, fixed headings, machine-friendly; not formatted for direct
reading (the user asks Claude Code to expand it on demand). The facilitator
creates it after the plan card; everything after that is appended by
`session-state.sh log`.

```markdown
# Process log: <topic>

session: refine-loops/<dir>
brief: brief.md

## Timeline

| round | kind | start | end | secs | tokens | delta | new_ideas |
|---|---|---|---|---|---|---|---|
<!-- /timeline -->

## Setup

- preset / mode / format / work_lang / brief_lang:
- limits:
- roles: <slug (model)>, ...
- models: <alias → ok | fallback → x | error: ...>
- warnings:

## Round 01 — diverge          (appended per round)
...
## Stop                        (appended once, before finalization)
```

Keep the `<!-- /timeline -->` marker line exactly; `log` inserts each timeline
row above it.

After a resume, `log resume --invocation N`:

- renames the previous `## Stop` to `## Stop (invocation N-1)`;
- scopes the original Setup line to `- warnings (invocation 1): ...`;
- adds a `### Resume (invocation N)` entry (`resumed_at`, this invocation's
  warnings) at the end of Setup.

New rounds are then appended as usual. The session's last section is its one
unlabelled `## Stop`.

## Research notes and papers

`materials/research-rNN.md` (researcher):

```markdown
---
round: NN
frontier: F3, F7
---
## F3: <question>
- <finding> — FACT | INFERENCE — source: <URL> | P2 (full text | abstract only)
## Unresolved
- F7: <why>
```

`materials/papers/index.md`:

```markdown
| key | citation | doi | url | status | file | note |
|---|---|---|---|---|---|---|
| P1 | Author et al. (2025). Title. Venue | 10.xxxx/yyy | https://arxiv.org/abs/... | stored | P1-author2025.pdf | |
| P2 | ... | ... | https://doi.org/... | needs-user | - | abstract only |
```

`status`: `stored` (fetched open-access full text), `needs-user` (paywall,
login, captcha — abstract only until the user supplies it), `user-supplied`
(the user dropped the PDF in and the claims were re-checked).

`materials/papers/requests.md` — one entry per `needs-user` paper:

```markdown
## P2 — <citation>
- needed for: I7, F3
- access: <DOI resolver URL>, <publisher page>, <any alternative copies>
- save as: materials/papers/P2-<short>.pdf, then run /refine-loop --resume <dir>
```

`materials/papers/.gitignore` contains `*.pdf`, so full texts are never
committed by accident. It is the only ignore file the skill writes.

## Conclusion document

Written by a fresh writer from `brief.md`, `state.md`, every
`rounds/*/synthesis.md`, and `materials/` (for citations) — never from the raw
role or critique transcripts. Written in `brief_lang`; working terms are mapped
back through the glossary. It must be **self-contained**: a reader with no
access to the process log or any prior context understands it.

It is written for a capable reader who is new to the problem: they know none of
its background, its terms, or the session. It starts with a rough picture in
plain words and goes deeper section by section; the detailed explanations and
the concrete material of the study come last. A reader who stops after any
section has a correct, if coarser, picture.

Sections, in this order, in three layers:

*Overview — plain words for a newcomer*

1. TL;DR — 3–5 sentences: the question, the recommendation, the main reason,
   the main risk, and what the reader is asked to decide, if anything.
2. Problem and background — the situation and why it matters, the goal and
   the success criteria, the constraints; start from what a newcomer knows.
3. Key ideas — the few concepts, mechanisms, or trade-offs the conclusion rests
   on, each explained plainly (what it is, why it matters here) before any
   formal definition; a simple diagram where a structure or a flow is easier
   to see than to read.

*The argument — labels and citations from here on*

4. Conclusion
5. Rationale — the main reasons, a short paragraph each, each linking to its
   subsection in Details
6. Alternatives considered and why they were rejected
7. Risks, pre-mortem, and kill criteria
8. Open questions and minority positions
9. Next actions

*Details and reference*

10. Details — the deeper explanations and the concrete material of the study:
    mechanisms, numbers, worked examples, the evidence behind each reason,
    research findings, and what each round settled; one subsection per topic of
    Key ideas and Rationale, in their order.
11. Glossary
12. Appendix — the preset appendix (`roles.md`)
13. Sources — rounds, papers, and materials cited

Rules:

- Big picture before details. Each section uses only plain words and what
  earlier sections have explained. Introduce a concept in one plain sentence
  before its formal definition, symbol, or abbreviation. A specific (a number,
  a configuration, a mechanism's name) appears first where the argument needs
  it, and in full in Details.
- The overview (1–3) carries no labels, citations, round or idea IDs, or role
  names. Every claim it makes beyond the brief is argued, labelled, and cited
  from the Conclusion on.
- From the Conclusion on, every claim carries one label: **FACT** (backed by a
  cited source or a user-supplied material), **INFERENCE** (reasoned from
  facts; say from what), or **ASSUMPTION** (taken as given; say what would
  falsify it). A FACT without a source is relabelled ASSUMPTION.
- Citations: `R3` links to `rounds/r03/synthesis.md`; `P2` links to the
  `materials/papers/index.md` row. Claims resting on a `needs-user` paper say
  "abstract only", and its Sources entry says "full text not verified". The
  document must read fine without following any link.
- Minority positions are kept, with what would make them win.
- Define every term at first use and in the Glossary. Session jargon (round
  numbers, role slugs) appears only in Details and Sources, explained.

Formats:

- `html` (default) — start from `conclusion-template.html`; keep its inline CSS;
  set `<html lang>` to `brief_lang`. One self-contained file: no scripts, no
  external stylesheets, fonts, images, or other remote resources (inline SVG
  diagrams are fine); print-friendly. Links (`<a href>`) to the session files
  are fine. When the `local-page` plugin is enabled, the facilitator shows it
  as a local page (SKILL.md §7).
- `md` — the same sections as Markdown headings; labels as `**[FACT]**` etc.
- `artifact` — the HTML file, then published with the Artifact tool by the
  facilitator. The file stays on disk either way.

`reader-questions.md` (facilitator, from the reader's reply, then the writer's
fix report):

```markdown
# Reader questions
| # | quote | question | kind | fix |
|---|---|---|---|---|
| 1 | "<passage>" | <what is unclear> | unclear | fixed: <how> |
| 2 | "<passage>" | <...> | user-decision | listed under Open questions |
```
