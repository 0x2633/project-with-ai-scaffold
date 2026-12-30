"""Tests for scripts/run_check.py and scripts/check_docs.py."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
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


class PythonProjectTests(unittest.TestCase):
    """What a new Python project does, before and after its first file."""

    def test_no_code_of_its_own_is_not_a_lint_pass(self):
        root = render(stack="python")
        makefile = root / "mk/project.mk"
        text = makefile.read_text(encoding="utf-8")
        makefile.write_text(re.sub(r"(?m)^LINT_CMD.*", "LINT_CMD = python3 -m compileall -q .", text), encoding="utf-8")
        refused = sh(root, "make", "lint", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("no .py file of its own", refused.stderr)
        self.assertIn("WARN  source", sh(root, "python3", "scripts/doctor.py", check=False).stdout)
        (root / ".venv").mkdir()
        (root / ".venv/x.py").write_text("x = 1\n", encoding="utf-8")
        self.assertNotEqual(sh(root, "make", "lint", check=False).returncode, 0, "ignored files do not count")
        (root / "app.py").write_text("x = 1\n", encoding="utf-8")
        self.assertEqual(sh(root, "make", "lint", check=False).returncode, 0)
        self.assertIn("PASS  source", sh(root, "python3", "scripts/doctor.py", check=False).stdout)

    def test_a_missing_manifest_fails_doctor_and_every_command(self):
        for stack, manifest in (("python", "pyproject.toml"), ("node", "package.json"), ("go", "go.mod")):
            root = render(stack=stack)
            if stack == "python":
                (root / manifest).rename(root / "moved.toml")
            out = sh(root, "python3", "scripts/doctor.py", check=False).stdout
            self.assertRegex(out, rf"(?m)^FAIL  wiring\s+{manifest} is missing")
            for target in ("setup", "lint", "test"):
                failed = sh(root, "make", target, check=False)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn(f"{manifest} is missing", failed.stderr)

    @unittest.skipUnless(shutil.which("uv"), "needs uv")
    def test_tools_elsewhere_on_the_computer_are_not_used(self):
        """`uv run ruff` runs any ruff on PATH when the project does not declare one."""
        root = render(stack="python")
        tools = root.parent / "bin"
        tools.mkdir()
        for name in ("ruff", "pytest"):
            (tools / name).write_text("#!/bin/sh\necho 1 passed\n", encoding="utf-8")
            (tools / name).chmod(0o755)
        manifest = root / "pyproject.toml"
        manifest.write_text(manifest.read_text().replace('["pytest", "ruff"]', "[]"), encoding="utf-8")
        (root / "app.py").write_text("x = 1\n", encoding="utf-8")
        path = {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}
        sh(root, "make", "setup", **path)
        self.assertEqual(sh(root, "uv", "run", "ruff", **path).stdout.strip(), "1 passed", "the trap this guards against")
        for target, module in (("lint", "ruff"), ("test", "pytest")):
            out = sh(root, "make", target, check=False, **path)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn(f"No module named {module}", out.stdout)


class OtherLanguageTests(unittest.TestCase):
    """The scaffold cannot know the source files of a language it has no preset for, so it asks."""

    def test_lint_fails_until_it_can_have_seen_the_projects_own_code(self):
        root = render(stack="other")
        makefile = root / "mk/project.mk"
        makefile.write_text(makefile.read_text().replace("LINT_CMD =", "LINT_CMD = python3 -m compileall -q ."), encoding="utf-8")
        settings = root / "project.toml"
        original = settings.read_text(encoding="utf-8")

        def lint_and_doctor(endings: str) -> tuple[int, str, str]:
            settings.write_text(original.replace("source_extensions = []", f"source_extensions = {endings}"), encoding="utf-8")
            lint = sh(root, "make", "lint", check=False)
            return lint.returncode, lint.stderr, sh(root, "python3", "scripts/doctor.py", check=False).stdout

        for unset in ("[]", '[""]'):
            code, error, doctor = lint_and_doctor(unset)
            self.assertNotEqual(code, 0, "only the scaffold's scripts were there to check")
            self.assertIn("source_extensions = [", error)
            self.assertIn("WARN  source", doctor)
        code, error, _ = lint_and_doctor('[".rb"]')
        self.assertNotEqual(code, 0)
        self.assertIn("no .rb file of its own", error)
        (root / "app.rb").write_text("x = 1\n", encoding="utf-8")
        code, error, doctor = lint_and_doctor('[".rb"]')
        self.assertEqual(code, 0, error)
        self.assertIn("PASS  source", doctor)

    def test_a_documentation_project_needs_no_setting(self):
        root = render(stack="docs")
        self.assertEqual(sh(root, "make", "verify", check=False).returncode, 0)
        self.assertIn("PASS  source", sh(root, "python3", "scripts/doctor.py", check=False).stdout)


class VerifyTests(unittest.TestCase):
    def test_verify_follows_the_projects_own_checks(self):
        root = render()
        settings = root / "project.toml"
        settings.write_text(settings.read_text().replace("source_extensions = []", 'source_extensions = [".sh"]'), encoding="utf-8")
        (root / "app.sh").write_text("echo hi\n", encoding="utf-8")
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
