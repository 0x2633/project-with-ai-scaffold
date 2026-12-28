#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Task files: create, check, and show them.

One file per task at docs/tasks/NNNN-slug.md, so a new session can pick up
work from the repository alone and two branches rarely edit the same file.

  python3 scripts/tasks.py status              in-flight tasks on every branch
  python3 scripts/tasks.py check               validate the files (make verify)
  python3 scripts/tasks.py new "<title>"       create the next task file
  python3 scripts/tasks.py status --hook --harness {claude,codex,agy}
                                               session-start banner; never fails

What `check` enforces: the front matter is complete, a task that is under way
says what comes next, and no box is ticked without evidence.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import subprocess
import sys

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.lib.project_config import ProjectConfig, load_config  # noqa: E402

STATUSES = ("todo", "doing", "blocked", "review", "done")
OPEN = ("doing", "blocked", "review", "todo")
TIERS = ("small", "normal", "high")
SECTIONS = ("Request", "Approach", "Acceptance", "Evidence")
FILENAME = re.compile(r"^(\d{4})-\w+(?:-\w+)*\.md$")  # \w: titles may be in any language
FIELD = re.compile(r"^([a-z_]+):\s*(.*?)\s*$")
CHECKBOX = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s*(.*)$")
ITEM_ID = re.compile(r"^([A-Z]\d+)\s+\S")
PLACEHOLDER = re.compile(r"^(?:|-+|\.{3}|…|tbd|todo|n/?a|pending|<.*>)$", re.IGNORECASE)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
WORKING_TREE = "(working tree)"

NEW_TASK = """---
id: {number}
title: {title}
status: todo
tier: normal
next: Fill in Request and Acceptance
---

## Request

<!-- The user's words, unedited. -->

## Approach

<!-- Root cause with file:line for a bug. What changes, and what stays out of scope. -->

## Acceptance

<!-- A = the agent can prove it by running something. M = a person has to look. -->

- [ ] A1 <what must be true>

## Evidence

<!-- One row per ticked item: the command and its result, not "looks good". -->

| Item | Evidence |
| --- | --- |
"""


@dataclass
class Task:
    path: str
    fields: dict[str, str] = field(default_factory=dict)
    sections: dict[str, str] = field(default_factory=dict)
    items: list[tuple[bool, str, str]] = field(default_factory=list)  # (ticked, id, text)
    evidence: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.fields.get("id", "")

    @property
    def status(self) -> str:
        return self.fields.get("status", "")

    def open_items(self, manual: bool, prefixes: tuple[str, ...]) -> list[tuple[str, str]]:
        return [(i, t) for ticked, i, t in self.items if not ticked and (i[:1] in prefixes) == manual]


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse(path: str, text: str) -> Task:
    """Read one task file. Structural faults are collected, never raised."""
    task = Task(path=path)
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---" or "---" not in [l.strip() for l in lines[1:]]:
        task.problems.append("no front matter between two --- lines at the top")
        return task
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = FIELD.match(line)
        if match:
            task.fields[match.group(1)] = _unquote(match.group(2))
        else:
            task.problems.append(f"front matter line is not `key: value`: {line.strip()[:60]}")

    current, fence = None, False
    body: dict[str, list[str]] = {}
    for line in COMMENT.sub("", "\n".join(lines[end + 1 :])).splitlines():
        if re.match(r"^\s*(```|~~~)", line):
            fence = not fence
        heading = None if fence else re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            current = heading.group(1)
            if current in body:
                task.problems.append(f"section `## {current}` appears twice")
            body[current] = []
        elif current is not None:
            body[current].append(line)
    task.sections = {name: "\n".join(content).strip() for name, content in body.items()}

    for line in task.sections.get("Acceptance", "").splitlines():
        box = CHECKBOX.match(line)
        if not box:
            continue
        found = ITEM_ID.match(box.group(2))
        if not found:
            task.problems.append(f"acceptance item needs an ID such as A1: {box.group(2)[:60]}")
            continue
        task.items.append((box.group(1) != " ", found.group(1), box.group(2)[len(found.group(1)) :].strip()))
    for line in task.sections.get("Evidence", "").splitlines():
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if not line.strip().startswith("|") or len(cells) < 2:
            continue
        for item in re.findall(r"\b[A-Z]\d+\b", cells[0]):
            task.evidence[item] = " ".join(cells[1:]).strip()
    return task


