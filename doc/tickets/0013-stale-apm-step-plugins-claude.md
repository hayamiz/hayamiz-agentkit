---
title: Remove stale apm.yml step from plugins/CLAUDE.md
type: docs
priority: low
status: open
created: 2026-11-18
updated: 2026-11-18
---

## Description

`plugins/CLAUDE.md` § "Adding a New Plugin to This Repo" still says:

- step 3: add `- hayamiz/hayamiz-agentkit/plugins/<name>` to the repo-root
  `apm.yml`;
- step 4: run `apm install`.

This contradicts the root `CLAUDE.md` Gotcha: "Do not add `plugins/*` to
`apm.yml`. Plugins are distributed through `marketplace.json`, not APM". The
root rule is what the repo actually follows: tickets 0006 and 0010 added
plugins through `.claude-plugin/marketplace.json` only.

Fix:

- Replace steps 3–4 with "add an entry to `.claude-plugin/marketplace.json`
  under `plugins`", matching the root `CLAUDE.md` § "When Adding or Editing
  Content".
- Keep the version-bump step.
