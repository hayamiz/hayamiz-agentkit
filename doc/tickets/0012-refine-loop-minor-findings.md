---
title: Address minor refine-loop findings left from the 0010 review
type: enhancement
priority: low
status: open
created: 2026-11-18
updated: 2026-11-18
---

## Description

Non-blocking findings from the independent evaluator reviews of ticket 0010.
Details are in `doc/tickets/resolved/0010-multi-agent-refinement-loop.md`, in
the `## Resolution` follow-ups and the "Fix rounds" section. None of them
blocked the merge. Fix them, or explicitly decide to leave them:

`plugins/refine/skills/refine-loop/SKILL.md`:

1. The standing rule says "A background timer is the only allowed way to
   wait for anything". That now reads at odds with wake sources (a), (c) and
   (d); the intent is "the only allowed way to wait for time".
2. After a plan-card swap introduces a new model and its probe hands back,
   the text does not say to re-show the plan card (it is only implied).
3. In `--economy`, the research-2 step has no "↳" line of its own. Only the
   bullet stating that it runs alone after generation covers it.
4. On a preflight failure, the order is unspecified: is the fallback probe
   launched before or after the user answers the accept-fallback / stop
   choice?
5. On a halted resume where the budget was already exceeded in the halted
   round, `check` returns `next=finalize` while `incomplete=NN`, so that
   round is never synthesized. Decide whether to synthesize what exists
   first.

`plugins/refine/scripts/session-state.sh`:

6. `--rounds 0` / `--budget 0` silently mean "no limit", and `--rounds 1.5`
   rounds to 2. Reject them, or document them.
7. `log <dir> resume --invocation N` is not idempotent: running it twice
   adds a second `### Resume` block.
8. `_effective` supersedes provisional rows with `cum[k] >= ts` at
   one-second granularity. Same-second edge cases are theoretical, but note
   them or tighten the check.
