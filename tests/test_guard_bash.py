"""Tests for scripts/guard_bash.py and optional guard plugins."""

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
from render import full_project  # noqa: E402
import guard_bash  # noqa: E402
from lib.project_config import parse_config  # noqa: E402

REPO_ROOT = full_project()
SCRIPT = REPO_ROOT / "scripts" / "guard_bash.py"


def _default_ctx():
    return guard_bash.build_context(parse_config({}))


def _release_ctx():
    return guard_bash.build_context(parse_config({"scaffold": {"modules": ["security", "release", "github"]}}))


def _firebase_ctx():
    return guard_bash.build_context(
        parse_config(
            {
                "guard": {
                    "enabled_plugins": ["cloud_firebase"],
                    "prod_identifiers": ["acme-prod-123"],
                    "dev_identifier_regex": r"^acme-dev(-[a-z0-9-]+)?$",
                }
            }
        )
    )


class GuardBashUnitTests(unittest.TestCase):
    def test_allows_safe_commands(self):
        ctx = _default_ctx()
        for cmd in (
            "ls -la",
            "git status",
            "git push origin feat/12-demo",
            "make verify",
            "gh issue view 12",
            "gh api repos/acme/demo/issues",
            "cat <<'EOF' > notes.md\ngit push --tags\nEOF",
        ):
            self.assertIsNone(guard_bash.check(cmd, ctx=ctx), f"Should allow: {cmd}")

    def test_blocks_dangerous_git_and_make(self):
        ctx = _release_ctx()
        for cmd in (
            "git push --tags",
            "git push --follow-tags",
            "git push origin tag v1.0.0",
            "git -c push.followTags=true push",
            "git push origin refs/tags/v1.0.0",
            "git push --force origin main",
            "git push -f origin main",
            "git push --mirror origin",
            "git commit --no-verify -m wip",
            "make nuke-prod",
            "make destroy-prod",
            "gh release create v1.0.0",
            "gh workflow run ci.yml",
            "gh api -X POST repos/acme/demo/issues",
        ):
            self.assertIsNotNone(guard_bash.check(cmd, ctx=ctx), f"Should block: {cmd}")

    def test_core_blocks_only_what_cannot_be_undone(self):
        ctx = _default_ctx()
        for cmd in ("git push --force origin main", "git push --mirror", "git push origin :main", "git push -f", "git commit -n -m x", "make nuke-prod"):
            self.assertIsNotNone(guard_bash.check(cmd, ctx=ctx), f"Should block: {cmd}")
        for cmd in ("git push origin v1.0.0", "git push --tags", "gh release create v1", "gh api -X POST repos/a/b/issues"):
            self.assertIsNone(guard_bash.check(cmd, ctx=ctx), f"Belongs to a module, not the core: {cmd}")

    def test_module_rules_add_to_the_core_rules(self):
        ctx = _release_ctx()
        self.assertIsNotNone(guard_bash.check("git push --force origin main", ctx=ctx))
        self.assertIsNotNone(guard_bash.check("git push origin v1.0.0", ctx=ctx))
        self.assertIsNotNone(guard_bash.check("gh release create v1", ctx=ctx))
        self.assertIsNotNone(guard_bash.check("gh api -X DELETE repos/a/b", ctx=ctx))

    def test_blocks_shell_bypasses(self):
        ctx = _release_ctx()
        for cmd in (
            "echo 'git push --tags' | sh",
            "bash -c 'git push --force origin main'",
            "GIT_CONFIG_COUNT=1 git push origin feat/a",
            "git push --tags $(echo origin)",
            "make $(echo nuke-prod)",
        ):
            self.assertIsNotNone(guard_bash.check(cmd, ctx=ctx), f"Should block bypass: {cmd}")

    def test_firebase_plugin_inactive_by_default(self):
        ctx = _default_ctx()
        self.assertIsNone(guard_bash.check("firebase deploy --project acme-prod-123", ctx=ctx))

    def test_firebase_plugin_blocks_prod_and_allows_dev(self):
        ctx = _firebase_ctx()
        self.assertIsNone(guard_bash.check("firebase projects:list", ctx=ctx))
        self.assertIsNone(guard_bash.check("firebase deploy --only functions --project acme-dev-1", ctx=ctx))
        self.assertIsNotNone(guard_bash.check("firebase deploy --only functions --project acme-prod-123", ctx=ctx))
        self.assertIsNotNone(guard_bash.check("firebase deploy --only functions", ctx=ctx))
        self.assertIsNotNone(guard_bash.check("gcloud run services delete api --project acme-prod-123", ctx=ctx))
        self.assertIsNone(guard_bash.check("gcloud run services list --project acme-prod-123", ctx=ctx))

    def test_log_block_refuses_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "victim.txt"
            target.write_text("original", encoding="utf-8")
            link = Path(tmp) / "blocks.log"
            link.symlink_to(target)
            old = os.environ.get("GUARD_BLOCK_LOG")
            os.environ["GUARD_BLOCK_LOG"] = str(link)
            try:
                guard_bash.log_block({}, "git push --tags", "blocked", "claude")
            finally:
                if old is None:
                    os.environ.pop("GUARD_BLOCK_LOG", None)
                else:
                    os.environ["GUARD_BLOCK_LOG"] = old
            self.assertEqual(target.read_text(encoding="utf-8"), "original")


