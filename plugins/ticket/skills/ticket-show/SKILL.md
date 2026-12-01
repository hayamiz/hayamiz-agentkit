---
name: ticket-show
description: "Show one ticket's content — frontmatter header plus its body (full text for short tickets, a section outline with summaries for long ones). Searches open and resolved tickets. Read-only. Use when the user wants to read or check what a specific ticket says."
argument-hint: "[ticket number, path, or partial subject] [--full]"
allowed-tools: Read Glob Grep
---

# Ticket Show

Display a single ticket from the project's ticket directory — open or
resolved — so the user can read what it says without opening the file. This
skill is read-only: it never edits, moves, or locks anything.

## Instructions

### Step 1: Resolve the ticket directory

1. Read the host repo's root `CLAUDE.md` (if present) for a declaration of the
   ticket directory (`Tickets: <path>`, `Ticket directory: <path>`, or a
   `## Tickets` heading naming a path).
2. If none is declared, default to `doc/tickets/`.
3. Let `<ticket-dir>` denote the resolved path.

If `<ticket-dir>` does not exist, report "No ticket directory found — run
`/ticket-init` to bootstrap one." and stop.

### Step 2: Locate the ticket

Strip a `--full` flag from `$ARGUMENTS` first (remember it), then parse the
rest. Search **both** `<ticket-dir>/NNNN-*.md` and
`<ticket-dir>/resolved/NNNN-*.md`:

- **Number** (1–4 digits, e.g. `12` or `0012`): zero-pad to 4 digits and match
  `NNNN-*.md`.
- **Path**: use it directly if it is a ticket file inside `<ticket-dir>/` or
  `<ticket-dir>/resolved/`; refuse anything else.
- **Partial kebab phrase**: glob `*<phrase>*.md` in both locations (a plain
  substring match on the filename).
- **Empty**: list the non-resolved tickets (number, title, status, priority —
  as `/ticket-check` would) and ask which one to show.

If several files match, list them (number, title, status, open/resolved —
take title and status from each file's frontmatter, e.g. Grep `^(title|status):`)
and ask which one. If none match, say so and suggest `/ticket-check`.

### Step 3: Show the header

Read the file. Print a compact header from its YAML frontmatter:

- `#NNNN — <title>`
- type · priority · status · created · updated
- the file path, and whether it lives in `resolved/`
- if the body contains a `Review-state:` line (a worktree fix's review-gate
  progress, under `## Resolution`), show the **last** one — it is the current
  state

If the frontmatter is missing or malformed, or `status:` disagrees with the
location (`resolved` outside `resolved/`, or the reverse), say so in one line
(suggest `/ticket-lint`) and continue with the body.

### Step 4: Show the body

- **Short ticket** (body ≤ 200 lines, blank lines included) or `--full`
  given: print the body verbatim, without the frontmatter.
- **Long ticket**: do not dump it. Print:
  1. An outline of its `##` and `###` headings, each with its file line range
     (a `##` range runs to the next `##` and includes its `###` children).
     Find headings with Grep `-n` on `^#{2,3} `, ignoring matches inside
     fenced code blocks.
  2. A 1–3 line summary of each top-level (`##`) section, faithful to the
     text; quote decisive lines (e.g. `Mechanical fix: no`) rather than
     paraphrasing them.
  3. A closing hint: re-run with `--full` for the whole text, or ask for a
     specific section.

## Notes

- Read-only: never modify, move, or rewrite a ticket file, even one with
  malformed frontmatter — `/ticket-lint` reports those.
- Show resolved tickets as readily as open ones; only `/ticket-check` limits
  itself to non-resolved tickets.
- Summaries must not add interpretation: when in doubt, quote the ticket.
