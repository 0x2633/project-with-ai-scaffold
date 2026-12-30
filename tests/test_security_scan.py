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
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import direct_git  # noqa: E402
import doctor  # noqa: E402
from lib.scaffold_files import SCAFFOLD_FILES  # noqa: E402
import security_scan  # noqa: E402

GIT = direct_git.program() or "git"
TODAY = datetime.date(2026, 12, 28)


class SecurityScanUnitTests(unittest.TestCase):
    def test_lockfiles_are_found_without_declaring_them(self):
        files = ["src/app.py", "uv.lock", "web/pnpm-lock.yaml"]
        self.assertEqual(security_scan.find_lockfiles(files, []), ["uv.lock", "web/pnpm-lock.yaml"])
        self.assertEqual(security_scan.find_lockfiles(files, ["web/pnpm-lock.yaml"]), ["uv.lock"])

    def test_dependencies_without_a_lockfile_fail(self):
        def run(cmd, timeout, cwd=None, env=None):
            raise AssertionError("must fail before scanning")

        for name, text in (
            ("package.json", '{"dependencies": {"left-pad": "1"}}'),
            ("pyproject.toml", '[project]\ndependencies = ["requests"]\n'),
            ("go.mod", "module x\n\nrequire (\n\ta.b/c v1.0.0\n)\n"),
            ("Cargo.toml", '[dependencies]\nserde = "1"\n'),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / name).write_text(text, encoding="utf-8")
                res = security_scan.osv_scan(run, tmp, tmp, [], files=[name])
                self.assertEqual((res.status, name in res.detail), ("FAIL", True), res)
                lock = {"package.json": "package-lock.json", "go.mod": "go.sum", "Cargo.toml": "Cargo.lock"}.get(name, "uv.lock")
                self.assertEqual(security_scan.unpinned_manifests(tmp, [name, lock], [lock]), [])

    def test_a_manifest_without_dependencies_is_not_a_finding(self):
        self.assertFalse(security_scan.declares_dependencies("package.json", '{"name": "x"}'))
        self.assertFalse(security_scan.declares_dependencies("pyproject.toml", '[project]\nname = "x"\ndependencies = []\n'))
        self.assertFalse(security_scan.declares_dependencies("go.mod", "module x\n\ngo 1.22\n"))

    def test_roots(self):
        for roots in (("src",), ("src/",), (".",), ("./",), ("./src/",)):
            self.assertTrue(security_scan.under_roots("src/a.go", roots), roots)
        self.assertFalse(security_scan.under_roots("srcs/a.go", ("src",)))
        self.assertFalse(security_scan.under_roots("cmd/a.go", ("src/", "lib/")))

    def test_source_outside_the_roots_fails_instead_of_scanning_nothing(self):
        def run(cmd, timeout, cwd=None, env=None):
            raise AssertionError("must fail before scanning")

        with tempfile.TemporaryDirectory() as tmp:
            results = security_scan.semgrep_scan(
                run, tmp, tmp, ["cmd/main.go"], roots=("src/",), local_extensions=(".go",),
                registry_extensions=(".go",), registry_packs=["p/golang"],
            )
            self.assertEqual([r.status for r in results], ["FAIL"])
            self.assertIn("cmd/main.go", results[0].detail)

    def test_scaffold_file_list_matches_the_template(self):
        shipped = {f"scripts/{p.name}" for p in SCRIPTS.glob("*.py")}
        self.assertEqual(shipped, set(SCAFFOLD_FILES))

    def test_allowlists_on_template_repo_pass(self):
        sec_dir = TEMPLATE / "security"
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

    def test_osv_lockfile_without_packages(self):
        """A new Node project has a lockfile before it has a dependency; that is not a broken scan."""

        def run(cmd, timeout, cwd=None, env=None):
            return 128, "", "No package sources found"

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "package-lock.json").write_text("{}", encoding="utf-8")
            for manifest, status in (("{}", "SKIP"), ('{"dependencies": {"x": "1"}}', "FAIL")):
                (Path(tmp) / "package.json").write_text(manifest, encoding="utf-8")
                res = security_scan.osv_scan(run, tmp, tmp, [], files=["package.json", "package-lock.json"])
                self.assertEqual(res.status, status, res.detail)

    def test_go_dependencies_are_read_from_go_mod(self):
        """osv-scanner exits 127 on go.sum: it reads Go dependencies from go.mod only."""
        seen = []

        def run(cmd, timeout, cwd=None, env=None):
            seen.extend(cmd[i + 1] for i, part in enumerate(cmd) if part == "--lockfile")
            return 0, '{"results": []}', ""

        with tempfile.TemporaryDirectory() as tmp:
            files = ["go.mod", "go.sum", "tools/go.mod", "tools/go.sum", "web/package-lock.json"]
            for name in files:
                (Path(tmp) / name).parent.mkdir(exist_ok=True)
                (Path(tmp) / name).write_text("module x\n", encoding="utf-8")
            res = security_scan.osv_scan(run, tmp, tmp, ["go.sum"], files=files)
            self.assertEqual(res.status, "PASS", res)
            self.assertEqual(seen, ["go.mod", "tools/go.mod", "web/package-lock.json"])
            seen.clear()
            security_scan.osv_scan(run, tmp, tmp, [], files=files, ignored_lockfiles=["tools/go.sum"])
            self.assertEqual(seen, ["go.mod", "web/package-lock.json"])

    def test_a_listed_go_sum_that_is_missing_fails(self):
        def run(cmd, timeout, cwd=None, env=None):
            raise AssertionError("must fail before scanning")

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "go.mod").write_text("module x\n", encoding="utf-8")
            res = security_scan.osv_scan(run, tmp, tmp, ["go.sum"], files=["go.mod"])
            self.assertEqual((res.status, res.detail), ("FAIL", "lockfile missing: go.sum"))

    def test_a_file_osv_cannot_read_is_not_blamed_on_the_network(self):
        """osv-scanner exits 127 both offline and for a file it cannot read, so only its message tells them apart."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "bun.lockb").write_text("x", encoding="utf-8")
            for err, network in (
                ('could not determine extractor suitable to this file: "bun.lockb"', False),
                ("Error during extraction: could not extract: toml: line 1\nextraction failed on specified lockfile", False),
                ('Error during extraction: (extracting as vulnmatch/osvdev) request failed: Post "https://api.osv.dev/v1/querybatch"', True),
            ):
                res = security_scan.osv_scan(lambda *a, **k: (127, "", err), tmp, tmp, ["bun.lockb"])
                self.assertEqual((res.status, "network" in res.fix), ("FAIL", network), res)

    def test_osv_scan_passes_when_zero_lockfiles(self):
        def run(cmd, timeout, cwd=None, env=None):
            raise AssertionError("osv-scanner should not run when no lockfiles exist")

        with tempfile.TemporaryDirectory() as tmp:
            res = security_scan.osv_scan(run, Path(tmp), Path(tmp), [])
            self.assertEqual(res.status, "SKIP")
            self.assertIn("no lockfiles", res.detail)

    def test_no_rules_is_reported_as_skipped_not_passed(self):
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
            self.assertEqual([r.status for r in results], ["SKIP", "SKIP", "PASS"], results)
            self.assertEqual(security_scan.exit_code(results), 0)


@unittest.skipIf(os.environ.get("SECURITY_SCAN_SKIP_INTEGRATION") == "1", "integration skipped")
class SecurityScanIntegrationTests(unittest.TestCase):
    def test_real_gitleaks_and_semgrep_sandbox_safe(self):
        root = TEMPLATE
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
