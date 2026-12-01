---
title: Add /ticket-show to view a single ticket's content
type: feature
priority: medium
status: resolved
created: 2026-12-01
updated: 2026-12-01
---

## Description

The `ticket` plugin has no skill for simply reading one ticket. The existing
skills do not cover it:

- `/ticket-check` lists non-resolved tickets as a frontmatter-only table (no
  body, and no resolved tickets).
- `/ticket-lint` validates.
- `ticket-state.sh status` shows the status and lock state only.

To read a ticket today, the user opens the file or asks Claude ad hoc.

Add a read-only skill, `/ticket-show`, to the `ticket` plugin. It displays
one ticket's content.

### Behaviour

- **Argument resolution.** Same forms as `/grill-with-ticket`:
  - a number (1–4 digits, zero-padded to 4);
  - a path inside `<ticket-dir>`;
  - a partial kebab phrase (globbed against filenames).

  Unlike grill, it searches **both** `<ticket-dir>/` and
  `<ticket-dir>/resolved/`, so resolved tickets can be viewed too.
  - Several matches: list them (number, title, status) and ask which one.
  - No match: say so.
  - Empty argument: list the non-resolved tickets, as `/ticket-check` does,
    and ask which one to show.
- **Output.**
  - A header with the frontmatter: title, type, priority, status, created,
    updated, and the file path (open or resolved).
  - If `## Resolution` contains a `Review-state:` marker, show it in the
    header, since that is where a worktree fix's progress lives.
  - Then the body:
    - **Short tickets** (≤ 200 lines): the full body, verbatim.
    - **Long tickets**: an outline of the `##` / `###` sections with their
      line ranges, plus a 1–3 line summary per top-level section.
    - `--full` prints the whole body regardless of length.
- **Read-only.** `allowed-tools: Read Glob Grep`. It never edits, moves or
  locks anything. If the frontmatter is malformed, it still shows the file
  and notes the problem.

### Also update

- `plugins/ticket/CLAUDE.md`: add the skill to the skills table and the typical
  flow.
- Root `CLAUDE.md` § Commands, `README.md` (command list, plugin line), and
  the ticket plugin's description in `.claude-plugin/marketplace.json` and
  `plugins/ticket/.claude-plugin/plugin.json`: mention `show`.
- Bump the ticket plugin `version`: 0.6.0 → 0.7.0 (a new skill).

### Verification

- The repo checks in `doc/tickets/CLAUDE.md` § Verification.
- Frontmatter sanity of the new `SKILL.md`.
- The skill must stay project-agnostic, per the "Portability Rule" in
  `plugins/ticket/CLAUDE.md`.

## Resolution

Implemented directly in the main tree, at the user's request ("起票して、そのまま
実装を進めて"); there was no triage or worktree fix.

Files:

- New `plugins/ticket/skills/ticket-show/SKILL.md` (`allowed-tools: Read Glob
  Grep`):
  - Argument resolution: number / path / substring phrase / empty, over
    `<ticket-dir>/` **and** `resolved/`, asking when several files match.
  - Header: frontmatter, path, the last `Review-state:` line, and a note on
    malformed frontmatter or a status/location mismatch.
  - Body: verbatim when ≤ 200 lines or `--full`; otherwise an outline of
    `##`/`###` headings with file line ranges (Grep `-n`, fenced code
    ignored) plus 1–3 line faithful summaries per `##` section.
- `plugins/ticket/CLAUDE.md`: a skills-table row and a typical-flow line.
- Root `CLAUDE.md` § Commands and `README.md`: `/ticket-show` added to the
  command lists and the plugin line.
- `plugins/ticket/.claude-plugin/plugin.json`: `version` 0.6.0 → 0.7.0, and
  `show` added to the description. `.claude-plugin/marketplace.json`: `show`
  added to the description.

Verification:

- The repo checks pass (`bash -n`, JSON validity,
  `ticket-state.sh lint --all`: 0 errors, 0 warnings).
- The SKILL.md frontmatter parses (name, description, argument-hint,
  allowed-tools).
- A Sonnet subagent followed the skill literally on three inputs:
  - `15`: a short ticket, printed verbatim with the header.
  - `10`: resolved, 1082 lines. It produced a correct outline with line
    ranges, quoted summaries, and the `Review-state:` line.
  - `refine`: 5 matches across open and resolved tickets, listed with title
    and status, followed by a question.
- The ambiguities it reported were then fixed in SKILL.md:
  - a heading Grep recipe, with fenced code excluded;
  - line ranges defined as file lines, with a `##` range including its
    children;
  - the threshold counting blank lines;
  - phrase matching made explicitly substring;
  - the last `Review-state:` line wins;
  - title and status taken from frontmatter for the disambiguation list;
  - a status/location mismatch is noted.

Not exercised: the `--full`, path, and empty-argument forms (all
straightforward).
