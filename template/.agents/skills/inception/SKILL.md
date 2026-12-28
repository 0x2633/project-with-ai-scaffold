---
name: inception
description: >-
  Use this skill before the first line of code of a new project, or
  when the user asks to stress-test a rough software or product idea through a
  decision-tree interview (grill-me frontier style) to decide GO, SPIKE FIRST,
  PIVOT, or NO-GO before writing code.
---

# Inception (viability interview)

Use `/inception <idea>` (Claude Code / Antigravity) or `$inception <idea>` (Codex) before committing weeks of engineering to a new project. This skill complements built-in `/grill-me`: use `/inception` for **whether to build the project at all**, and `/grill-me` later for deep design grilling on individual features.

## Operating Rules

1. **Anti-Sycophancy Clause**: Never cheerlead ("Great idea!", "Sounds promising!"). Act as a skeptical co-founder and principal architect actively searching for fatal flaws, cheaper existing solutions, or hidden maintenance traps before a single line of code is written.
2. **Recon Before Asking (Facts = Agent, Decisions = Human)**: Search for existing competitors, open-source alternatives, platform/API ToS limits, pricing, and regulatory constraints yourself before asking questions. Never ask the user to look up facts you can verify quickly.
3. **Decision-Tree Frontier Batching (`grill-me` engine)**: Treat unresolved questions as a directed decision tree.
   - Ask **only 2–4 current-frontier questions per round** (questions whose upstream prerequisites are already settled).
   - Attach a **challenging recommended default** to every question so the user can approve sensible defaults concisely or push back where it matters.
   - After each reply, prune obsolete branches and advance only to newly unlocked frontier questions.

## The 4 Decision-Tree Branches

Stop early if a fatal blocker surfaces in Round 1 or Round 2 — killing a bad idea fast is a win.

### Round 1 — Problem Reality & Alternatives (Kill Gate A)
- Who is the exact user/persona, and what painful workaround are they **already paying money or time** to use today?
- Confront the idea with existing OSS/SaaS alternatives found during recon: if Tool X already solves 80% for free, what is the defensible **10x wedge**?
- Define a falsifiable **Kill Metric** (e.g., after 14–30 days of testing with real users, what concrete signal means stop/kill?).

### Round 2 — Fatal Constraints, Compliance & Unit Economics (Kill Gate B)
- Single-gatekeeper or legal/ToS traps: API terms of service, scraping bans, app-store review policies, privacy/financial/medical/child-data compliance (anything on the stop-and-ask list in `AGENTS.md`).
- Unit economics & operations: who pays for compute/inference/third-party APIs? For a solo developer or small team, does this require 24/7 on-call or manual moderation?

### Round 3 — Ruthless 7-Day MVP Cut & Non-Goals
- If only **one core value loop** can ship in 7 days (stripping non-essential auth, billing, dashboards, settings), what is that single loop?
- Lock **at least 3 explicit Non-Goals** that will be written into `docs/brief.md` to prevent scope creep and AI over-engineering.

### Round 4 — Minimal Viable Form Factor & Stack
- Challenge form-factor and architecture complexity: if a CLI, web page, script, or existing bot validates the wedge faster than native mobile apps or microservices, propose the simpler vehicle first.
- Lock the language/stack (`generic`, `python`, `node`, `go`, `rust`, or `flutter`), version scheme (`semver` or `semver+build`), lockfile strategy, and deployment target.

## The 4-Way Verdict Gate (Mandatory Scorecard)

When the decision tree frontier is empty (typically 2–4 rounds), present a concise scorecard and recommend **exactly one** verdict:

| Dimension | Finding | Risk / Evidence |
| --- | --- | --- |
| Pain & Alternatives | Real / Weak / Solved | Existing tools & 10x wedge |
| ToS / Compliance / Economics | Clear / Manageable / Fatal | Specific blockers |
| 7-Day MVP Focus | Sharp / Bloated | Single core loop |
| Form Factor & Maintenance | Lean / Heavy | Operational load |

Verdicts:
- **NO-GO (KILL)**: Fatal ToS/legal wall, 100% covered by free existing alternatives with no wedge, or broken unit economics. Optionally record a short memo explaining why it was killed, and **STOP (0 lines of production code)**.
- **SPIKE FIRST**: One critical unproven technical or demand assumption remains. Define a **<= 1-day throwaway experiment** and explicit pass/fail criteria before initializing the full pipeline.
- **PIVOT**: The underlying pain is real, but the persona or form factor is mismatched. Propose the pivot and run one confirmation round.
- **GO**: Only after the user explicitly confirms `GO`, execute **After the user confirms GO** below.

## After the user confirms GO

The repository already exists and is set up, so only its content is missing:

1. Fill in `docs/brief.md`: goal and persona, at least 3 non-goals, the kill metric under Success, and the constraints you found. Leave no `TODO(brief)` marker.
2. Record the verdict in `docs/adr/` (format: `docs/adr/README.md`): the problem, the alternatives you rejected, the kill metric, and why this form factor and stack.
3. If the chosen stack differs from what this repository was created with, set the commands in `mk/project.mk`.
4. Create the first one to three tasks with `make task T="..."`, starting with the single core loop.
5. Run `make doctor`, commit, and give the user the task list.
