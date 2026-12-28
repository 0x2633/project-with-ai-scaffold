#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Fail on relative links in Markdown files that point at nothing.

Agents follow the links in AGENTS.md and docs/ literally, so a dead one sends
them looking for a file that does not exist. Checks every Markdown file git can
see (tracked, or new and not ignored). Web links, anchors within a file, and
anything inside code are left alone.

Usage: python3 scripts/check_docs.py [--exclude GLOB ...]
"""

from __future__ import annotations

import argparse
from fnmatch import fnmatch
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
CODE_SPAN = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")
INLINE_LINK = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]*>|(?:[^()\s]|\([^()\s]*\))+)")
REFERENCE = re.compile(r"^\s{0,3}\[(?!\^)[^\]]+\]:\s*(<[^>]*>|\S+)")
EXTERNAL = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|//|#)")


def markdown_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.md"],
        cwd=str(root),
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", errors="replace")
    return sorted({f for f in out.split("\0") if f and (root / f).is_file() and not (root / f).is_symlink()})


def links(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        mark = FENCE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence):
                fence = ""
            continue
        if mark:
            fence = mark.group(1)
            continue
        line = CODE_SPAN.sub("", line)
        targets = INLINE_LINK.findall(line) + REFERENCE.findall(line)
        found += [(number, t[1:-1] if t.startswith("<") else t) for t in targets]
    return found


def dead_links(root: Path, name: str) -> list[str]:
    problems = []
    for number, target in links((root / name).read_text(encoding="utf-8", errors="replace")):
        if EXTERNAL.match(target):
            continue
        path = unquote(target.split("#", 1)[0].split("?", 1)[0])
        if not path:
            continue
        base = root if path.startswith("/") else (root / name).parent
        if not os.path.exists(base / path.lstrip("/")):
            problems.append(f"{name}:{number}: no such file: {target}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check relative links in Markdown files.")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="Skip matching paths.")
    args = parser.parse_args(argv)
    try:
        names = [f for f in markdown_files(ROOT) if not any(fnmatch(f, g) for g in args.exclude)]
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"FAIL  docs: cannot list files with git ({type(exc).__name__})\n      FIX: Run it inside the git repository", file=sys.stderr)
        return 1
    problems = [p for name in names for p in dead_links(ROOT, name)]
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"FAIL  docs: {len(problems)} dead link(s)\n      FIX: Correct the path or remove the link", file=sys.stderr)
        return 1
    if not names:
        print("FAIL  docs: no Markdown files found, so nothing was checked", file=sys.stderr)
        return 1
    print(f"PASS  docs: links in {len(names)} Markdown file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
