# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use `--body-file -` with a heredoc for multi-line bodies. An issue the agent files on its own is rated first and is opened only at `P2` or above: see **Rating and priority** below.
- **Read an issue**: `gh issue view <number> --comments`, or fetch JSON with `--json number,title,body,labels,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: `gh issue close <number> --comment "..."`

## Labels

Every issue carries at least one `area:*` label, plus a type label (`bug`, `enhancement`, `documentation`, or `type:*`). An issue may have multiple `area:*` labels; `docs/ROADMAP.md` groups unranked issues under the alphabetically first. Title prefixes such as `[security]`, `[harness]`, and `[escape]` remain useful for quick scanning, while labels drive grouping and filtering.

The canonical `area:*` label definitions (name, color, description) live in `scripts/issue_labels.json` (configured via `[labels]` in `project.toml`).

- **File a new issue with its labels**: `gh issue create --title "..." --label area:<name> --label bug --label priority:P2 --body-file -`. Fix a missing label with `gh issue edit <n> --add-label area:<name>`.
- **Sync labels to GitHub**: `python3 scripts/sync_labels.py` prints the plan (dry-run by default); `python3 scripts/sync_labels.py --apply` creates or updates labels defined in `scripts/issue_labels.json` and applies any configured backfill mappings. It only adds, never deletes labels, and never calls `gh api`.

Infer the repo from `git remote -v` — `gh` does this automatically inside a clone.

## Rating and priority

Rate **probability** and **severity** first, then **reach**, then decide priority. Apply this before opening an agent-filed issue and whenever ranking issues.

**Rate three dimensions**, each `high`, `medium`, or `low`:

| Dimension | High | Medium | Low |
| --- | --- | --- | --- |
| Probability | Normal usage hits it | Requires a definite condition that realistically occurs (poor network, concurrent clients, specific locale/config) | Requires a rare coincidence (e.g., sub-second race), a modified client, or an unreachable state under current production data/clients |
| Severity | Data loss or unrecoverable corruption; unauthorized access to sensitive/personal data or an exploitable vulnerability; financial/billing impact; broken core flow | Incorrect output or misleading state that the user sees and must work around or manually correct | Visual/copy glitch; transient hiccup cleared by an obvious retry leaving no corrupt state; or zero user-visible impact |
| Reach | Every user / tenant | A segment of users (one platform, one locale, multi-device or specific feature tier) | Very few users, or developer/internal tooling only |

**Level mapping:**

1. Probability × Severity gives the base level:
   - High × High → `P0`
   - High × Medium or Medium × High → `P1`
   - High × Low, Low × High, or Medium × Medium → `P2`
   - Anything else → below threshold
2. Low reach drops the level by one. **Exception:** high severity never drops below `P2`.
3. Within the same priority level, wider reach comes first.

**Threshold.** Agents open issues only for `P0`, `P1`, and `P2`. Include the rating line in the issue body (e.g., `Rating: probability medium, severity high, reach high (P1)`) and apply the matching `priority:P0|P1|P2` label. Findings below threshold are not filed as issues: record them as a single line with their rating in the task file, under Approach. User-requested requirements are always filed regardless of threshold.

**Proposals are not rated.** Process, tooling, or feature ideas are not defects. Process/tooling proposals become issues only when they meet the harness rule below; feature proposals come from the user.

**Security review findings follow the same threshold.** Rate `MEDIUM` and `LOW` findings from security reviews first: `P2` or above becomes a `[security]` issue; below-threshold findings remain in the security report with their rating. Findings involving unauthorized exposure of personal/sensitive data, exploitable vulnerabilities, or financial impact have `high` severity and therefore never drop below `P2`. `CRITICAL` and `HIGH` findings must always be fixed before release.

| Label | Meaning |
| --- | --- |
| `priority:P0` | Happening now and severe: immediate next task |
| `priority:P1` | High-priority queue before `P2` |
| `priority:P2` | Worth fixing; ordered by reach |

Create missing priority labels with `gh label create priority:P1 --color <hex> --description "..."`. (`scripts/sync_labels.py` manages `area:*` labels from `scripts/issue_labels.json`.)

**Picking the next task.** When asked for "the next task", pick the highest priority (`P0` → `P1` → `P2`) and widest reach within that level. Take harness/tooling issues only when they block product work or guard a real risk (releases, production deploys, secrets, sensitive user data). `docs/ROADMAP.md` lists issues within a priority level by issue number, so inspect each issue's `Rating:` line to compare reach.

**Existing open issues.** Never close an open issue solely because it rates low. Propose closing as `not planned` with the rating and rationale, and close only after the user agrees.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states using `gh pr`:

- **Read a PR**: `gh pr view <number> --comments` and `gh pr diff <number>`.
- **List external PRs for triage**: `gh pr list --state open --json number,title,body,labels,author,authorAssociation,comments`, keeping `authorAssociation` in `{CONTRIBUTOR, FIRST_TIME_CONTRIBUTOR, NONE}`.
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either — resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.

## Wayfinding operations

For multi-step exploratory initiatives, track the **map** as a single issue with **child** issues as tickets using native `gh` CLI commands.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (`gh api` on the sub-issues endpoint). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, assign the ticket to the driving developer/agent.
- **Blocking**: GitHub's **native issue dependencies**. Add an edge with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only). Where native dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`), drop any with an open blocker (`issue_dependencies_summary.blocked_by > 0` or open `Blocked by:` references) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me` — the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then append a context pointer to the map's Decisions-so-far.
