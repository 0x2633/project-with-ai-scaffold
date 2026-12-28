"""First release from start to finish, against an origin that is a local folder."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import render, sh  # noqa: E402


def program(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


class FirstReleaseTests(unittest.TestCase):
    def test_review_bump_publish(self):
        root = render(("security", "release"), stack="docs", repo="acme/demo")
        origin, tools = root.parent / "origin.git", root.parent / "bin"
        tools.mkdir()
        sh(root, "git", "init", "-q", "--bare", "-b", "main", str(origin))
        # git runs this in place of ssh, so git@github.com:acme/demo.git is the local folder.
        program(tools / "ssh", f'for last; do :; done\nset -- $last\nexec "$1" "{origin}"')
        program(tools / "git-cliff", 'echo "## [0.2.0] - 2026-01-02"')
        env = {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "GIT_ALLOW_PROTOCOL": "ssh:file"}

        def run(*cmd: str):
            return sh(root, *cmd, check=False, **env)

        # The scanners have their own tests; this one is about the order of the steps.
        (root / "scripts/security_scan.py").write_text("print('scan skipped in this test')\n", encoding="utf-8")
        sh(root, "git", "commit", "-qam", "test setup")
        sh(root, "git", "remote", "add", "origin", "git@github.com:acme/demo.git")
        self.assertEqual(run("git", "push", "-q", "origin", "main").returncode, 0)

        refused = run("make", "bump-minor")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("PASS initial..", refused.stderr + refused.stdout)

        head = sh(root, "git", "rev-parse", "HEAD").stdout.strip()
        review = root / "security_report/batch-0.2.0_security_review.md"
        review.write_text(f"Security gate: PASS initial..{head}\n", encoding="utf-8")
        sh(root, "git", "add", "-A")
        sh(root, "git", "commit", "-qm", "docs: security review")
        self.assertIn("run make bump", run("make", "release").stderr, "a release needs a version first")
        for target in ("bump-minor", "release"):
            out = run("make", target)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(sh(origin, "git", "tag").stdout.split(), ["v0.2.0"])
        self.assertEqual(
            sh(origin, "git", "rev-parse", "main").stdout, sh(origin, "git", "rev-parse", "v0.2.0^{commit}").stdout
        )

        (root / "project.toml").write_text((root / "project.toml").read_text() + "\n# changed\n", encoding="utf-8")
        sh(root, "git", "commit", "-qam", "fix: later change")
        self.assertIn("base v0.2.0", run("make", "security-gate").stdout + run("make", "security-gate").stderr)


if __name__ == "__main__":
    unittest.main()
