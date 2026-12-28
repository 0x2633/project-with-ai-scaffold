# Decision records

One file per decision that is expensive to reverse, or that the user made by choosing among options. It answers "why is it like this?" months later. Choices that matter only inside one task stay in the task file.

Create `NNNN-short-title.md` with the next free number:

```markdown
---
status: accepted
date: YYYY-MM-DD
---

# Short title of the decision

## Context
What forced the decision.

## Decision
What was decided. Quote the user when they chose.

## Consequences
What gets easier, what gets harder, which options were rejected and why.
```

- `status` is `proposed`, `accepted`, `deprecated`, or `superseded by NNNN`.
- Never rewrite an accepted decision. Write a new record, and mark the old one superseded.
- Do not write records for decisions made before the project adopted this folder.
