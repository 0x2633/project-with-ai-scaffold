# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Tell the project's own source files from the scaffold's scripts.

The scaffold's scripts are tested in its own repository. A check that saw only
them has not checked this project.
"""

from __future__ import annotations

from pathlib import Path
import subprocess

SCAFFOLD_DIRS = ("scripts/lib/", "scripts/guards/")
SCAFFOLD_FILES = frozenset(
    f"scripts/{name}.py"
    for name in (
        "bump_version",
        "check_docs",
        "check_security_gate",
        "compact_handoff",
        "doctor",
        "gen_checklist",
        "gen_roadmap",
        "guard_bash",
        "run_check",
        "security_scan",
        "sync_labels",
        "tasks",
    )
)


def is_scaffold_file(path: str) -> bool:
    return path in SCAFFOLD_FILES or path.startswith(SCAFFOLD_DIRS)


def has_own_source(root: Path, extensions: tuple[str, ...]) -> bool:
    """Does the project have a source file of its own? Files that git ignores do not count."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=str(root),
        capture_output=True,
        check=False,
    )
    if out.returncode:  # not a git repository yet
        files = [p.relative_to(root).as_posix() for p in root.rglob("*") if not p.is_symlink()]
    else:
        files = out.stdout.decode("utf-8", errors="replace").split("\0")
    return any(f.endswith(extensions) and not is_scaffold_file(f) and (root / f).is_file() for f in files)
