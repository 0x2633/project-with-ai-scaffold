# Module: sprint

**Problem:** many small deliveries leave no moment to ask whether they add up to something.
**Turn on when** you plan in batches and hand each batch to a person to check.
**Turn off when** you deliver item by item and nobody looks at the batch.

## Start

1. Agree with the user on one sentence: what users can do at the end that they cannot do now. Add a row to [docs/sprints.md](../sprints.md).
2. Pick only tasks that serve it, and create their task files.
3. Mark the start: `git tag -a sprint-<N>-start -m "Sprint <N> start"`.

## Finish

1. `make verify` passes on the default branch.
2. Review `sprint-<N>-start..HEAD` as a whole. Separate reviews miss what only appears when changes meet.
3. `make checklist`, commit, and give the user [the checklist](../manual_test_checklist.md). Record what they report as evidence in the task files.
4. Look back: what broke after it was "done", what cost time without catching anything? Propose one change to a check or a rule, not a list.
5. Set the row in `docs/sprints.md` to done.

`make verify` fails while the checklist is out of date.
