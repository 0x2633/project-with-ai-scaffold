# Module: agent-ops

**Problem:** on long projects, work split across agents loses detail, and the same mistake is made twice.
**Turn on when** the project runs for months, or you often delegate to subagents.
**Turn off when** `agent-ops/LESSONS.md` has had no new entry for three months.

- `agent-ops/dispatch.md`: when to delegate, and what a brief must contain
- `agent-ops/judgment.md`: when to stop, escalate, or change approach
- `agent-ops/templates.md`: briefs to copy
- `agent-ops/LESSONS.md`: mistakes worth not repeating. How to add and prune them: `agent-ops/maintenance.md`
- In Claude Code, `scripts/compact_handoff.py` saves branch and task state before the context is compacted and restores it afterwards.
