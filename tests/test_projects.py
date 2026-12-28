"""Whole-project tests: what each selection contains, and what an update does."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import TEMPLATE  # noqa: E402
from render import ALL_MODULES, full_project, release, render, sh, temp_dir, template_repo  # noqa: E402

CORE_ONLY_MUST_NOT_HAVE = (
    ".github", "CHANGELOG.md", "VERSION", "cliff.toml", "security", "security_report", "agent-ops", "docs/sprints.md",
    "docs/agents", "docs/modules", "mk/modules", "scripts/bump_version.py", "scripts/security_scan.py", "scripts/gen_roadmap.py",
)
BACKTICK_PATH = re.compile(r"`((?:\.?[\w-]+/)+[\w.-]*|[\w.-]+\.(?:md|toml|py|mk|env))`")


def files(root: Path) -> list[str]:
    return sorted(f for f in sh(root, "git", "ls-files", "-z").stdout.split("\0") if f)


class SelectionTests(unittest.TestCase):
    def test_core_only_has_nothing_from_a_module(self):
        root = render(stack="docs")
        for name in CORE_ONLY_MUST_NOT_HAVE:
            self.assertFalse((root / name).exists(), name)
        text = "\n".join((root / f).read_text(encoding="utf-8") for f in files(root) if f.endswith((".md", ".toml", ".mk")))
        for word in ("Sprint", "make release", "make bump", "gitleaks", "spec-review", "issue-tracker"):
            self.assertNotIn(word, text)

    def test_full_project_has_every_template_file(self):
        shipped = {p.relative_to(TEMPLATE).as_posix().removesuffix(".jinja") for p in TEMPLATE.rglob("*") if p.is_file() or p.is_symlink()}
        shipped = {s for s in shipped if "__pycache__" not in s and "/skills/" not in s and "_copier_conf" not in s}
        self.assertEqual(shipped - set(files(full_project())), {"pyproject.toml"})  # Python projects only

    def test_each_module_alone_and_the_full_set_minus_each(self):
        """Each module works alone, and removing any one from the full set leaves no loose end."""
        chosen = [()] + [(m,) if m != "release" else ("security", "release") for m in ALL_MODULES]
        chosen += [tuple(m for m in ALL_MODULES if m != gone and not (gone == "security" and m == "release")) for gone in ALL_MODULES]
        for modules in chosen:
            with self.subTest(modules=modules):
                root = render(modules)
                self.assertEqual(self.loose_ends(root), [])
                out = sh(root, "python3", "scripts/doctor.py", check=False).stdout
                for name in ("config", "harnesses", "modules"):
                    self.assertRegex(out, rf"(?m)^PASS  {name}\b", out)
                self.assertEqual(sh(root, "make", "tasks-check", check=False).returncode, 0)
                self.assertEqual(sh(root, "python3", "scripts/check_docs.py", check=False).returncode, 0)
                allowed = '{"tool_name": "Bash", "tool_input": {"command": "git status"}}'
                guard = sh(root, "sh", "-c", f"echo '{allowed}' | python3 scripts/guard_bash.py --harness claude", check=False)
                self.assertEqual(guard.returncode, 0, guard.stderr)

    def loose_ends(self, root: Path) -> list[str]:
        """Paths, make targets, and skills that the project's text names but does not have."""
        found = []
        targets = set(re.findall(r"^([\w -]+):", "\n".join(p.read_text() for p in [root / "Makefile", *root.glob("mk/**/*.mk")]), re.M))
        targets = {t for group in targets for t in group.split()}
        skip = {"docs/ROADMAP.md", "VERSION", ".agents/state/blocks.log", "src/", "tests/"}
        for name in files(root):
            if not name.endswith(".md"):
                continue
            text = (root / name).read_text(encoding="utf-8")
            for path in BACKTICK_PATH.findall(text):
                bases = (root, (root / name).parent)
                if path not in skip and not any((b / path).exists() for b in bases) and not re.search(r"NNNN|<|\*|owner", path):
                    found.append(f"{name}: {path}")
            found += [f"{name}: make {t}" for t in re.findall(r"`make ([a-z-]+)", text) if t not in targets and not t.endswith("-")]
        return [f for f in found if not any(f.endswith(x) for x in (": python.py", ": utils.py", ": helpers.py", ": pyproject.toml"))]

    def test_harness_selection(self):
        root = render(harnesses=("codex",))
        self.assertFalse((root / ".claude").exists())
        self.assertFalse((root / "CLAUDE.md").exists())
        self.assertFalse((root / ".agents/hooks.json").exists())
        self.assertTrue((root / ".codex/hooks.json").is_file())
        self.assertTrue((root / ".agents/skills/deliver/SKILL.md").is_file())
        self.assertRegex(sh(root, "python3", "scripts/doctor.py", check=False).stdout, r"(?m)^PASS  harnesses\s+codex; 1 skill")

    def test_release_needs_security(self):
        with self.assertRaises(AssertionError) as caught:
            render(("release",))
        self.assertIn("release needs security", str(caught.exception))

    def test_the_owners_own_names_are_allowed(self):
        """The old template banned words from its author's other projects, so those projects failed."""
        root = render(stack="docs", project_name="TestFlight helper", description='Says "hi" & \\ to 0x2633', repo="0x2633/app", modules=("github",))
        self.assertEqual(tomllib.loads((root / "project.toml").read_text())["project"]["repo"], "0x2633/app")
        out = sh(root, "make", "verify", check=False)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


