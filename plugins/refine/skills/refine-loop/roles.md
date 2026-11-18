# refine-loop — roles, presets, and estimates

## Role design

Keep **3–4 roles** (3 in `--economy`). Differentiate them by **viewpoint,
evaluation criteria, and prohibitions** — never by job titles or celebrity
personas: a title invites a stereotype, while a prohibition forces a different
search. Generate the cards for the topic: the preset tables below are starting
points, not fixed casts.

- **The critic is a fixed slot** in every preset and is the default `opus`
  seat, so at least one role runs on `opus` in every mode. The user can move the
  `opus` seat in the plan card, but never remove the last one.
- Other roles default to `sonnet`.
- There is no questioner or moderator role: the facilitator injects the novel
  question in the agenda step (`round-protocol.md`, T1).
- In `--economy`, drop the least distinctive non-critic role.

### Role card schema

```
slug:        lowercase-kebab, unique, does not reveal the viewpoint in prose (e.g. critic, feasibility)
viewpoint:   the lens this role looks through, one sentence
criteria:    2–4 things it judges every idea by
prohibitions: 1–3 moves it must not make (e.g. "no feasibility hedging", "no new ideas, only tests of existing ones")
model:       sonnet | opus | fable
```

The critic card always includes the prohibition "no objection without a
concrete alternative".

## Presets

| Preset | Default roles (slug: viewpoint) | Conclusion appendix |
|---|---|---|
| brainstorm | `divergent`: maximize distinct options · `analogist`: transfer solutions from unrelated domains · `feasibility`: what can be built or done with the stated constraints · `critic`: why each option fails, and what to do instead | option portfolio + evaluation axes |
| research | `definitions`: terms, scope, and what exactly is claimed · `prior-work`: what is already known, by whom, and the gap · `method`: how the claim could be tested or supported · `critic`: reviewer #2 — the strongest rejection and a fix | concept map + glossary |
| experiment | `hypothesis`: crisp, falsifiable hypotheses · `confounders`: statistics, controls, and confounders · `resources`: cost, time, equipment, feasibility · `critic`: falsification and pre-mortem | hypothesis / controls / metrics / falsification table |
| design | `architect`: structure, boundaries, and change cost · `requirements`: users, needs, and acceptance · `ops-security`: operation, failure modes, and security · `critic`: YAGNI and simplicity — the smallest design that works | ADR-style decision record |

Example prohibitions: `divergent` — no evaluating feasibility; `analogist` —
no examples from the topic's own domain; `feasibility` — no rejecting without
naming the binding constraint; `prior-work` — no claim without a source or an
explicit "unverified"; `method` — no method without its failure mode;
`requirements` — no implementation detail; `architect` — no requirement
invention.

### Preset appendices

- **brainstorm** — the option portfolio (each active ledger idea with its
  status) scored on 3–5 evaluation axes chosen in the rounds, plus the axes'
  definitions.
- **research** — a concept map as a nested list or table (concept → relation →
  concept) and an extended glossary with definitions and sources.
- **experiment** — a table: hypothesis · manipulation · controls · metric ·
  falsification criterion · expected result.
- **design** — an ADR: context, decision, status, consequences, alternatives.

### Preset inference (when `--preset` is omitted)

Pick the first that matches the brief; show it in the plan card, where the user
can change it.

1. Asks to test, measure, compare, or validate something empirically, or
   mentions hypotheses, samples, controls → `experiment`.
2. Asks to build, architect, or choose between technical designs, or names
   code, APIs, systems, or the working repository → `design`.
3. Asks to frame, position, or survey an idea against existing knowledge, or
   mentions papers, literature, a thesis, a grant → `research`.
4. Otherwise (generate options, explore, name, plan) → `brainstorm`.

## Estimates

Starting values for the plan card and for `session-state.sh check` before any
round has been measured (`--r1-tokens`, `--r1-secs`, `--fin-tokens`,
`--fin-secs`). After round 1, `check` uses measured rounds. Tokens are summed
`subagent_tokens` (cached context included, so they run large); `check` adds
the main-session overhead (+15% by default) on top.

| Preset | standard | `--no-fable` | `--economy` |
|---|---|---|---|
| brainstorm | 300k tokens / 900 s | 250k / 780 s | 100k / 420 s |
| research | 400k / 1200 s | 350k / 1080 s | 200k / 720 s |
| experiment | 300k / 900 s | 250k / 780 s | 100k / 420 s |
| design | 300k / 900 s | 250k / 780 s | 100k / 420 s |

- `research` includes one likely researcher call per round (85k–157k each).
- Finalization (writer + reader + fix pass): 100k tokens / 600 s.
- Model preflight: one probe per distinct model, recorded as round `00`.

When a completion reports no usage, record an estimate flagged `estimated`:
probe 15k; role generation 45k; resumed critique 25k; synthesis 60k; review
40k; disposition 30k; researcher 120k; writer 80k; reader 30k; fix pass 30k.

These numbers are first calibrations (2026-11-18: ~23k fixed cost per spawn,
85k–157k per web-researching agent). Resumed agents re-send their context, so
standard rounds may land nearer 300k–450k. Re-calibrate from real
`usage.tsv` files.
