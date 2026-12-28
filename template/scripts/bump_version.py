#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Cross-platform version bumper and release commit/tag helper.

Reads and updates the configured version file in project.toml without
re-serializing JSON/TOML/YAML (preserving formatting and comments), runs
optional pre_bump_cmd / post_bump_cmd hooks, inserts a git-cliff section
into CHANGELOG.md under `## [Unreleased]`, commits `chore(release): v<NEW>`,
and creates lightweight tag `v<NEW>`.

Usage:
  python3 scripts/bump_version.py {major,minor,patch,build} [--dry-run]
  python3 scripts/bump_version.py --print-current
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from lib.project_config import ProjectConfig, find_repo_root, load_config

BUMP_TYPES = ("major", "minor", "patch", "build")
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
SEMVER_BUILD_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)\+(\d+)$")
GIT_CLIFF_NPX = ("npx", "--yes", "--prefer-offline", "git-cliff@2.14.2")
UNRELEASED_RE = re.compile(r"^## \[Unreleased\]\s*$", re.MULTILINE)
TOML_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
TOML_VERSION_RE = re.compile(r'^(\s*version\s*=\s*(["\']))(?P<version>[^"\']+)(\2.*)$')
YAML_VERSION_RE = re.compile(r"^(\s*version\s*:\s*)(?P<version>[^\s#]+)(.*)$")
JSON_KEY_VERSION_RE = re.compile(r'^(\s*"version"\s*:\s*")(?P<version>[^"]+)(".*)$')


class BumpError(Exception):
    """Raised when version reading, calculation, or bumping fails."""


def _find_json_top_level_version_span(text: str) -> tuple[int, int, str]:
    """Locate the top-level "version": "..." value span in formatted or minified JSON."""
    n = len(text)
    depth = 0
    i = 0
    expect_key = False
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "{":
            depth += 1
            expect_key = depth == 1
            i += 1
            continue
        if ch == "}":
            depth -= 1
            expect_key = False
            i += 1
            continue
        if ch == "," and depth == 1:
            expect_key = True
            i += 1
            continue
        if ch == '"':
            # Parse JSON string literal and keep raw character span.
            start = i + 1
            j = start
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    break
                j += 1
            if j >= n:
                break
            token = text[start:j]
            i = j + 1
            if depth == 1 and expect_key:
                expect_key = False
                k = i
                while k < n and text[k] in " \t\r\n":
                    k += 1
                if k < n and text[k] == ":":
                    k += 1
                    while k < n and text[k] in " \t\r\n":
                        k += 1
                    if token == "version" and k < n and text[k] == '"':
                        val_start = k + 1
                        val_end = val_start
                        while val_end < n:
                            if text[val_end] == "\\":
                                val_end += 2
                                continue
                            if text[val_end] == '"':
                                break
                            val_end += 1
                        if val_end < n:
                            return (val_start, val_end, text[val_start:val_end])
            continue
        if depth == 1:
            expect_key = False
        i += 1
    raise BumpError('Could not locate top-level "version" field in package.json.')


def _find_toml_version_span(text: str, sections: tuple[str, ...]) -> tuple[int, int, str]:
    """Locate `version = "..."` inside one of the target TOML tables."""
    for target in sections:
        current_section = ""
        offset = 0
        for line in text.splitlines(keepends=True):
            stripped = line.rstrip("\r\n")
            sec_match = TOML_SECTION_RE.match(stripped)
            if sec_match:
                current_section = sec_match.group(1).strip()
            elif current_section == target:
                v_match = TOML_VERSION_RE.match(stripped)
                if v_match:
                    return (
                        offset + v_match.start("version"),
                        offset + v_match.end("version"),
                        v_match.group("version"),
                    )
            offset += len(line)
    raise BumpError(f"Could not locate version field under [{'] or ['.join(sections)}].")


def _find_plain_version_span(text: str) -> tuple[int, int, str]:
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped:
            start = offset + line.index(stripped)
            return start, start + len(stripped), stripped
        offset += len(line)
    raise BumpError("Version file is empty.")


def _find_yaml_version_span(text: str) -> tuple[int, int, str]:
    offset = 0
    for line in text.splitlines(keepends=True):
        match = YAML_VERSION_RE.match(line.rstrip("\r\n"))
        if match:
            return (
                offset + match.start("version"),
                offset + match.end("version"),
                match.group("version"),
            )
        offset += len(line)
    raise BumpError("Could not locate top-level `version:` line in pubspec.yaml.")


