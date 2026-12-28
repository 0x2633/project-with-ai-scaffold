# Module: review

**Problem:** whoever wrote a change is the worst judge of it, and automated checks only find what someone thought to check.
**Turn on when** mistakes are expensive: permissions, payments, deleting data.
**Turn off when** three months of reviews have found nothing that `make verify` missed.

- `spec-review` reads a high-tier task file before any code is written.
- `change-review` reads a finished branch: request, task file, diff, and evidence.

Run each in a fresh context, with the strongest model you have, and do not tell it that the work is probably fine. In Claude Code, use the `spec-reviewer` and `change-reviewer` agents. Elsewhere, start a new session and run the skill.