class GuardBashSubprocessTests(unittest.TestCase):
    def _run_hook(self, harness: str, payload: str, cwd: Path | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["GUARD_BLOCK_LOG"] = str(Path(tmp) / "blocks.log")
            return subprocess.run(
                [sys.executable, str(SCRIPT), "--harness", harness],
                input=payload,
                text=True,
                capture_output=True,
                cwd=str(cwd or REPO_ROOT),
                env=env,
                check=False,
            )

    def test_claude_and_codex_exit_2_on_block(self):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push --mirror"}})
        for harness in ("claude", "codex"):
            proc = self._run_hook(harness, payload)
            self.assertEqual(proc.returncode, 2, f"{harness} should exit 2")
            self.assertTrue(proc.stderr.strip())

    def test_claude_allows_non_bash_and_safe_bash(self):
        self.assertEqual(
            self._run_hook("claude", json.dumps({"tool_name": "Read", "tool_input": {}})).returncode,
            0,
        )
        self.assertEqual(
            self._run_hook("claude", json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})).returncode,
            0,
        )

    def test_agy_protocol_from_dot_agents_cwd(self):
        # Antigravity executes hooks with cwd=.agents/ and expects exit 0 + protojson decision.
        agy_cwd = REPO_ROOT / ".agents"
        deny_payload = json.dumps(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "git push --mirror"}}}
        )
        deny_proc = self._run_hook("agy", deny_payload, cwd=agy_cwd)
        self.assertEqual(deny_proc.returncode, 0)
        deny_out = json.loads(deny_proc.stdout)
        self.assertEqual(deny_out["decision"], "deny")
        self.assertIn("reason", deny_out)

        allow_payload = json.dumps(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}}
        )
        allow_proc = self._run_hook("agy", allow_payload, cwd=agy_cwd)
        self.assertEqual(allow_proc.returncode, 0)
        self.assertEqual(json.loads(allow_proc.stdout)["decision"], "allow")

        other_tool = json.dumps({"toolCall": {"name": "read_file", "args": {}}})
        self.assertEqual(json.loads(self._run_hook("agy", other_tool, cwd=agy_cwd).stdout)["decision"], "allow")

    def test_fail_closed_on_malformed_json(self):
        self.assertEqual(self._run_hook("claude", "{bad json").returncode, 2)
        agy_proc = self._run_hook("agy", "{bad json")
        self.assertEqual(agy_proc.returncode, 0)
        self.assertEqual(json.loads(agy_proc.stdout)["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