class ManifestTests(unittest.TestCase):
    def test_only_python_projects_get_a_pyproject(self):
        self.assertFalse((render(stack="node") / "pyproject.toml").exists())
        for name, expected in (("My App", "my-app"), ("\u5f85\u8fa6 \U0001f389", "app"), ("--x--", "x")):
            root = render(stack="python", project_name=name, description='Says "hi" \\ \u5f85\u8fa6 \U0001f389')
            data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
            self.assertEqual(data["project"]["name"], expected)
            self.assertEqual(data["project"]["description"], 'Says "hi" \\ \u5f85\u8fa6 \U0001f389')
            settings = tomllib.loads((root / "project.toml").read_text(encoding="utf-8"))
            self.assertEqual(settings["project"]["name"], name)
            self.assertEqual(settings["checks"]["manifest"], "pyproject.toml")


class ConfigTests(unittest.TestCase):
    def test_size_of_the_always_loaded_file(self):
        self.assertLess(len((full_project() / "AGENTS.md").read_text(encoding="utf-8").splitlines()), 100)
        self.assertEqual((full_project() / "CLAUDE.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")

    def test_skills_are_links_with_valid_front_matter(self):
        root = full_project()
        skills = sorted(p.name for p in (root / ".agents/skills").iterdir())
        self.assertEqual(skills, ["change-review", "deliver", "inception", "spec-review"])
        for name in skills:
            link = root / ".claude/skills" / name
            self.assertTrue(link.is_symlink())
            self.assertFalse(os.path.isabs(os.readlink(link)))
            head = (link / "SKILL.md").read_text(encoding="utf-8").split("---\n")[1]
            self.assertIn(f"name: {name}\n", head)
            self.assertIn("description:", head)

    def test_hook_configs_name_scripts_that_run(self):
        for modules in ((), ALL_MODULES):
            root = render(modules)
            claude = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
            codex = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))
            agy = json.loads((root / ".agents/hooks.json").read_text(encoding="utf-8"))
            self.assertEqual("PreCompact" in claude["hooks"], bool(modules))
            commands = re.findall(r'"command": "((?:[^"\\]|\\.)*)"', json.dumps([claude, codex]))
            commands = [(root, json.loads(f'"{c}"')) for c in commands]
            commands += [(root / ".agents", json.loads(f'"{c}"')) for c in re.findall(r'"command": "((?:[^"\\]|\\.)*)"', json.dumps(agy))]
            self.assertGreaterEqual(len(commands), 7)
            for cwd, command in commands:
                payload = "{}" if "guard" not in command else '{"tool_name": "Read", "toolCall": {"name": "view_file"}}'
                out = sh(cwd, "sh", "-c", f"printf '%s' '{payload}' | {command}", check=False, CLAUDE_PROJECT_DIR=str(root))
                self.assertEqual(out.returncode, 0, f"{command}\n{out.stderr}")
            tomllib.loads((root / ".codex/config.toml").read_text(encoding="utf-8"))
            rules = (root / ".codex/rules/default.rules").read_text(encoding="utf-8")
            self.assertEqual("--tags" in rules, bool(modules))
            compile(rules, "default.rules", "exec")  # the rules format is a subset of Python calls

    def test_ci_runs_the_projects_own_checks(self):
        root = render(("github", "security"), stack="node")
        ci = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("- run: make setup", ci)
        self.assertIn("- run: make verify", ci)
        self.assertIn("setup-node", ci)
        self.assertIn(". security/scanners.env", ci)
        self.assertIn("group: ci-${{ github.ref }}", ci)
        bare = (render(("github",)) / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("scanners", bare)


class UpdateTests(unittest.TestCase):
    OWNED = ("README.md", "mk/project.mk", "docs/brief.md", "docs/tasks/0001-mine.md", "docs/adr/0001-mine.md", ".env.example")

    def test_update_keeps_project_files_and_brings_new_template_files(self):
        old = temp_dir() / "scaffold"
        shutil.copytree(template_repo(), old, symlinks=True)
        root = render(stack="docs", src=old)
        for name in self.OWNED:
            with open(root / name, "a", encoding="utf-8") as handle:
                handle.write(f"\n# mine: {name}\n")
        (root / "docs/tasks/0001-mine.md").write_text("mine\n", encoding="utf-8")
        toml = root / "project.toml"
        toml.write_text(toml.read_text().replace('blocked_make_targets = ["nuke-prod", "destroy-prod"]', 'blocked_make_targets = ["wipe"]'), encoding="utf-8")
        agents = root / "AGENTS.md"
        agents.write_text(agents.read_text() + "\nUse tabs in Go files.\n", encoding="utf-8")
        sh(root, "git", "add", "-A")
        sh(root, "git", "commit", "-qm", "my work")
        before = {name: (root / name).read_bytes() for name in self.OWNED}

        for name in ("README.md.jinja", "mk/project.mk.jinja", "docs/brief.md.jinja", ".env.example", "Makefile"):
            with open(old / "template" / name, "a", encoding="utf-8") as handle:
                handle.write("\n# from the new template\n")
        source = old / "template/AGENTS.md.jinja"
        source.write_text(source.read_text().replace("## Commands\n", "## Commands\n\nNew advice.\n"), encoding="utf-8")
        release(old, "v1.1.0")
        sh(root, "copier", "update", "-q", "--defaults")

        self.assertEqual({name: (root / name).read_bytes() for name in self.OWNED}, before)
        self.assertIn("# from the new template", (root / "Makefile").read_text())
        self.assertIn('["wipe"]', toml.read_text())
        self.assertIn("New advice.", agents.read_text())
        self.assertIn("Use tabs in Go files.", agents.read_text())
        self.assertIn("_commit: v1.1.0", (root / ".copier-answers.yml").read_text())
        self.assertTrue((root / ".claude/skills/deliver").is_symlink())
        self.assertEqual(sh(root, "git", "grep", "-l", "<<<<<<<", check=False).stdout, "")

    def test_a_module_can_be_added_and_removed_later(self):
        root = render(stack="docs")
        sh(root, "copier", "update", "-q", "--defaults", "--data", 'modules=["sprint"]')
        self.assertTrue((root / "docs/sprints.md").is_file())
        self.assertTrue((root / "mk/modules/sprint.mk").is_file())
        self.assertIn('modules = ["sprint"]', (root / "project.toml").read_text())
        out = sh(root, "make", "verify", check=False)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        sh(root, "git", "add", "-A")
        sh(root, "git", "commit", "-qm", "add sprint")
        sh(root, "copier", "update", "-q", "--defaults", "--data", "modules=[]")
        self.assertFalse((root / "mk/modules/sprint.mk").exists())
        self.assertRegex(sh(root, "python3", "scripts/doctor.py", check=False).stdout, r"(?m)^PASS  modules\s+core only")


if __name__ == "__main__":
    unittest.main()
