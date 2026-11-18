---
title: Decide how this repo handles refine-loops/ session output
type: chore
priority: low
status: open
created: 2026-11-18
updated: 2026-11-18
---

## Description

`/refine-loop` writes its session directories under `refine-loops/` in the
current working directory. By design (ticket 0010, decision 8.10), the skill
never edits the project's `.gitignore`; whether to commit these directories is
the host project's call.

The 0010 behaviour checks were run from this repo's root, so three test
sessions are now untracked here:

- `2026-11-18-kinoko-vs-takenoko-taste`
- `2026-11-18-morning-coffee-or-tea`
- `2026-11-18-wfh-lunch-break-length`

They hold `brief.md`, `state.md`, `rounds/`, `usage.tsv`, `process-log.md`,
and the conclusion HTML.

Decide for this repo:

- delete the test sessions;
- keep them locally and add `refine-loops/` to `.gitignore`;
- or commit one of them as a worked example under a docs path. The
  `usage.tsv` and `process-log.md` files are useful as cost and behaviour
  references.
