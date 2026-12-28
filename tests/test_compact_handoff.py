"""Tests for scripts/compact_handoff.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import compact_handoff  # noqa: E402
import direct_git  # noqa: E402

GIT = direct_git.program() or "git"


class CompactHandoffTests(unittest.TestCase):
    def test_precompact_and_reinject_use_agents_state(self):
        script = SCRIPTS / "compact_handoff.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_git = {"GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin", "HOME": str(root)}
            subprocess.run([GIT, "init", "-b", "main"], cwd=str(root), check=True, capture_output=True, env=env_git)
            subprocess.run([GIT, "config", "user.name", "Test"], cwd=str(root), check=True, capture_output=True, env=env_git)
            subprocess.run([GIT, "config", "user.email", "t@example.com"], cwd=str(root), check=True, capture_output=True, env=env_git)
            (root / "project.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
            (root / "docs" / "tasks").mkdir(parents=True)
            (root / "docs" / "tasks" / "0009-active.md").write_text(
                "---\nid: 0009\ntitle: Active work\nstatus: doing\nnext: Ship it\n---\n",
                encoding="utf-8",
            )
            subprocess.run([GIT, "add", "-A"], cwd=str(root), check=True, capture_output=True, env=env_git)
            subprocess.run([GIT, "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True, env=env_git)

            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
            pre = subprocess.run(
                [sys.executable, str(script), "--precompact"],
                input=json.dumps({"session_id": "sess-1", "trigger": "manual", "cwd": str(root)}),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(pre.returncode, 0)
            snap = root / ".agents" / "state" / "compact-handoff.md"
            self.assertTrue(snap.is_file())
            self.assertIn("sess-1", snap.read_text(encoding="utf-8"))
            self.assertIn("Active work", snap.read_text(encoding="utf-8"))
            self.assertIn("next: Ship it", snap.read_text(encoding="utf-8"))

            reinject = subprocess.run(
                [sys.executable, str(script), "--reinject"],
                input=json.dumps({"session_id": "sess-1", "cwd": str(root)}),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(reinject.returncode, 0)
            self.assertIn("main", reinject.stdout)

    def test_fit_respects_max_chars(self):
        text = "x" * 12_000
        fitted = compact_handoff.fit(text, 9_500)
        self.assertLessEqual(len(fitted), 9_500)


if __name__ == "__main__":
    unittest.main()
