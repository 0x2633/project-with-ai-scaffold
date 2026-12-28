"""Tests for scripts/doctor.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import doctor  # noqa: E402
from lib.project_config import DoctorTool  # noqa: E402


def _fake_runner(responses: dict[tuple[str, ...], tuple[int, str]]):
    def run(cmd, timeout, env=None):
        key = tuple(cmd)
        if key not in responses:
            raise FileNotFoundError(cmd[0])
        return responses[key]

    return run


class DoctorTests(unittest.TestCase):
    def test_version_helpers(self):
        self.assertEqual(doctor.version_tuple("gitleaks version 8.30.1"), (8, 30, 1))
        self.assertTrue(doctor.satisfies((8, 30, 1), ">=8.30.0"))
        self.assertFalse(doctor.satisfies((8, 29, 0), ">=8.30.0"))
        self.assertTrue(doctor.satisfies((3, 12, 1), "^3.11.0"))
        self.assertFalse(doctor.satisfies((4, 0, 0), "^3.11.0"))
        self.assertEqual(doctor.semgrep_version("Update available\n1.157.0\n"), (1, 157, 0))

    def test_gh_warns_without_repo_and_fails_with_repo(self):
        run = _fake_runner({("gh", "auth", "status"): (1, "not logged in")})
        self.assertEqual(doctor.check_gh(run, "").status, "WARN")
        self.assertEqual(doctor.check_gh(run, "acme/demo").status, "FAIL")

    def test_declared_tool_check(self):
        tool = DoctorTool(
            name="node",
            cmd=("node", "--version"),
            version_regex=r"v?(\d+\.\d+\.\d+)",
            min_version="22.0.0",
            required=True,
            fix="Install Node 22+",
        )
        ok_run = _fake_runner({("node", "--version"): (0, "v22.5.1\n")})
        self.assertEqual(doctor.check_declared_tool(ok_run, tool).status, "PASS")
        old_run = _fake_runner({("node", "--version"): (0, "v20.1.0\n")})
        self.assertEqual(doctor.check_declared_tool(old_run, tool).status, "FAIL")
        opt_tool = DoctorTool(
            name="opt",
            cmd=("opt", "--version"),
            required=False,
            fix="optional",
        )
        self.assertEqual(doctor.check_declared_tool(old_run, opt_tool).status, "WARN")

    def test_security_pins_on_template(self):
        root = TEMPLATE
        pins = doctor.security_pins(root)
        self.assertIn("gitleaks", pins)
        self.assertIn("osv-scanner", pins)
        self.assertIn("semgrep", pins)

    def test_install_hints_fit_the_system(self):
        self.assertIn("brew install gitleaks", doctor.install_hint("gitleaks", "gitleaks/gitleaks", ">=8.30.1", "darwin"))
        hint = doctor.install_hint("gitleaks", "gitleaks/gitleaks", ">=8.30.1", "linux")
        self.assertNotIn("brew", hint)
        self.assertIn("https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1", hint)

    def test_semgrep_env_returns_dict(self):
        env = doctor.semgrep_env({"HOME": "/nonexistent-readonly-path-xyz"})
        self.assertIsInstance(env, dict)
        self.assertIn("HOME", env)

    def test_missing_harness_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = doctor.check_harnesses(Path(tmp), ("claude",))
            self.assertEqual(res.status, "FAIL")


if __name__ == "__main__":
    unittest.main()
