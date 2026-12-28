"""Tests for scripts/run_check.py and scripts/check_docs.py."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS  # noqa: E402,F401
from render import render, sh  # noqa: E402
import check_docs  # noqa: E402
import run_check  # noqa: E402
from lib.project_config import parse_config  # noqa: E402

CFG = parse_config({})


class WiringTests(unittest.TestCase):
    def test_empty_lint_and_test_fail_and_say_where_to_look(self):
        for hook in ("lint", "test"):
            problem, fix = run_check.wiring_problem(hook, "", CFG)
            self.assertIn("not wired", problem)
            self.assertIn("mk/project.mk", fix)
            self.assertIn(f"{hook}_not_applicable", fix)
        self.assertIsNone(run_check.wiring_problem("extra", "", CFG))
        self.assertIsNone(run_check.wiring_problem("setup", "", CFG))

    def test_a_reason_excuses_one_check_but_not_both(self):
        one = parse_config({"checks": {"test_not_applicable": "docs only"}})
        self.assertIsNone(run_check.wiring_problem("test", "", one))
        self.assertIsNotNone(run_check.wiring_problem("lint", "", one))
        both = parse_config({"checks": {"test_not_applicable": "x", "lint_not_applicable": "y"}})
        self.assertIsNotNone(run_check.wiring_problem("test", "", both))
        self.assertIsNotNone(run_check.wiring_problem("lint", "", both))
        self.assertIsNotNone(run_check.wiring_problem("lint", "", parse_config({"checks": {"lint_not_applicable": "  "}})))

    def test_commands_that_check_nothing(self):
        for command in ("true", ":", "echo ok", "echo a && true", "exit 0", "printf x; :"):
            self.assertIsNotNone(run_check.wiring_problem("lint", command, CFG), command)
        for command in ("ruff check .", "echo start && ruff check .", "./true-check"):
            self.assertIsNone(run_check.wiring_problem("lint", command, CFG), command)

    def test_runs_without_tests(self):
        empty = (
            "?   \texample.com/x\t[no test files]\n",
            "go: warning: \"./...\" matched no packages\nno packages to test\n",
            "ok  \texample.com/x\t0.1s [no tests to run]\n",
            "\nrunning 0 tests\n\ntest result: ok. 0 passed\n",
            "ℹ tests 0\nℹ pass 0\n",
            "# tests 0\n# pass 0\n",
            "Ran 0 tests in 0.000s\n\nOK\n",
        )
        for output in empty:
            self.assertTrue(run_check.ran_no_tests(output), output)
        real = (
            "?   \tx/a\t[no test files]\nok  \tx/b\t0.1s\n",
            "running 0 tests\n\nrunning 3 tests\n",
            "\x1b[34mℹ tests 4\x1b[39m\nℹ pass 4\n",
            "Ran 7 tests in 0.1s\n\nOK\n",
            "===== 3 passed in 0.10s =====\n",
        )
        for output in real:
            self.assertFalse(run_check.ran_no_tests(output), output)


class VerifyTests(unittest.TestCase):
    def test_verify_follows_the_projects_own_checks(self):
        root = render()
        makefile = root / "mk/project.mk"
        original = makefile.read_text(encoding="utf-8")

        def verify(lint: str, test: str):
            text = original.replace("LINT_CMD =", f"LINT_CMD = {lint}").replace("TEST_CMD =", f"TEST_CMD = {test}")
            makefile.write_text(text, encoding="utf-8")
            return sh(root, "make", "verify", check=False)

        fresh = verify("", "")
        self.assertNotEqual(fresh.returncode, 0)
        self.assertIn("mk/project.mk", fresh.stderr)
        ok = verify("python3 -m compileall -q scripts", "python3 -c \"assert 'a b' == 'a b'; print('1 passed')\"")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("make verify: PASS at", ok.stdout)
        self.assertNotEqual(verify("python3 -m compileall -q scripts", "false").returncode, 0)
        self.assertNotEqual(verify("false", "python3 -c 'print(1)'").returncode, 0)
        self.assertNotEqual(verify("python3 -m compileall -q scripts", "true").returncode, 0)


class DocsTests(unittest.TestCase):
    def test_links(self):
        text = "[a](b.md) ![i](<c d.png>) `[x](no.md)` [w](https://e.com)\n```\n[y](no.md)\n```\n[r]: ref.md\n[p](a_(b).md)\n"
        self.assertEqual([t for _, t in check_docs.links(text)], ["b.md", "c d.png", "https://e.com", "ref.md", "a_(b).md"][:3] + ["ref.md", "a_(b).md"])

    def test_dead_links_fail_verify(self):
        root = render(stack="docs")
        page = root / "docs/page.md"
        page.write_text("[ok](brief.md#goal) [root](/README.md) [mail](mailto:a@b.c) [top](#x)\n", encoding="utf-8")
        self.assertEqual(sh(root, "make", "verify", check=False).returncode, 0)
        page.write_text("[gone](missing.md)\n", encoding="utf-8")
        out = sh(root, "make", "verify", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("docs/page.md:1: no such file: missing.md", out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
