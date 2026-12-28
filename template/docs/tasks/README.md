# Tasks

One file per task, named `NNNN-short-title.md`. Create it with `make task T="Short title"`. Small tasks need no file; the commit message is enough.

```markdown
---
id: 0007
title: Export keeps the column order
status: doing
tier: normal
next: Write the failing test for reordered columns
---

## Request
> The user's words, unedited.

## Approach
Cause with `file:line`, what changes, and what is out of scope.

## Acceptance
- [x] A1 Exported columns follow the on-screen order
- [ ] M1 Open the export in a spreadsheet; the header row reads left to right

## Evidence
| Item | Evidence |
| --- | --- |
| A1 | `make test` at 3f2c1ab: 42 passed, including `test_export_column_order` |
```

| Field | Values |
| --- | --- |
| `status` | `todo`, `doing`, `blocked` (waiting for a person), `review` (built, being checked), `done` |
| `tier` | `small`, `normal`, `high` (see `AGENTS.md`) |
| `next` | The next step, or what a blocked task waits for. This is what the next session reads first |

Other fields, such as `issue: 12`, are allowed.

- **`A` items** are ones the agent proves by running something. **`M` items** need a person to look.
- `make verify` fails when a box is ticked with no evidence row, when an open task has no `next`, or when a `done` task has boxes left. If an item turns out not to apply, remove it and say why under Approach.
- Commit the task file together with the work it describes. `make status` reads every branch.
