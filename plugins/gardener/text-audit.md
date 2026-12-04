# Agent-Text Audit and Ablation Protocol

Used by `/gardener-full` (phases 2–4). Goal: replace as much unstructured
agent-facing text as possible with executable code, types, lints and tests,
then prove empirically which remaining text earns its context window.

## Scope

**In scope** — text that instructs agents working on *this* repo:

- `CLAUDE.md` / `AGENTS.md` at any level;
- `.claude/skills/**`, `.claude/agents/**`;
- `.cursor/rules/**`, `.cursorrules`, `.github/copilot-instructions.md` and
  similar harness rule files;
- architecture, spec and design markdown that agents are told to read.

**Out of scope:**

- text the repo ships as its *product* — for example the skills or prompts of
  a plugin or skill library, or prompt templates loaded at runtime. Their
  quality is a product question, not context cost;
- user-level files outside the repo;
- records such as tickets, journals and changelogs.

## Step 1 — Inventory and classify

1. List every in-scope file with its byte size (`wc -c`) and how it reaches an
   agent: auto-loaded every session, on demand (skill, agent), or only when
   referenced.
2. Split each file into claims, and classify each claim:
   - **R — restates code or types**: the code already says it. Delete it.
   - **E — mechanically enforceable**: convert it into a linter rule, a
     compiler or type check, a typed API, a test or a CI step, then delete it.
   - **J — irreducible judgment call**: keep it only if it is concise.
3. Output a table per file: bytes, the R/E/J counts, and for each E claim the
   check that will replace it.

## Step 2 — Prune and enforce

Enforce first, delete second:

- **E claims.**
  - Implement the check in the project's existing toolchain.
  - Prove it: the check fails on a minimal violating example and passes on
    the current tree.
  - Delete the prose in the same commit as the check.
- **R claims.** Delete them.
- **Root instructions** (`CLAUDE.md` / `AGENTS.md`). Shrink them to the J
  claims that no automated check can catch.
- Run the project's verification after every commit.

## Step 3 — Blinded ablation eval

### 3.1 Tasks

Pick 1–2 representative real tasks from the repo's history (recent commits,
tickets, issues, session logs). For each task, write:

- the task prompt, phrased as a user would phrase it;
- an objective rubric: at least 5 independently checkable items, with points;
- automated probe tests and stress tests — scripts that run against the
  resulting tree and count toward the score.

### 3.2 Pre-register

Before any run, write `.gardener-eval/<YYYY-MM-DD>/preregistration.md` and
commit it. Record that SHA in the report, and do not edit the file once runs
start. It must contain:

- the tasks, rubric and probe tests;
- the conditions and the exact files in each;
- the replicate count, the model, the flags, the per-run budget and timeout;
- the **prune rule**. Default: for each pair of a larger and a smaller text
  set (A vs B, B vs C), drop the larger set's extra text unless its median
  total score beats the smaller set's by at least 2 points.

### 3.3 Conditions

Make three commits from the post–step-2 tree that differ **only** in the text
under test, and verify that with `git diff --stat`:

- **A** — the full current instructions and skills;
- **B** — domain-only instructions: project-specific knowledge, with no
  general-purpose skills or extra docs. Write down exactly which files this
  keeps;
- **C** — minimal root instructions only, with zero skills and extra docs.

### 3.4 Replicates

Run 3 replicates per condition per task. Each runs in its own fresh
`git worktree` at the condition's commit, as a fresh headless process:

```sh
cd <worktree> && timeout <T> claude -p "<task prompt>" \
  --bare --add-dir <worktree> \
  --output-format stream-json --verbose --no-session-persistence \
  --model <M> --max-budget-usd <B> --allowedTools <tools the task needs>
```

- `--bare` skips CLAUDE.md auto-discovery, so user-level memory cannot leak
  in. `--add-dir <worktree>` supplies the worktree's own `CLAUDE.md`. Add
  `--plugin-dir` for any plugin under test.
- On the first replicate, check the stream-json init event and the early
  turns: which instruction files, skills and plugins were actually in
  context? Fix the invocation before running the rest.
- Use the same model, flags, allowed tools, budget and timeout for every run.
  In `-p` mode an unapproved tool is denied, so pre-allow the build and test
  commands the task needs.
- Keep for each replicate: the transcript, the final diff against the
  condition commit, the built artifacts, and the probe-test output.
- Runs may go in parallel, but never share a worktree, or any cache that
  carries state between runs.

### 3.5 Leak audit

For every transcript:

- list the files actually opened (Read / Grep / Glob, shell `cat`, …) and
  the skills invoked;
- separate those from text that only sat in the system prompt.

A leak is a run reaching text its condition should not have: outside its
worktree, through git history, a parent-repo path, or a network copy. Discard
and rerun leaked replicates, and report the count.

### 3.6 Blinded grading

1. Build one packet per replicate: the diff, the artifacts and the
   probe-test results.
2. Strip branch names, SHAs, commit messages, and any path or note that
   reveals the condition.
3. Assign random IDs, and shuffle.
4. Grade against the rubric with a **separate judge model**, given no
   condition information:
   - the Codex CLI (`codex exec`, read-only) when it is installed and working;
   - otherwise a Claude subagent on a different model from the runs.
5. The total score is the probe tests plus the judge's rubric score, as
   pre-registered.
6. Unblind only after every score is recorded.

## Step 4 — Report and act

- **Scorecard.** For each task × condition: the replicate scores, the
  median, and the prune rule's verdict.
- **Never-opened text.** The files and skills that no replicate in any
  condition opened.
- **Helped / hurt.** Where text helped or hurt, citing transcript evidence:
  a rule followed, a skill misapplied, a detour caused by extra text.
- **Delete** everything that fails the pre-registered prune rule (behind the
  approval gate).
- **Recurring failure modes** become tests or lints, under the same
  enforce-then-verify discipline as step 2 — never new prose.
- **Evidence.** Keep `.gardener-eval/<YYYY-MM-DD>/`: the pre-registration,
  the scorecard, the blinded packets, and the ID mapping. Transcripts can be
  large, so ask whether to commit or gitignore them.
