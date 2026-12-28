"""Create real projects from the template, the way a user does."""

from __future__ import annotations

import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from paths import SCAFFOLD

ALL_MODULES = ("security", "release", "github", "review", "sprint", "inception", "agent-ops", "cloud-firebase")
GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def sh(cwd: Path, *cmd: str, check: bool = True, **env: str) -> subprocess.CompletedProcess:
    # Git settings injected through the environment could send a test's push to a real host.
    outer = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, env={**outer, **GIT_ENV, **env}, check=False)
    if check and proc.returncode:
        raise AssertionError(f"{' '.join(cmd)} exited {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return proc


def temp_dir() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="scaffold-test-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    return folder


@lru_cache(maxsize=1)
def template_repo() -> Path:
    """The working tree as a tagged repository, so uncommitted changes are tested too."""
    repo = temp_dir() / "scaffold"
    repo.mkdir()
    shutil.copy(SCAFFOLD / "copier.yml", repo)
    shutil.copytree(SCAFFOLD / "template", repo / "template", symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
    sh(repo, "git", "init", "-q", "-b", "main")
    release(repo, "v1.0.0")
    return repo


def release(repo: Path, tag: str) -> None:
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", tag)
    sh(repo, "git", "tag", tag)


def render(modules=(), stack="other", harnesses=("claude", "codex", "antigravity"), src: Path | None = None, **answers) -> Path:
    """A new project with one commit."""
    target = temp_dir() / "project"
    data = {
        "project_name": "Demo",
        "description": "A demo project",
        "stack": stack,
        "modules": json.dumps(list(modules)),
        "harnesses": json.dumps(list(harnesses)),
        **answers,
    }
    flags = [f for key, value in data.items() for f in ("--data", f"{key}={value}")]
    sh(SCAFFOLD, "copier", "copy", "-q", "--defaults", *flags, str(src or template_repo()), str(target))
    sh(target, "git", "init", "-q", "-b", "main")
    sh(target, "git", "add", "-A")
    sh(target, "git", "commit", "-qm", "Start from the scaffold")
    return target


@lru_cache(maxsize=1)
def full_project() -> Path:
    """Shared by read-only tests; do not change it."""
    return render(ALL_MODULES, repo="acme/demo")
