"""Tests for gen_checklist.py (sprint) and gen_roadmap.py (github)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import render, sh  # noqa: E402

TASK = """---
id: {id}
title: {title}
status: {status}
tier: normal
next: {next}
issue: {issue}
---

## Request
x

## Approach
x

## Acceptance
- [ ] M1 Look at <it> | twice

## Evidence
"""


def write(root: Path, number: str, title: str, status: str, issue: str = "", next_step: str = "Look") -> None:
    (root / f"docs/tasks/{number}-t.md").write_text(
        TASK.format(id=number, title=title, status=status, next=next_step, issue=issue), encoding="utf-8"
    )


class GeneratedTests(unittest.TestCase):
    def test_checklist_ships_current_and_goes_stale(self):
        root = render(("sprint",), stack="docs")
        self.assertEqual(sh(root, "make", "verify", check=False).returncode, 0)
        write(root, "0001", "Export", "review")
        self.assertIn("stale", sh(root, "make", "verify", check=False).stderr)
        sh(root, "make", "checklist")
        text = (root / "docs/manual_test_checklist.md").read_text(encoding="utf-8")
        self.assertIn("### [0001](tasks/0001-t.md) Export", text)
        self.assertIn("- [ ] M1 Look at <it> | twice", text)
        self.assertEqual(sh(root, "make", "verify", check=False).returncode, 0)

    def test_roadmap_joins_tasks_and_issues(self):
        root = render(("github",), stack="docs", repo="acme/demo")
        write(root, "0001", "Export", "doing", "12")
        write(root, "0002", "Import", "blocked", next_step="Which format?")
        write(root, "0003", "Later", "todo")
        issues = [
            {"number": 12, "title": "Export", "state": "OPEN", "labels": []},
            {"number": 13, "title": "Crash", "state": "OPEN", "labels": [{"name": "priority:P0"}, {"name": "area:core"}]},
            {"number": 14, "title": "Idea", "state": "OPEN", "labels": []},
            {"number": 9, "title": "Old", "state": "CLOSED", "closedAt": "2026-01-02T00:00:00Z", "labels": []},
        ]
        source = root.parent / "issues.json"
        source.write_text(json.dumps(issues), encoding="utf-8")
        cmd = ("python3", "scripts/gen_roadmap.py", "--issues-json", str(source))
        sh(root, *cmd)
        text = (root / "docs/ROADMAP.md").read_text(encoding="utf-8")
        progress, waiting = text.index("## In progress"), text.index("## Waiting for you")
        nxt, done = text.index("## Next"), text.index("## Finished lately")
        self.assertIn("0001 Export ([#12](https://github.com/acme/demo/issues/12))", text[progress:waiting])
        self.assertIn("0002 Import: Which format?", text[waiting:nxt])
        self.assertEqual(text.count("#12]"), 1, "an issue with a task file is listed once")
        self.assertLess(text.index("### P0"), text.index("### Other issues"))
        self.assertIn("0003 Later", text[nxt:done])
        self.assertIn("#9", text[done:])
        self.assertEqual(sh(root, *cmd, "--check").returncode, 0)
        write(root, "0004", "New", "doing")
        self.assertNotEqual(sh(root, *cmd, "--check", check=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
