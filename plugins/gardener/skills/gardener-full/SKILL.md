---
name: gardener-full
description: "Thorough repository improvement: runs every /gardener audit and applies the approved fixes, then audits all agent-facing text (CLAUDE.md, AGENTS.md, skills, rules, spec docs), converts enforceable rules into lints/tests, prunes the rest, and keeps only the text that wins a pre-registered, blinded ablation eval. Costly (many headless runs) — explicit invocation only."
argument-hint: "[--skip-eval] [notes: focus, representative tasks]"
disable-model-invocation: true
---

# Gardener Full

The thorough counterpart of `/gardener`: it does not stop at a report. It
applies the approved fixes, turns agent-facing prose into executable checks,
and proves empirically which remaining text earns its context window.

Two files drive it:

- `${CLAUDE_PLUGIN_ROOT}/skills/gardener/SKILL.md` — the regular audit
  (sections 1–6, report format, journal). Execute it; do not duplicate it here.
- `${CLAUDE_PLUGIN_ROOT}/text-audit.md` — the agent-text audit and ablation
  protocol (steps 1–4).

**Cost**: the ablation eval runs 9–18 fresh headless sessions. Show the
estimate at the eval gate and let the user shrink it. `--skip-eval` skips the
eval and the deletions that depend on it.

## Ground rules

- Work on a dedicated branch, `gardener-full/<YYYY-MM-DD>`, cut from the
  current HEAD. Nothing reaches the user's branch until they merge it.
- Every phase ends at an approval gate. Never delete text, add checks, or start
  eval runs without the user's go.
- Enforcement over prose. A rule that a check can enforce becomes a check; a
  recurring failure becomes a test or lint, never new text.
- Never weaken or delete an existing check to make text removable.
- Use the host project's own toolchain (linters, test runner, CI). Ask before
  introducing a framework the project does not use.

## Phases

### 0. Setup

Check that the working tree is clean (ask the user to commit or stash first if
it is not), record the base SHA, and create the branch.

### 1. Health audit

Run every section of the regular `/gardener` audit (ignore its focus-area
argument) and present its report. **Gate**: ask which Proposed Actions to
apply. Apply the approved ones on the branch, committing one logical group at a
time, and run the project's verification after each commit.

### 2. Agent-text audit: inventory, prune, enforce

Follow `text-audit.md` steps 1–2. **Gate**: show the inventory and the plan —
which checks you will add and which prose you will delete — before editing.
Then apply it, enforcing first and deleting second, one commit per group.

### 3. Ablation eval

Follow `text-audit.md` step 3. **Gate**: show a plan card before any run:

- the tasks, rubric and probe tests;
- the pre-registered prune rule;
- the files in each condition;
- the replicate count, model and per-run budget;
- the estimated total cost and time.

Commit the pre-registration before the first run.

### 4. Act on the results

Follow `text-audit.md` step 4. **Gate**: show the scorecard and the deletions
the prune rule requires before deleting. Turn recurring failure modes into
tests or lints.

### 5. Report and journal

Present one report:

- the `/gardener` report sections (Summary / Critical / Recommended / Info /
  Actions taken);
- the text-audit scorecard, the never-opened text, and where text helped or
  hurt;
- the commits on the branch, and the bytes of agent-facing text before and
  after.

Append a journal entry to `.gardener-journal.md` in the `/gardener` format,
listing `health audit, text audit, ablation eval` (or `eval skipped`) under
**Sections run**. Leave the branch for the user to review and merge.
