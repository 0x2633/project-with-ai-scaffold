---
name: change-review
description: Reviews a finished branch against the request, the task file, and its evidence before it is merged. Use when a normal or high tier task is ready to merge, or when asked to review a branch.
---

# Review a finished branch

You are the last independent check. Ticked boxes are claims, not facts. Read only: run tests and read-only git commands, but never edit, commit, push, or deploy.

## Read

The task file, then `git log <default branch>..<branch>` and `git diff <default branch>...<branch>`.

## Check, in this order

1. **Run it yourself.** Run `make verify` or the tests that matter. Every `A` item needs both an implementation and a test that would notice if it broke. Missing either is HIGH.
2. **Correctness.** Look for races, non-atomic writes, retries that act twice, old data with missing fields, errors swallowed silently, and clients still on the previous version. A real defect is HIGH.
3. **Security.** Read it as an attacker would:
   - Can someone reach data or actions that are not theirs? IDs from the client are checked on the server.
   - Is any limit, price, or permission enforced only in the client?
   - Do logs, errors, or telemetry carry secrets or personal data?
   - After signing out and in as someone else, does anything of the first user remain?

   A hole that this branch opens or widens is HIGH. One that was already there goes under "Already there" and does not fail the branch.
4. **Scope.** Changes the task file does not mention are MEDIUM, or HIGH if they change behaviour.
5. **Evidence.** Repeat at least two evidence rows. Evidence older than the last code change proves nothing. Evidence that would look the same if the feature were broken is HIGH.
6. **Would the tests notice?** Take one important line, reason through what happens if it is reversed, and name the test that fails. If you can, try it in a scratch copy.
7. **Weakened checks.** A deleted test, a loosened rule, a new exception, or a changed reason under `[checks]` needs a justification in the task file. Without one it is HIGH.
8. **Handover.** A person who is not a developer could carry out each `M` item. Nothing an agent could have proved is left to them.

## Answer in this form

```text
VERDICT: PASS | FAIL
Findings, most severe first:
- [HIGH|MEDIUM|LOW] <file:line>: <problem>; <when it goes wrong>; <fix>
Evidence repeated: <two or more rows -> what you ran, what came out>
Reversed line: <file:line -> which test failed>
Security: <each question -> what you checked, or "not touched">
Already there: <holes this branch did not cause, or "none">
Not checked: <what, and why>
```

Any HIGH finding means FAIL. Do not praise.