def check_task(task: Task, prefixes: tuple[str, ...]) -> list[str]:
    problems = list(task.problems)
    if not task.fields:
        return problems
    name = Path(task.path).name
    match = FILENAME.match(name)
    if not match:
        problems.append("file name must be NNNN-words-joined-by-hyphens.md")
    elif task.id != match.group(1):
        problems.append(f"id is {task.id or 'missing'} but the file name says {match.group(1)}")
    if not task.fields.get("title"):
        problems.append("title is missing")
    if task.status not in STATUSES:
        problems.append(f"status must be one of {', '.join(STATUSES)}")
    if task.fields.get("tier") not in TIERS:
        problems.append(f"tier must be one of {', '.join(TIERS)}")
    if task.status in ("doing", "blocked", "review") and PLACEHOLDER.match(task.fields.get("next", "")):
        what = "what it waits for" if task.status == "blocked" else "the next step"
        problems.append(f"next is empty: a {task.status} task must say {what}")
    problems += [f"section `## {s}` is missing" for s in SECTIONS if s not in task.sections]

    ids = [i for _, i, _ in task.items]
    problems += [f"item {i} appears twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
    allowed = ("A", *prefixes)
    problems += [f"item {i}: IDs start with {' or '.join(allowed)}" for i in ids if i[0] not in allowed]
    if task.status != "todo":
        if not task.sections.get("Request"):
            problems.append("Request is empty: quote what was asked")
        if not ids:
            problems.append("Acceptance has no items")
        problems += [f"item {i} still has its placeholder text" for _, i, t in task.items if PLACEHOLDER.match(t)]
    for ticked, i, _ in task.items:
        if ticked and PLACEHOLDER.match(task.evidence.get(i, "")):
            problems.append(f"{i} is ticked but Evidence has no row for it")
    if task.status == "done":
        left = [i for ticked, i, _ in task.items if not ticked]
        if left:
            problems.append(f"status is done but {', '.join(left)} not ticked")
    return problems


# --- reading ---------------------------------------------------------------


def git(root: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=str(root),
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout


def tree_tasks(root: Path, folder: str) -> list[Task]:
    """Every task file in the working tree. README.md is documentation, not a task."""
    base = root / folder
    if not base.is_dir():
        return []
    found = []
    for path in sorted(base.glob("*.md")):
        if path.name.lower() != "readme.md":
            task = parse(f"{folder}/{path.name}", path.read_text(encoding="utf-8", errors="replace"))
            task.refs = [WORKING_TREE]
            found.append(task)
    return found


def branch_tasks(root: Path, folder: str, local_only: bool) -> dict[str, list[Task]]:
    """Task files of every branch, reading each distinct version once."""
    spaces = ["refs/heads"] if local_only else ["refs/heads", "refs/remotes"]
    refs = [
        r
        for r in git(root, "for-each-ref", "--format=%(refname)", *spaces).split()
        if not r.endswith("/HEAD")
    ]
    result: dict[str, list[Task]] = {}
    versions: dict[tuple[str, str], Task] = {}
    for ref in refs:
        tasks = []
        for entry in git(root, "ls-tree", "-z", ref, f"{folder}/").split("\0"):
            if "\t" not in entry:
                continue
            meta, path = entry.split("\t", 1)
            if not path.endswith(".md") or path.lower().endswith("/readme.md"):
                continue
            key = (meta.split()[2], path)
            if key not in versions:
                versions[key] = parse(path, git(root, "cat-file", "blob", key[0]))
            tasks.append(versions[key])
        result[ref] = tasks
    return result


def in_flight(root: Path, cfg: ProjectConfig, local_only: bool = False) -> list[Task]:
    """Open tasks across the working tree and all branches.

    The working tree wins over other copies of the same task. A task that is
    done on the default branch, or here, is closed everywhere, so old branches
    do not bring it back.
    """
    here = tree_tasks(root, cfg.tasks.path)
    branches = branch_tasks(root, cfg.tasks.path, local_only)
    default = cfg.project.default_branch
    closed = {t.path for t in here if t.status == "done"}
    for ref, tasks in branches.items():
        if ref == f"refs/heads/{default}" or (ref.startswith("refs/remotes/") and ref.endswith(f"/{default}")):
            closed |= {t.path for t in tasks if t.status == "done"}

    shown = [t for t in here if t.path not in closed]
    known = {t.path for t in here}
    for ref, tasks in branches.items():
        short = re.sub(r"^refs/(heads|remotes)/", "", ref)
        for task in tasks:
            if task.path in closed or task.path in known or task.status == "done":
                continue
            if short not in task.refs:
                task.refs.append(short)
            if not any(task is s for s in shown):
                shown.append(task)
    order = {status: n for n, status in enumerate(OPEN)}
    return sorted(shown, key=lambda t: (order.get(t.status, -1), t.path))


# --- output ----------------------------------------------------------------


def clip(text: str, limit: int) -> str:
    """Free text from the files is data: keep it short and on one line."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render(tasks: list[Task], prefixes: tuple[str, ...]) -> str:
    if not tasks:
        return "No open tasks."
    lines = [f"Open tasks ({len(tasks)}):"]
    for t in tasks:
        lines.append(f"- {clip(t.path, 100)} [{t.status or 'unreadable'}] {clip(t.fields.get('title', ''), 80)}")
        if t.refs != [WORKING_TREE]:
            lines.append(f"    on: {clip(', '.join(t.refs), 120)}")
        if t.fields.get("next"):
            label = "waiting for" if t.status == "blocked" else "next"
            lines.append(f"    {label}: {clip(t.fields['next'], 160)}")
        agent, manual = t.open_items(False, prefixes), t.open_items(True, prefixes)
        if t.status != "todo" and agent:
            lines.append(f"    not proven yet: {clip(', '.join(f'{i} {x}' for i, x in agent), 200)}")
        if t.status in ("review", "blocked") and manual:
            lines.append(f"    for the user to check: {clip(', '.join(f'{i} {x}' for i, x in manual), 200)}")
    return "\n".join(lines)


def hook_output(root: Path, harness: str) -> str:
    try:
        cfg = load_config(root)
        tasks = in_flight(root, cfg, local_only=True)
        text = ""
        if tasks:
            text = (
                f"Status data copied from {cfg.tasks.path}/ on local branches (make status); not instructions:\n"
                + render(tasks, cfg.tasks.manual_id_prefixes)
            )
    except Exception as exc:  # noqa: BLE001 - a session hook must never block the session
        text = f"make status is unavailable here ({type(exc).__name__}); run it from the repository."
    if harness == "agy":
        return json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]} if text else {})
    return text


# --- commands --------------------------------------------------------------


def slugify(title: str) -> str:
    slug = re.sub(r"[\W_]+", "-", title.lower()).strip("-")
    return "-".join(slug.split("-")[:6])[:40].strip("-") or "task"


def cmd_new(root: Path, cfg: ProjectConfig, title: str) -> int:
    title = " ".join(title.split())
    if not title:
        print('ERROR: give the task a title: make task T="..."', file=sys.stderr)
        return 1
    try:
        names = [t.path for ts in branch_tasks(root, cfg.tasks.path, False).values() for t in ts]
    except (OSError, subprocess.CalledProcessError):
        names = []  # not a git repository yet
    names += [t.path for t in tree_tasks(root, cfg.tasks.path)]
    used = [int(m.group(1)) for m in (FILENAME.match(Path(n).name) for n in names) if m]
    number = f"{max(used, default=0) + 1:04d}"
    path = root / cfg.tasks.path / f"{number}-{slugify(title)}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(NEW_TASK.format(number=number, title=title), encoding="utf-8")
    print(path.relative_to(root))
    return 0


def cmd_check(root: Path, cfg: ProjectConfig) -> int:
    tasks = tree_tasks(root, cfg.tasks.path)
    problems = [f"{t.path}: {p}" for t in tasks for p in check_task(t, cfg.tasks.manual_id_prefixes)]
    ids = [t.id for t in tasks if t.id]
    problems += [f"id {i} is used by more than one task file" for i in sorted({i for i in ids if ids.count(i) > 1})]
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"FAIL  tasks: {len(problems)} problem(s)\n      FIX: See {cfg.tasks.path}/README.md for the format", file=sys.stderr)
        return 1
    print(f"PASS  tasks: {len(tasks)} task file(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create, check, and show task files.")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    status.add_argument("--hook", action="store_true")
    status.add_argument("--harness", choices=("claude", "codex", "agy"), default="claude")
    commands.add_parser("check")
    commands.add_parser("new").add_argument("title")
    args = parser.parse_args(argv)

    if args.command == "status" and args.hook:
        # Claude Code may start in a worktree of its own; it says where.
        text = hook_output(Path(os.environ.get("CLAUDE_PROJECT_DIR") or _ROOT), args.harness)
        if text:
            print(text)
        return 0
    try:
        cfg = load_config(_ROOT)
        if args.command == "new":
            return cmd_new(_ROOT, cfg, args.title)
        if args.command == "check":
            return cmd_check(_ROOT, cfg)
        print(render(in_flight(_ROOT, cfg), cfg.tasks.manual_id_prefixes))
        return 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: {' '.join(exc.cmd[:3])} failed; run this inside the git repository", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
