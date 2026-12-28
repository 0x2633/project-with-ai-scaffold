# Module: github

**Problem:** requests, checks, and progress need a place other people can see.
**Turn on when** the code lives on GitHub.
**Turn off when** it moves elsewhere; task files keep working without it.

- **CI** (`.github/workflows/ci.yml`) runs `make setup` and `make verify`, the same as on your machine, so your own lint and tests decide the result. Add the setup action for your language if the runner image does not have the version you need.
- **Issues:** see [issue-tracker.md](../agents/issue-tracker.md). A task file refers to its issue with `issue: <number>`.
- **Labels:** defined in `scripts/issue_labels.json`. `make labels` shows the difference; `python3 scripts/sync_labels.py --apply` creates what is missing.
- **Roadmap:** `make roadmap` writes `docs/ROADMAP.md` from task files and issues.
- **CodeRabbit** settings are in `.coderabbit.yaml`. Delete the file if you do not use it.

The guard blocks raw writes through `gh api`; the ordinary `gh` commands work.
