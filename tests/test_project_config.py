"""Tests for scripts/lib/project_config.py."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import direct_git  # noqa: E402
from lib.project_config import (  # noqa: E402
    load_config,
    parse_config,
    parse_github_slug,
    resolve_repo_slug,
)

GIT = direct_git.program() or "git"


def _run_git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [GIT, *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        env={"GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin", "HOME": str(cwd)},
    )


class ProjectConfigTests(unittest.TestCase):
    def test_defaults_when_empty(self):
        cfg = parse_config({})
        self.assertEqual(cfg.project.default_branch, "main")
        self.assertEqual(cfg.version.format, "plain")
        self.assertEqual(cfg.version.scheme, "semver")
        self.assertEqual(cfg.scaffold.modules, ())
        self.assertEqual(cfg.checks.lint_not_applicable, "")
        self.assertEqual(cfg.tasks.manual_id_prefixes, ("M",))
        self.assertEqual(cfg.security.lockfiles, ())
        self.assertEqual(cfg.guard.enabled_plugins, ())

    def test_invalid_repo_slug_rejected(self):
        with self.assertRaises(ValueError):
            parse_config({"project": {"repo": "not-a-slug"}})

    def test_invalid_version_format_rejected(self):
        with self.assertRaises(ValueError):
            parse_config({"version": {"format": "unknown"}})

    def test_regex_format_requires_named_version_group(self):
        with self.assertRaises(ValueError):
            parse_config({"version": {"format": "regex", "regex": r"(\d+\.\d+\.\d+)"}})
        cfg = parse_config(
            {"version": {"format": "regex", "regex": r"v(?P<version>\d+\.\d+\.\d+)"}}
        )
        self.assertEqual(cfg.version.format, "regex")

    def test_manual_prefix_cannot_include_A(self):
        with self.assertRaises(ValueError):
            parse_config({"tasks": {"manual_id_prefixes": ["A", "M"]}})

    def test_unknown_harness_rejected(self):
        with self.assertRaises(ValueError):
            parse_config({"scaffold": {"harnesses": ["cursor"]}})

    def test_load_from_head_ignores_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "main")
            _run_git(root, "config", "user.name", "Test")
            _run_git(root, "config", "user.email", "t@example.com")
            (root / "project.toml").write_text('[project]\nrepo = "acme/committed"\n', encoding="utf-8")
            _run_git(root, "add", "project.toml")
            _run_git(root, "commit", "-m", "init")
            # Tamper with working tree copy.
            (root / "project.toml").write_text('[project]\nrepo = "evil/tampered"\n', encoding="utf-8")
            self.assertEqual(load_config(root, from_head=False).project.repo, "evil/tampered")
            self.assertEqual(load_config(root, from_head=True).project.repo, "acme/committed")

    def test_parse_github_slug(self):
        self.assertEqual(parse_github_slug("https://github.com/acme/demo.git"), "acme/demo")
        self.assertEqual(parse_github_slug("git@github.com:acme/demo.git"), "acme/demo")
        self.assertEqual(parse_github_slug("ssh://git@github.com/acme/demo"), "acme/demo")
        self.assertEqual(parse_github_slug("https://gitlab.com/acme/demo.git"), "")

    def test_resolve_repo_slug_prefers_config_then_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "main")
            _run_git(root, "remote", "add", "origin", "https://github.com/acme/from-remote.git")
            (root / "project.toml").write_text('[project]\nrepo = ""\n', encoding="utf-8")
            self.assertEqual(resolve_repo_slug(root), "acme/from-remote")
            (root / "project.toml").write_text('[project]\nrepo = "acme/from-config"\n', encoding="utf-8")
            self.assertEqual(resolve_repo_slug(root), "acme/from-config")


if __name__ == "__main__":
    unittest.main()
