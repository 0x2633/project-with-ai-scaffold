"""Tests for scripts/security_scan.py (unit + optional real-tool integration)."""

from __future__ import annotations

import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import direct_git  # noqa: E402
import doctor  # noqa: E402
import security_scan  # noqa: E402

GIT = direct_git.program() or "git"
TODAY = datetime.date(2026, 12, 28)


class SecurityScanUnitTests(unittest.TestCase):
    def test_undeclared_lockfile_detected_fail_closed(self):
        files = ["src/app.py", "uv.lock", "web/pnpm-lock.yaml"]
        undeclared = security_scan.find_undeclared_lockfiles(files, ["uv.lock"], [])
        self.assertEqual(undeclared, ["web/pnpm-lock.yaml"])
        ignored = security_scan.find_undeclared_lockfiles(files, ["uv.lock"], ["web/pnpm-lock.yaml"])
        self.assertEqual(ignored, [])

    def test_allowlists_on_template_repo_pass(self):
        sec_dir = Path(__file__).resolve().parent.parent / "security"
        problems = security_scan.validate_allowlists(str(sec_dir), TODAY)
        self.assertEqual(problems, [])

    def test_osv_ignore_rejects_over_90_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            sec = Path(tmp)
            (sec / "gitleaks.toml").write_text("[extend]\nuseDefault = true\n", encoding="utf-8")
            (sec / ".gitleaksignore").write_text("# empty\n", encoding="utf-8")
            (sec / "semgrep-allowlist.toml").write_text("", encoding="utf-8")
            (sec / "osv-scanner.toml").write_text(
                '[[IgnoredVulns]]\nid = "GHSA-0000-0000-0000"\n'
                'ignoreUntil = 2027-06-01\nreason = "too far out"\n',
                encoding="utf-8",
            )
            problems = security_scan.validate_allowlists(str(sec), TODAY)
            self.assertTrue(problems, "Expected >90-day ignoreUntil to be rejected")

    def test_gitleaks_rejects_disabled_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            sec = Path(tmp)
            (sec / "gitleaks.toml").write_text(
                '[extend]\nuseDefault = true\ndisabledRules = ["generic-api-key"]\n',
                encoding="utf-8",
            )
            (sec / ".gitleaksignore").write_text("", encoding="utf-8")
            (sec / "osv-scanner.toml").write_text("", encoding="utf-8")
            (sec / "semgrep-allowlist.toml").write_text("", encoding="utf-8")
            problems = security_scan.validate_allowlists(str(sec), TODAY)
            self.assertTrue(problems, "Expected disabledRules to be rejected")

    def test_osv_scan_passes_when_zero_lockfiles(self):
        def run(cmd, timeout, cwd=None, env=None):
            raise AssertionError("osv-scanner should not run when no lockfiles exist")

        with tempfile.TemporaryDirectory() as tmp:
            res = security_scan.osv_scan(run, Path(tmp), Path(tmp), [])
            self.assertEqual(res.status, "PASS")
            self.assertIn("no lockfiles", res.detail)

    def test_empty_registry_packs_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "security" / "semgrep").mkdir(parents=True)
            (root / "security" / "semgrep-allowlist.toml").write_text("", encoding="utf-8")
            results = security_scan.semgrep_scan(
                lambda cmd, timeout, cwd=None, env=None: (0, '{"results":[]}', ""),
                str(root),
                str(root / "security"),
                ["src/main.py"],
                roots=("src/",),
                local_extensions=(".py",),
                registry_extensions=(),
                registry_packs=[],
            )
            self.assertTrue(all(r.status == "PASS" for r in results), results)


@unittest.skipIf(os.environ.get("SECURITY_SCAN_SKIP_INTEGRATION") == "1", "integration skipped")
class SecurityScanIntegrationTests(unittest.TestCase):
    def test_real_gitleaks_and_semgrep_sandbox_safe(self):
        root = Path(__file__).resolve().parent.parent
        pins = doctor.security_pins(root)
        run = security_scan.subprocess_runner()
        pre = security_scan.preflight(run, pins)
        self.assertTrue(all(r.status == "PASS" for r in pre), pre)

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            env_git = {"GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin", "HOME": str(repo)}
            subprocess.run([GIT, "init", "-b", "main"], cwd=str(repo), check=True, capture_output=True, env=env_git)
            subprocess.run([GIT, "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True, env=env_git)
            subprocess.run([GIT, "config", "user.email", "t@example.com"], cwd=str(repo), check=True, capture_output=True, env=env_git)
            (repo / "security" / "semgrep").mkdir(parents=True)
            (repo / "security" / "gitleaks.toml").write_text("[extend]\nuseDefault = true\n", encoding="utf-8")
            (repo / "security" / ".gitleaksignore").write_text("# empty\n", encoding="utf-8")
            (repo / "security" / "osv-scanner.toml").write_text("", encoding="utf-8")
            (repo / "security" / "semgrep-allowlist.toml").write_text("", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
            subprocess.run([GIT, "add", "-A"], cwd=str(repo), check=True, capture_output=True, env=env_git)
            subprocess.run([GIT, "commit", "-m", "clean init"], cwd=str(repo), check=True, capture_output=True, env=env_git)

            files, prob = security_scan.git_visible_files(run, str(repo))
            self.assertIsNone(prob)
            self.assertEqual(security_scan.gitleaks_history(run, str(repo), str(repo / "security")).status, "PASS")
            self.assertEqual(security_scan.gitleaks_tree(run, str(repo), str(repo / "security"), files).status, "PASS")

            # Verify local semgrep rule catches an issue via semgrep_env().
            (repo / "security" / "semgrep" / "demo.yml").write_text(
                "rules:\n  - id: no-eval\n    pattern: eval(...)\n    message: avoid eval\n"
                "    severity: ERROR\n    languages: [python]\n",
                encoding="utf-8",
            )
            (repo / "src" / "bad.py").write_text("eval('1+1')\n", encoding="utf-8")
            res = security_scan.semgrep_scan(
                run,
                str(repo),
                str(repo / "security"),
                ["src/app.py", "src/bad.py"],
                roots=("src/",),
                local_extensions=(".py",),
                registry_extensions=(),
                registry_packs=[],
            )
            rules_res = [r for r in res if r.name == "semgrep-rules"][0]
            self.assertEqual(rules_res.status, "FAIL", rules_res)
            self.assertIn("no-eval", rules_res.detail)


if __name__ == "__main__":
    unittest.main()
