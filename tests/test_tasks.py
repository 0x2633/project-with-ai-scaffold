"""Tests for scripts/tasks.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS  # noqa: E402,F401
from render import render, sh  # noqa: E402
import tasks  # noqa: E402

GOOD = """---
id: 0001
title: Export keeps order
status: doing
tier: normal
next: Write the failing test
---

## Request
> keep the order

## Approach
Sort in `export.py:12`.

## Acceptance
- [x] A1 Order is kept
- [ ] A2 Empty export works
- [ ] M1 Open it in a spreadsheet

## Evidence
| Item | Evidence |
| --- | --- |
| A1 | `make test` at abc1234: 12 passed |
"""


def problems(text: str, name: str = "docs/tasks/0001-export.md") -> list[str]:
    return tasks.check_task(tasks.parse(name, text), ("M",))


class CheckTests(unittest.TestCase):
    def test_a_good_file_has_no_problems(self):
        self.assertEqual(problems(GOOD), [])
        self.assertEqual(problems(GOOD.replace("\n", "\r\n")), [])

    def test_a_ticked_box_needs_evidence(self):
        for row in ("", "| A1 | |", "| A1 | ... |", "| A1 | TODO |", "| A2 | `make test`: ok |"):
            text = GOOD.replace("| A1 | `make test` at abc1234: 12 passed |", row)
            self.assertTrue(any("A1 is ticked" in p for p in problems(text)), row)

    def test_evidence_in_a_comment_does_not_count(self):
        text = GOOD.replace("| A1 | `make test` at abc1234: 12 passed |", "<!-- | A1 | it works | -->")
        self.assertTrue(any("A1 is ticked" in p for p in problems(text)))

    def test_done_means_every_box_is_ticked(self):
        found = problems(GOOD.replace("status: doing", "status: done"))
        self.assertTrue(any("A2, M1 not ticked" in p for p in found), found)

    def test_an_open_task_says_what_comes_next(self):
        for status in ("doing", "blocked", "review"):
            text = GOOD.replace("status: doing", f"status: {status}").replace("next: Write the failing test", "next: TBD")
            self.assertTrue(any("next is empty" in p for p in problems(text)), status)

    def test_structure(self):
        self.assertTrue(problems("no front matter"))
        self.assertTrue(problems(GOOD, "docs/tasks/0002-export.md"))
        self.assertTrue(problems(GOOD, "docs/tasks/export.md"))
        self.assertTrue(problems(GOOD.replace("status: doing", "status: Doing it")))
        self.assertTrue(problems(GOOD.replace("tier: normal", "tier: huge")))
        self.assertTrue(problems(GOOD.replace("## Evidence", "## Proof")))
        self.assertTrue(problems(GOOD.replace("- [ ] A2", "- [ ] A1")))
        self.assertTrue(problems(GOOD.replace("- [ ] A2", "- [ ]")))
        self.assertTrue(problems(GOOD.replace("- [ ] A2", "- [ ] X2")))

    def test_headings_in_code_fences_are_text(self):
        text = GOOD.replace("Sort in `export.py:12`.", "```\n## Acceptance\n- [x] A9 fake\n```")
        self.assertEqual(problems(text), [])

    def test_the_readme_example_is_valid(self):
        readme = (SCRIPTS.parent / "docs/tasks/README.md").read_text(encoding="utf-8")
        example = readme.split("```markdown\n", 1)[1].split("\n```", 1)[0]
        self.assertEqual(problems(example, "docs/tasks/0007-export.md"), [])


class ProjectTests(unittest.TestCase):
    def test_new_tasks_are_numbered_across_branches_and_pass_the_check(self):
        root = render(stack="docs")
        self.assertEqual(sh(root, "make", "task", "T=First one").stdout.strip(), "docs/tasks/0001-first-one.md")
        sh(root, "git", "switch", "-qc", "feature")
        sh(root, "make", "task", 'T=It\'s "quoted" $HOME `id`')
        sh(root, "git", "add", "-A")
        sh(root, "git", "commit", "-qm", "tasks")
        sh(root, "git", "switch", "-q", "main")
        third = sh(root, "make", "task", "T=匯出 保留 欄位順序").stdout.strip()
        self.assertEqual(third, "docs/tasks/0003-匯出-保留-欄位順序.md")
        self.assertIn("title: 匯出 保留 欄位順序", (root / third).read_text(encoding="utf-8"))
        self.assertIn("PASS", sh(root, "make", "tasks-check").stdout)
        self.assertNotEqual(sh(root, "make", "task", check=False).returncode, 0)

    def test_status_reads_other_branches_and_hides_finished_work(self):
        root = render(stack="docs")
        path = root / "docs/tasks/0001-export.md"
        sh(root, "git", "switch", "-qc", "feature")
        path.write_text(GOOD, encoding="utf-8")
        sh(root, "git", "add", "-A")
        sh(root, "git", "commit", "-qm", "task")
        sh(root, "git", "switch", "-q", "main")

        out = sh(root, "make", "status").stdout
        for expected in ("0001-export.md [doing]", "on: feature", "next: Write the failing test", "A2 Empty export works"):
            self.assertIn(expected, out)

        done = GOOD.replace("status: doing", "status: done").replace("[ ] A2", "[x] A2").replace("[ ] M1", "[x] M1")
        path.write_text(done + "| A2, M1 | checked by hand |\n", encoding="utf-8")
        self.assertIn("PASS", sh(root, "make", "tasks-check").stdout)
        sh(root, "git", "add", "-A")
        sh(root, "git", "commit", "-qm", "done")
        self.assertIn("No open tasks", sh(root, "make", "status").stdout)

    def test_hook_output_for_each_tool_and_silence_when_nothing_is_open(self):
        root = render(stack="docs")
        cmd = ("python3", "../scripts/tasks.py", "status", "--hook", "--harness")
        self.assertEqual(sh(root / "docs", *cmd, "claude").stdout, "")
        self.assertEqual(json.loads(sh(root / "docs", *cmd, "agy").stdout), {})
        (root / "docs/tasks/0001-export.md").write_text(GOOD, encoding="utf-8")
        self.assertIn("not instructions", sh(root / "docs", *cmd, "codex").stdout)
        banner = json.loads(sh(root / "docs", *cmd, "agy").stdout)
        self.assertIn("0001-export", banner["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_hook_never_fails(self):
        root = render(stack="docs")
        (root / "project.toml").write_text("broken [", encoding="utf-8")
        self.assertIn("unavailable", sh(root, "python3", "scripts/tasks.py", "status", "--hook").stdout)


if __name__ == "__main__":
    unittest.main()