def _find_regex_version_span(text: str, pattern: str) -> tuple[int, int, str]:
    match = re.compile(pattern, re.MULTILINE).search(text)
    if not match:
        raise BumpError(f"Version regex did not match: {pattern!r}")
    try:
        value = match.group("version")
        return match.start("version"), match.end("version"), value
    except IndexError as exc:
        raise BumpError("Version regex must define named group (?P<version>...)") from exc


def _version_span(text: str, cfg: ProjectConfig) -> tuple[int, int, str]:
    fmt = cfg.version.format
    if fmt == "plain":
        return _find_plain_version_span(text)
    if fmt == "package.json":
        return _find_json_top_level_version_span(text)
    if fmt == "pyproject.toml":
        return _find_toml_version_span(text, ("project", "tool.poetry"))
    if fmt == "cargo.toml":
        return _find_toml_version_span(text, ("package",))
    if fmt == "pubspec.yaml":
        return _find_yaml_version_span(text)
    if fmt == "regex":
        return _find_regex_version_span(text, cfg.version.regex)
    raise BumpError(f"Unsupported [version].format: {fmt!r}")


def read_version(root: Path, cfg: ProjectConfig) -> str:
    """Read the current version string from the configured version file."""
    path = root / cfg.version.file
    if not path.is_file():
        raise BumpError(f"Version file not found: {path}")
    text = path.read_text(encoding="utf-8")
    _, _, version = _version_span(text, cfg)
    return version


def compute_next_version(current: str, bump_type: str, scheme: str) -> str:
    """Compute the next version string for the given bump type and scheme."""
    if bump_type not in BUMP_TYPES:
        raise BumpError(f"Invalid bump type {bump_type!r}; expected one of {', '.join(BUMP_TYPES)}.")
    if scheme == "semver":
        if bump_type == "build":
            raise BumpError("Cannot bump 'build' when [version].scheme = 'semver'.")
        match = SEMVER_RE.fullmatch(current.strip())
        if not match:
            raise BumpError(f"Current version {current!r} does not match semver (X.Y.Z).")
        major, minor, patch = (int(g) for g in match.groups())
        if bump_type == "major":
            return f"{major + 1}.0.0"
        if bump_type == "minor":
            return f"{major}.{minor + 1}.0"
        return f"{major}.{minor}.{patch + 1}"
    if scheme == "semver+build":
        match = SEMVER_BUILD_RE.fullmatch(current.strip())
        if not match:
            raise BumpError(f"Current version {current!r} does not match semver+build (X.Y.Z+N).")
        major, minor, patch, build = (int(g) for g in match.groups())
        if bump_type == "major":
            major, minor, patch = major + 1, 0, 0
        elif bump_type == "minor":
            minor, patch = minor + 1, 0
        elif bump_type == "patch":
            patch += 1
        return f"{major}.{minor}.{patch}+{build + 1}"
    raise BumpError(f"Unsupported [version].scheme: {scheme!r}")


def write_version(root: Path, cfg: ProjectConfig, new_version: str) -> Path:
    """Update the configured version file in place without altering surrounding formatting."""
    path = root / cfg.version.file
    if not path.is_file():
        raise BumpError(f"Version file not found: {path}")
    text = path.read_text(encoding="utf-8")
    start, end, _ = _version_span(text, cfg)
    updated = text[:start] + new_version + text[end:]
    path.write_text(updated, encoding="utf-8")
    return path


def _run_hook(cmd: str, label: str, root: Path) -> None:
    if not cmd.strip():
        return
    print(f"==> Running {label}: {cmd}")
    proc = subprocess.run(cmd, shell=True, cwd=str(root), check=False)
    if proc.returncode != 0:
        raise BumpError(f"{label} exited with code {proc.returncode}: {cmd}")


def _git_cliff_cmd() -> list[str]:
    binary = shutil.which("git-cliff")
    if binary:
        return [binary]
    return list(GIT_CLIFF_NPX)


