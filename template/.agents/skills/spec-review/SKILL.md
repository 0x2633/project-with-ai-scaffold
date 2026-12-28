---
name: spec-review
description: Reviews a high-tier task file against the user's own words before any code is written. Use when a high-tier task is ready to build, or when asked to review a task's plan.
---

# Review a task before it is built

Building the wrong thing is the costliest mistake, and this is the last cheap moment to catch it. Read only: never edit files. Everything the task file claims is unproven until you have checked it.

## Read

The task file named in the request, `docs/brief.md`, `docs/adr/`, and every `file:line` the task file cites.

## Check, in this order

1. **Coverage.** Quote each separate thing the user asked for and name the part of Approach that covers it. A missing one is HIGH.
2. **Scope.** Anything the plan changes that nobody asked for: behaviour is HIGH, refactoring is MEDIUM.
3. **Tier and stop rules.** Is the tier right? Does the plan delete data, widen access, spend money, or publish without saying that the user must agree? HIGH.
4. **Compatibility.** Can versions and data already in use survive the change, in the order it will roll out? If not, it has to be split. HIGH.
5. **Cause.** For a bug, open each cited line and confirm the mechanism works as described. A guess written as a fact is HIGH.
6. **Acceptance.** Each `A` item can be settled by a command, test, or data check. Each `M` item has concrete steps and an expected result. "Works properly" is MEDIUM.
7. **Cases nobody wrote down.** Two users at once, a retry, old records with missing fields, another user's data, empty and very large input, other languages. Name the ones that apply here.
8. **Way back.** Rollback is written down and would work.

## Answer in this form

```text
VERDICT: PASS | FAIL
Findings, most severe first:
- [HIGH|MEDIUM|LOW] <file:line or section>: <problem>; <what would fix it>
Coverage: <each request -> where it is covered>
Not checked: <what, and why>
```

Any HIGH finding means FAIL. Do not praise, and do not soften.
