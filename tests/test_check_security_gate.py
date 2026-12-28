"""Tests for scripts/check_security_gate.py."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import check_security_gate  # noqa: E402
import direct_git  # noqa: E402

GIT = direct_git.program() or "git"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        [GIT, *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        env={"GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin", "HOME": str(cwd)},
    )
    return proc.stdout.strip()


class CheckSecurityGateTests(unittest.TestCase):
    def _setup_repo(self, root: Path, repo_slug: str = "acme/demo") -> tuple[str, str]:
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.name", "Test")
        _git(root, "config", "user.email", "t@example.com")
        _git(root, "remote", "add", "origin", f"https://github.com/{repo_slug}.git")
        (root / "project.toml").write_text(
            f'[project]\nname = "demo"\nrepo = "{repo_slug}"\n\n[version]\nfile = "VERSION"\nformat = "plain"\n',
            encoding="utf-8",
        )
        (root / "VERSION").write_text("0.1.0\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-m", "initial")
        base = _git(root, "rev-parse", "HEAD")
        # Simulate origin tag ref locally.
        _git(root, "update-ref", "refs/remotes/origin/tags/v0.1.0", base)
        _git(root, "tag", "v0.1.0", base)

        (root / "src" / "main.py").write_text("x = 2\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-m", "feat: update x")
        head = _git(root, "rev-parse", "HEAD")
        return base, head

    def test_empty_repo_config_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-b", "main")
            _git(root, "config", "user.name", "Test")
            _git(root, "config", "user.email", "t@example.com")
            (root / "project.toml").write_text('[project]\nname = "tmpl"\nrepo = ""\n', encoding="utf-8")
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "init")
            res = check_security_gate.check(root)
            self.assertEqual(res.status, "FAIL")
            self.assertIn("[project].repo", res.fix)

    def test_near_miss_fail_detected(self):
        self.assertTrue(check_security_gate.near_miss_fail("Security gate: **FAIL** abc..def"))
        self.assertTrue(check_security_gate.near_miss_fail("Ｓecurity gate: FAIL abc..def"))
        self.assertFalse(check_security_gate.near_miss_fail("Security gate: PASS abc1234..def5678"))

    def test_pass_with_valid_report_and_origin_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, head = self._setup_repo(root)
            (root / "security_report").mkdir()
            (root / "security_report" / "batch-0.2.0.md").write_text(
                f"# Review\n\nSecurity gate: PASS {base}..{head}\n",
                encoding="utf-8",
            )
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "docs: add security report")
            # Override ls-remote via fake runner returning v0.1.0 -> base.
            real_run = check_security_gate.git_runner

            def fake_run(cmd, cwd=None, env=None, timeout=60):
                if "ls-remote" in cmd:
                    return 0, f"{base}\trefs/tags/v0.1.0\n", ""
                return real_run(cmd, cwd=cwd, env=env, timeout=timeout)

            res = check_security_gate.check(root, run=fake_run)
            self.assertEqual(res.status, "PASS", check_security_gate.render(res))

    def test_first_release_needs_a_review_of_everything(self):
        """No v* tag on origin yet: `initial` is the base, and one report can satisfy it."""
        real_run = check_security_gate.git_runner

        def no_tags(cmd, cwd=None, env=None, timeout=60):
            if "ls-remote" in cmd:
                return 0, "", ""
            return real_run(cmd, cwd=cwd, env=env, timeout=timeout)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, head = self._setup_repo(root)
            _git(root, "tag", "-d", "v0.1.0")
            before = check_security_gate.check(root, run=no_tags)
            self.assertEqual(before.status, "FAIL")
            self.assertIn("src/main.py", before.detail)
            self.assertIn("Security gate: PASS initial..", before.fix)

            (root / "security_report").mkdir()
            report = root / "security_report" / "batch-0.1.0.md"
            report.write_text(f"Security gate: PASS {head}..{head}\n", encoding="utf-8")
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "docs: a review that skips the start")
            self.assertEqual(check_security_gate.check(root, run=no_tags).status, "FAIL")

            report.write_text(f"Security gate: PASS initial..{head}\n", encoding="utf-8")
            _git(root, "commit", "-am", "docs: full review")
            res = check_security_gate.check(root, run=no_tags)
            self.assertEqual(res.status, "PASS", check_security_gate.render(res))

            (root / "src" / "main.py").write_text("x = 3\n", encoding="utf-8")
            _git(root, "commit", "-am", "feat: after the review")
            self.assertEqual(check_security_gate.check(root, run=no_tags).status, "FAIL")

    def test_fail_line_from_initial_voids_the_pass(self):
        real_run = check_security_gate.git_runner

        def no_tags(cmd, cwd=None, env=None, timeout=60):
            return (0, "", "") if "ls-remote" in cmd else real_run(cmd, cwd=cwd, env=env, timeout=timeout)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, head = self._setup_repo(root)
            (root / "security_report").mkdir()
            (root / "security_report" / "a.md").write_text(
                f"Security gate: PASS initial..{head}\n\nSecurity gate: FAIL initial..{head}\n", encoding="utf-8"
            )
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "docs: both")
            self.assertEqual(check_security_gate.check(root, run=no_tags).status, "FAIL")

    def test_uv_lock_may_change_only_our_own_version(self):
        lock = (
            'version = 1\n[[package]]\nname = "demo"\nversion = "{own}"\nsource = {{ virtual = "." }}\n'
            '[[package]]\nname = "dep"\nversion = "{dep}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_repo(root)
            for own, dep in (("0.1.0", "0.1.0"), ("0.2.0", "0.1.0"), ("0.3.0", "0.2.0")):
                (root / "uv.lock").write_text(lock.format(own=own, dep=dep), encoding="utf-8")
                _git(root, "add", "-A")
                _git(root, "commit", "-m", own)
            git = check_security_gate.Git(str(root), check_security_gate.git_runner)
            self.assertTrue(check_security_gate.lock_version_only(git, "HEAD~2", "HEAD~1", "uv.lock"))
            self.assertFalse(check_security_gate.lock_version_only(git, "HEAD~1", "HEAD", "uv.lock"))
            self.assertFalse(check_security_gate.lock_version_only(git, "HEAD~3", "HEAD", "uv.lock"), "a new lockfile")

    def test_version_only_plain_and_json_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-b", "main")
            _git(root, "config", "user.name", "Test")
            _git(root, "config", "user.email", "t@example.com")
            (root / "VERSION").write_text("0.1.0\n", encoding="utf-8")
            (root / "project.toml").write_text(
                '[project]\nrepo = "acme/demo"\n[version]\nfile = "VERSION"\nformat = "plain"\n',
                encoding="utf-8",
            )
            _git(root, "add", "-A")
            _git(root, "commit", "-m", "v1")
            c1 = _git(root, "rev-parse", "HEAD")
            (root / "VERSION").write_text("0.2.0\n", encoding="utf-8")
            _git(root, "add", "VERSION")
            _git(root, "commit", "-m", "bump")
            c2 = _git(root, "rev-parse", "HEAD")
            cfg = check_security_gate.load_config(root, from_head=True)

            git_obj = check_security_gate.Git(str(root), check_security_gate.git_runner)
            self.assertTrue(check_security_gate.version_only(git_obj, c1, c2, cfg))


if __name__ == "__main__":
    unittest.main()