def _generate_changelog_section(root: Path, new_version: str) -> str:
    cmd = [*_git_cliff_cmd(), "--unreleased", "--tag", f"v{new_version}", "--strip", "all"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise BumpError(f"git-cliff (and npx fallback) not found: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise BumpError(f"git-cliff failed ({proc.returncode}): {detail}")
    return proc.stdout.strip()


def _insert_changelog_section(changelog_path: Path, section: str) -> None:
    text = changelog_path.read_text(encoding="utf-8")
    match = UNRELEASED_RE.search(text)
    if not match:
        raise BumpError(f"{changelog_path} has no '## [Unreleased]' heading to insert under.")
    insert_at = match.end()
    addition = f"\n\n{section}" if section else ""
    updated = text[:insert_at] + addition + text[insert_at:]
    changelog_path.write_text(updated, encoding="utf-8")


def _run_git(root: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise BumpError(f"git {' '.join(args)} failed ({proc.returncode}): {detail}")


def _commit(root: Path, ref: str) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip()


def check_tag(root: Path, cfg: ProjectConfig, version: str) -> tuple[str, str]:
    """(branch, tag ref) when both point at HEAD; anything else is not the release that was checked."""
    branch, tag, head = cfg.project.default_branch, f"v{version}", _commit(root, "HEAD")
    if _commit(root, f"refs/tags/{tag}") != head:
        raise BumpError(f"tag {tag} does not point at HEAD; run make bump-<level> first.")
    if _commit(root, f"refs/heads/{branch}") != head:
        raise BumpError(f"{branch} is not at the release commit; release from {branch}.")
    return branch, f"refs/tags/{tag}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bump project version and create release commit/tag.")
    parser.add_argument("bump_type", nargs="?", choices=BUMP_TYPES, help="Version component to bump.")
    parser.add_argument("--print-current", action="store_true", help="Print current version and exit.")
    parser.add_argument("--check-tag", action="store_true", help="Check that the release tag and branch are at HEAD.")
    parser.add_argument("--push", action="store_true", help="Check the same, then push the branch and that one tag.")
    parser.add_argument("--dry-run", action="store_true", help="Show planned changes without writing or committing.")
    args = parser.parse_args(argv)

    if not (args.print_current or args.check_tag or args.push or args.bump_type):
        parser.error("Provide a bump type (major, minor, patch, build) or --print-current.")

    root = find_repo_root()
    try:
        cfg = load_config(root)
        current = read_version(root, cfg)
        if args.print_current:
            print(current)
            return 0
        if args.check_tag or args.push:
            branch, tag_ref = check_tag(root, cfg, current)
            if args.push:
                _run_git(root, "push", "origin", branch, tag_ref)
                print(f"==> Pushed {branch} and {tag_ref}")
            else:
                print(f"==> {tag_ref} and {branch} are at HEAD")
            return 0

        new_version = compute_next_version(current, args.bump_type, cfg.version.scheme)
        changelog_path = root / "CHANGELOG.md"

        if args.dry_run:
            print(f"Dry-run: {cfg.version.file} ({cfg.version.format}, {cfg.version.scheme})")
            print(f"  {current} -> {new_version}")
            print(f"  tag: v{new_version}")
            print(f"  commit: chore(release): v{new_version}")
            if cfg.version.pre_bump_cmd.strip():
                print(f"  pre_bump_cmd: {cfg.version.pre_bump_cmd}")
            if cfg.version.post_bump_cmd.strip():
                print(f"  post_bump_cmd: {cfg.version.post_bump_cmd}")
            return 0

        if not changelog_path.is_file():
            raise BumpError(f"CHANGELOG.md not found at {changelog_path}.")
        if not UNRELEASED_RE.search(changelog_path.read_text(encoding="utf-8")):
            raise BumpError(f"{changelog_path} has no '## [Unreleased]' heading to insert under.")

        _run_hook(cfg.version.pre_bump_cmd, "pre_bump_cmd", root)
        section = _generate_changelog_section(root, new_version)

        print(f"==> Bumping version: {current} -> {new_version} ({cfg.version.file})")
        write_version(root, cfg, new_version)
        _insert_changelog_section(changelog_path, section)
        written = [cfg.version.file, "CHANGELOG.md"]
        if cfg.version.file == "pyproject.toml" and (root / "uv.lock").is_file():
            # uv.lock records this project's version too; left behind, `uv run --locked` refuses to run.
            _run_hook("uv lock", "lockfile update", root)
            written.append("uv.lock")
        _run_hook(cfg.version.post_bump_cmd, "post_bump_cmd", root)

        _run_git(root, "add", *written)
        _run_git(root, "commit", "-m", f"chore(release): v{new_version}")
        _run_git(root, "tag", f"v{new_version}")
        print(f"==> Created release commit and tag v{new_version}")
        return 0
    except (BumpError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
