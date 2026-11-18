---
title: Live-verify refine-loop deadline stop and marketplace install
type: test
priority: medium
status: open
created: 2026-11-18
updated: 2026-11-18
---

## Description

Follow-up from ticket 0010 (`doc/tickets/resolved/0010-multi-agent-refinement-loop.md`,
see `## Resolution` → "Human-review behaviour checks" and "Fix rounds"). The
`refine` plugin (`/refine-loop`) was merged on 2026-11-18. Two things were not
verified in a live run:

1. **Deadline stop** (`--for <dur>` / `--until HH:MM`).
   - The budget and rounds limits were exercised live.
   - The deadline path (switch to a final converge round, then
     finalization, with a time reserve) was checked only by
     `session-state.sh check` dry runs.
   - Procedure:
     1. Start `claude --plugin-dir plugins/refine` in this repo.
     2. Run `/refine-loop "<small topic>" --economy --rounds 3 --for 20m`
        (economy rounds have measured 18–27 min, so 20m should force an
        early final round or finalization).
   - Confirm:
     - the round kinds in `process-log.md`;
     - `session.json` `stop_reason` names the deadline;
     - the run does not stall.
2. **Marketplace install.** After the push, run
   `/plugin marketplace update hayamiz-agentkit` (or add it), then
   `/plugin install refine@hayamiz-agentkit`. Confirm that `/refine-loop`
   appears and that the `refine:*` agents resolve. Until now the plugin has
   only been loaded via `--plugin-dir` from a worktree.

Record the results (and any defects found) in this ticket.
