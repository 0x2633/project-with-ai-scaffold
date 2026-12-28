#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Pre-release security gate: every release batch must be security reviewed.

Reads configuration strictly from HEAD:project.toml (``load_config(root, from_head=True)``)
so uncommitted edits cannot weaken the gate.

  python3 scripts/check_security_gate.py [--root <repo>]

origin must match ``[project].repo``, and the clone must not be shallow. The
base is the newest ``v*`` tag on origin that is HEAD or an ancestor of it; before
the first release it is ``initial``, so that review covers every file.
Starting there, committed ``Security gate: PASS <base>..<end>`` lines in
``security_report/*.md`` (excluding ``TEMPLATE.md``) are chained towards HEAD.
Any non-exempt path changed after the last reviewed commit fails the gate.

FAIL lines fail closed: a line that reads as a FAIL gate line in the wrong
shape is an error. A ``FAIL B..E`` line written in commit F (via git blame)
voids a ``PASS S..T`` whose end lies in ``(B, E]``, or whose range shares a
commit with ``B..E`` while T is not F or after it. Lines inside code fences
and HTML comment blocks never count as verdicts; malformed blocks or FAIL-like
text with a real range inside blocks fail closed.

Read-only: runs git and modifies nothing.
"""

from __future__ import annotations

import argparse
from collections import namedtuple
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import unicodedata

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.lib.project_config import ProjectConfig, load_config  # noqa: E402

Result = namedtuple("Result", "status name detail fix")
Reading = namedtuple("Reading", "lines hidden exposed broken")


class GateLine(namedtuple("GateLine", "path number text verdict base end")):
    @property
    def where(self) -> str:
        return f"{self.path}:{self.number}"


NAME = "security gate"
INITIAL = "initial"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's fixed id for "no files"
GIT_TIMEOUT = 60
LS_REMOTE_TIMEOUT = 30
# Never wait on a password or host-key prompt: fail instead.
LS_REMOTE_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}

GATE_LINE = re.compile(r"^Security gate: (PASS|FAIL) (\S+)\.\.(\S+)\s*$")
# Matches text that reads as a FAIL gate line after NFKC, backtick and markup removal.
NEAR_MISS_FAIL = re.compile(r"security\s+gate.*fail|fail.*security\s+gate", re.IGNORECASE)
# Same text followed by a non-placeholder range: a real verdict swallowed by a block.
FAIL_VERDICT = re.compile(r"security\s+gate.*fail.*[^\s.<>]\.\.[^\s.<>]", re.IGNORECASE)
MARKUP = str.maketrans("", "", "*_~|")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
HTML_COMMENT_START = re.compile(r"^ {0,3}<!--")
HTML_TAG_START = re.compile(r"^ {0,3}<(?:[?!]|/?[A-Za-z][A-Za-z0-9-]*(?:[\s/>]|$))")
URL_CREDENTIALS = re.compile(r"(://)[^/]*@")
BLAME_HEADER = re.compile(r"^([0-9a-f]{40,64}) ([0-9]+) ([0-9]+)(?: [0-9]+)?$")
VERSION_TAG = re.compile(r"^v[0-9][0-9A-Za-z.+-]*$")
SPRINT_TAG = re.compile(r"^sprint-[0-9A-Za-z.+-]+$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
BUILD_NUMBER = re.compile(r"\+([0-9]+)$")
SEMVER_LIKE = re.compile(r"^\d+\.\d+\.\d+(?:[+-][0-9A-Za-z.-]+)?$")
JSON_VERSION_LINE = re.compile(r'^\s*"version"\s*:\s*"[^"]+"\s*,?\s*$')
TOML_VERSION_LINE = re.compile(r'^\s*version\s*=\s*["\'][^"\']+["\']\s*$')

REPORT_DIR = "security_report/"
TEMPLATE = "security_report/TEMPLATE.md"
MAX_LISTED = 20


def official_origin_pattern(repo_slug: str) -> re.Pattern[str]:
    """Build a full-match regex for official GitHub origin URLs."""
    escaped = re.escape(repo_slug)
    return re.compile(
        rf"(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/){escaped}(?:\.git)?/?",
        re.IGNORECASE,
    )


def git_runner(cmd, cwd, env=None, timeout=None):
    """Run a command; return (exit code, stdout, stderr) without raising."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env={**os.environ, **(env or {})},
            capture_output=True,
            timeout=timeout or GIT_TIMEOUT,
        )
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout or GIT_TIMEOUT} s"
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


class Git:
    def __init__(self, root, run):
        self.root = root
        self.run = run

    def __call__(self, *args, env=None, timeout=None):
        return self.run(["git", *args], self.root, env=env, timeout=timeout)

    def out(self, *args):
        code, stdout, _ = self(*args)
        return stdout if code == 0 else None

    def commit(self, rev):
        out = self.out("rev-parse", "--verify", "-q", "--end-of-options", f"{rev}^{{commit}}")
        return out.strip() if out else None

    def is_ancestor(self, older, newer):
        if INITIAL in (older, newer):
            return older == INITIAL
        return older == newer or self("merge-base", "--is-ancestor", older, newer)[0] == 0


class GateError(Exception):
    def __init__(self, detail: str, fix: str):
        super().__init__(detail)
        self.detail = detail
        self.fix = fix


def tree(ref: str) -> str:
    """INITIAL is not a commit; for diffs it stands for a tree with no files."""
    return EMPTY_TREE if ref == INITIAL else ref


def short(sha: str) -> str:
    return sha[:12]


def origin_tags(git: Git) -> dict[str, str]:
    """{tag name: commit sha} for every v* and sprint-* tag on origin; annotated tags peeled."""
    code, stdout, stderr = git(
        "ls-remote",
        "--tags",
        "origin",
        "refs/tags/v*",
        "refs/tags/sprint-*",
        env=LS_REMOTE_ENV,
        timeout=LS_REMOTE_TIMEOUT,
    )
    if code != 0:
        reason = (stderr.strip().splitlines() or [f"exit {code}"])[-1]
        raise GateError(
            f"cannot list the released tags on origin ({reason})",
            "Check the network and the git credentials for origin, then run it again",
        )
    tags, peeled = {}, {}
    for line in stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if not ref.startswith("refs/tags/"):
            continue
        name = ref[len("refs/tags/") :]
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            tags[name] = sha
    tags.update(peeled)
    return tags


def build_number(name: str) -> int:
    match = BUILD_NUMBER.search(name)
    return int(match.group(1)) if match else -1


def choose_base(git: Git, released: dict[str, str], head: str) -> tuple[str, str]:
    """The topologically newest released tag that is HEAD or an ancestor of it.

    Before the first release there is no tag to start from. The base is then
    INITIAL, the empty state before the first commit, so the review has to
    cover the whole repository. Any v* tag on origin ends this case.
    """
    if not released:
        return INITIAL, INITIAL
    candidates: dict[str, list[str]] = {}
    for name, sha in released.items():
        if git("cat-file", "-e", f"{sha}^{{commit}}")[0] == 0 and git.is_ancestor(sha, head):
            candidates.setdefault(sha, []).append(name)
    if not candidates:
        raise GateError(
            "no v* tag on origin is HEAD or an ancestor of HEAD",
            "Release from a branch that contains the last release (merge the default branch)",
        )
    shas = list(candidates)
    newest = [s for s in shas if not any(o != s and git.is_ancestor(s, o) for o in shas)]
    sha = max(newest, key=lambda s: max(build_number(n) for n in candidates[s]))
    name = max(candidates[sha], key=build_number)
    return name, sha


def split_code_spans(line: str):
    parts, plain, spans, i = [], [], 0, 0
    while i < len(line):
        if line[i] != "`":
            plain.append(line[i])
            i += 1
            continue
        j = i
        while j < len(line) and line[j] == "`":
            j += 1
        k, close = j, None
        while k < len(line):
            if line[k] != "`":
                k += 1
                continue
            m = k
            while m < len(line) and line[m] == "`":
                m += 1
            if m - k == j - i:
                close = m
                break
            k = m
        if close is None:
            plain.append(line[i:j])
            i = j
        else:
            if plain:
                parts.append((None, "".join(plain)))
                plain = []
            parts.append((spans, line[j:k]))
            spans += 1
            i = close
    if plain:
        parts.append((None, "".join(plain)))
    return parts


def strip_code_spans(line: str) -> str:
    return "".join(text for span, text in split_code_spans(line) if span is None)


def without_markup(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("`", "").translate(MARKUP)


def fail_like(text: str) -> bool:
    return bool(NEAR_MISS_FAIL.search(without_markup(text)))


def fail_verdict(text: str) -> bool:
    return bool(FAIL_VERDICT.search(without_markup(text)))


def near_miss_fail(line: str) -> bool:
    match = GATE_LINE.match(line)
    if match and match.group(1) == "FAIL":
        return False
    return fail_like(line)


def is_report(path: str) -> bool:
    name = path[len(REPORT_DIR) :] if path.startswith(REPORT_DIR) else ""
    return bool(name) and "/" not in name and name.endswith(".md") and path != TEMPLATE


def fence_open(line: str):
    match = FENCE.match(line)
    if not match:
        return None
    if match.group(1)[0] == "`" and "`" in match.group(2):
        return None
    return (match.group(1)[0], len(match.group(1)))


def fence_closes(line: str, fence) -> bool:
    match = FENCE.match(line)
    return (
        bool(match)
        and match.group(1)[0] == fence[0]
        and len(match.group(1)) >= fence[1]
        and not match.group(2).strip(" \t")
    )


def leaves_comment_open(text: str) -> bool:
    start = text.rfind("<!--")
    return start >= 0 and "-->" not in text[start + 2 :]


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def classify(text: str) -> Reading:
    """Classify lines inside code fences / HTML comments; refuse ambiguous blocks."""
    lines, hidden, exposed, broken = re.split(r"\r\n|\r|\n", text), set(), {}, set()
    start = fence = None
    for index, line in enumerate(lines):
        opens = start is None
        if opens:
            fence = fence_open(line)
            if not fence and not HTML_COMMENT_START.match(line):
                if HTML_TAG_START.match(line) or leaves_comment_open(strip_code_spans(line)):
                    broken.add(index)
                continue
            start = index
        hidden.add(index)
        if fence:
            if opens or not fence_closes(line, fence):
                inner = None if opens else fence_open(line)
                if inner and inner[0] == fence[0] and inner[1] >= fence[1]:
                    broken.add(start)
                continue
        else:
            close = line.find("-->", line.index("<!--") + 2 if opens else 0)
            if close < 0:
                if "<base>..<end>" not in line:
                    exposed[index] = line
                continue
            exposed[index] = line[close + 3 :]
            if leaves_comment_open(exposed[index]):
                broken.add(index)
        margin = indent(lines[start])
        if margin and any(
            row.strip() and (indent(row) < margin or fail_like(row))
            for row in lines[start : index + 1]
        ):
            broken.add(start)
        start = None
    if start is not None:
        broken.add(start)
    return Reading(lines, hidden, exposed, sorted(broken))


def report_lines(git: Git):
    out = git.out("ls-tree", "-z", "--name-only", "HEAD", "--", REPORT_DIR)
    paths = sorted(p for p in (out or "").split("\0") if p.endswith(".md") and p != TEMPLATE)
    lines, ignored, near_misses, broken = [], [], [], []
    for path in paths:
        reading = classify(git.out("show", f"HEAD:{path}") or "")
        broken += [f"{path}:{index + 1}" for index in reading.broken]
        for index, line in enumerate(reading.lines):
            where = f"{path}:{index + 1}"
            match = GATE_LINE.match(line)
            if index in reading.hidden:
                if fail_like(reading.exposed.get(index, "")) or fail_verdict(line):
                    near_misses.append(where)
                elif match:
                    ignored.append(where)
            elif near_miss_fail(line):
                near_misses.append(where)
            elif match:
                lines.append(GateLine(path, index + 1, line, *match.groups()))
    return lines, ignored, near_misses, broken


def blame(git: Git, path: str):
    code, stdout, stderr = git("blame", "--line-porcelain", "--ignore-revs-file=", "HEAD", "--", path)
    if code != 0:
        reason = (stderr.strip().splitlines() or [f"exit {code}"])[-1]
        raise GateError(
            f"git blame of {path} failed ({reason})",
            "The FAIL lines' commits cannot be found without it: run git status and git fsck, then retry",
        )
    lines, header, filename = {}, None, None
    for row in stdout.splitlines():
        if row.startswith("\t"):
            if header:
                lines[header[2]] = (header[0], header[1], filename)
            header, filename = None, None
        elif header is None:
            match = BLAME_HEADER.match(row)
            if match:
                header = (match.group(1), int(match.group(2)), int(match.group(3)))
        elif row.startswith("filename "):
            filename = row[len("filename ") :]
    return lines


def visible_when_written(git: Git, line: GateLine, commit: str, number: int, filename: str | None, written: dict) -> bool:
    if not filename or not is_report(filename):
        return False
    key = (commit, filename)
    if key not in written:
        code, stdout, stderr = git("show", f"{commit}:{filename}")
        if code != 0:
            reason = (stderr.strip().splitlines() or [f"exit {code}"])[-1]
            raise GateError(
                f"git show {short(commit)}:{filename} failed ({reason})",
                "Run git status and git fsck, then retry",
            )
        written[key] = classify(stdout)
    reading, index = written[key], number - 1
    if reading.broken or index in reading.hidden:
        return False
    return 0 <= index < len(reading.lines) and reading.lines[index] == line.text


def overlaps(git: Git, start: str, end: str, f_start: str, f_end: str) -> bool:
    code, stdout, stderr = git("merge-base", "--all", end, f_end)
    if code == 1 and not stdout.strip():
        return False
    if code == 0:
        code, stdout, stderr = git("rev-list", "-1", *stdout.split(), *(f"^{s}" for s in (start, f_start) if s != INITIAL))
        if code == 0:
            return bool(stdout.strip())
    reason = (stderr.strip().splitlines() or [f"exit {code}"])[-1]
    raise GateError(
        f"cannot compare ranges {short(start)}..{short(end)} and {short(f_start)}..{short(f_end)} ({reason})",
        "Run git status and git fsck, then retry",
    )


def resolve(git: Git, ref: str, tags: dict[str, str]) -> str | None:
    if ref == INITIAL:
        return INITIAL
    if SHA.match(ref):
        sha = git.commit(ref)
        return sha if sha and sha.startswith(ref) else None
    sha = tags.get(ref)
    sha = git.commit(sha) if sha else None
    local = git.commit(f"refs/tags/{ref}")
    return sha if sha and local in (None, sha) else None


def resolve_ranges(git: Git, lines: list[GateLine], tags: dict[str, str]):
    ranges, failed, unusable, errors, dead_fails, hidden_fails = [], [], [], [], [], []
    blames, written = {}, {}
    for line in lines:
        where, base, end = line.where, line.base, line.end
        base_ok = base == INITIAL or bool(VERSION_TAG.match(base) or SPRINT_TAG.match(base) or SHA.match(base))
        end_ok = bool(VERSION_TAG.match(end) or SHA.match(end))
        if not (base_ok and end_ok):
            errors.append(where)
            continue
        base_sha, end_sha = resolve(git, base, tags), resolve(git, end, tags)
        if line.verdict != "PASS":
            if not (base_sha and end_sha):
                dead_fails.append(where)
                continue
            if line.path not in blames:
                blames[line.path] = blame(git, line.path)
            commit, number, filename = blames[line.path].get(line.number, (None, 0, None))
            if not commit:
                raise GateError(
                    f"git blame names no commit for {where}",
                    "Run git status and git fsck, then retry",
                )
            if not visible_when_written(git, line, commit, number, filename, written):
                hidden_fails.append(f"{where} (written in {short(commit)})")
            failed.append((where, base_sha, end_sha, commit))
        elif base_sha and end_sha:
            ranges.append((where, base_sha, end_sha))
        else:
            unusable.append(where)
    valid, voiders = [], set()
    for where, start, end in ranges:
        voider = next(
            (
                (f_where, f_commit)
                for f_where, f_start, f_end, f_commit in failed
                if (end != f_start and git.is_ancestor(f_start, end) and git.is_ancestor(end, f_end))
                or (not git.is_ancestor(f_commit, end) and overlaps(git, start, end, f_start, f_end))
            ),
            None,
        )
        if voider:
            unusable.append(f"{where} (voided by the FAIL line at {voider[0]}, written in {short(voider[1])})")
            voiders.add(voider[1])
        else:
            valid.append((where, start, end))
    return valid, unusable, errors, dead_fails, hidden_fails, voiders


def changed_paths(git: Git, old: str, new: str) -> set[str]:
    out = git.out("diff", "--name-only", "-z", "--no-renames", tree(old), new)
    if out is None:
        raise GateError(f"git diff {short(old)} {short(new)} failed", "Run git status and git fsck, then retry")
    return {p for p in out.split("\0") if p}


def exempt_path(path: str, cfg: ProjectConfig) -> bool:
    return path.startswith(cfg.security.gate_exempt_dirs) or path in cfg.security.gate_exempt_files


def _pop_nested_str(data: dict, path: tuple[str, ...]) -> tuple[dict, bool]:
    cloned = copy.deepcopy(data)
    cursor = cloned
    for key in path[:-1]:
        node = cursor.get(key)
        if not isinstance(node, dict):
            return cloned, False
        cursor = node
    leaf = path[-1]
    if not isinstance(cursor.get(leaf), str):
        return cloned, False
    del cursor[leaf]
    return cloned, True


def _toml_version_only(old_text: str, new_text: str, candidate_paths: tuple[tuple[str, ...], ...]) -> bool:
    try:
        old_data = tomllib.loads(old_text)
        new_data = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError:
        return False
    for path in candidate_paths:
        old_stripped, old_ok = _pop_nested_str(old_data, path)
        new_stripped, new_ok = _pop_nested_str(new_data, path)
        if old_ok and new_ok and old_stripped == new_stripped:
            return True
    return False


def version_only(git: Git, old: str, new: str, cfg: ProjectConfig) -> bool:
    """True when cfg.version.file changed only its version field/line."""
    vfile = cfg.version.file
    vfmt = cfg.version.format
    out = git.out("diff", "-U0", "--no-renames", old, new, "--", vfile) or ""
    changes, in_hunk = [], False
    for line in out.splitlines():
        if line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line[:1] in ("+", "-"):
            changes.append(line)
    removed = [c for c in changes if c.startswith("-")]
    added = [c for c in changes if c.startswith("+")]
    if len(removed) != 1 or len(added) != 1:
        return False
    old_line = removed[0][1:]
    new_line = added[0][1:]
    old_text = git.out("show", f"{old}:{vfile}")
    new_text = git.out("show", f"{new}:{vfile}")
    if old_text is None or new_text is None:
        return False

    if vfmt == "plain":
        old_nonempty = [line.strip() for line in old_text.splitlines() if line.strip()]
        new_nonempty = [line.strip() for line in new_text.splitlines() if line.strip()]
        return (
            len(old_nonempty) == 1
            and len(new_nonempty) == 1
            and old_line.strip() == old_nonempty[0]
            and new_line.strip() == new_nonempty[0]
            and bool(SEMVER_LIKE.fullmatch(old_nonempty[0]))
            and bool(SEMVER_LIKE.fullmatch(new_nonempty[0]))
        )

    if vfmt == "package.json":
        if not (JSON_VERSION_LINE.match(old_line) and JSON_VERSION_LINE.match(new_line)):
            return False
        try:
            old_data = json.loads(old_text)
            new_data = json.loads(new_text)
        except ValueError:
            return False
        if not (isinstance(old_data, dict) and isinstance(new_data, dict)):
            return False
        old_stripped, old_ok = _pop_nested_str(old_data, ("version",))
        new_stripped, new_ok = _pop_nested_str(new_data, ("version",))
        return old_ok and new_ok and old_stripped == new_stripped

    if vfmt == "pyproject.toml":
        if not (TOML_VERSION_LINE.match(old_line) and TOML_VERSION_LINE.match(new_line)):
            return False
        return _toml_version_only(
            old_text,
            new_text,
            (("project", "version"), ("tool", "poetry", "version")),
        )

    if vfmt == "cargo.toml":
        if not (TOML_VERSION_LINE.match(old_line) and TOML_VERSION_LINE.match(new_line)):
            return False
        return _toml_version_only(
            old_text,
            new_text,
            (("package", "version"), ("workspace", "package", "version")),
        )

    if vfmt == "pubspec.yaml":
        for text in (old_text, new_text):
            if sum(1 for line in text.splitlines() if line.startswith("version:")) != 1:
                return False
        return old_line.startswith("version: ") and new_line.startswith("version: ")

    if vfmt == "regex":
        if not cfg.version.regex:
            return False
        pattern = re.compile(cfg.version.regex, re.MULTILINE)
        old_matches = list(pattern.finditer(old_text))
        new_matches = list(pattern.finditer(new_text))
        if len(old_matches) != 1 or len(new_matches) != 1:
            return False
        sentinel = "__VERSION_SENTINEL__"
        om, nm = old_matches[0], new_matches[0]
        old_norm = old_text[: om.start("version")] + sentinel + old_text[om.end("version") :]
        new_norm = new_text[: nm.start("version")] + sentinel + new_text[nm.end("version") :]
        return old_norm == new_norm

    return False


def lock_version_only(git: Git, old: str, new: str, path: str) -> bool:
    """True when uv.lock changed only the version it records for this repository's own packages."""

    def without_own_versions(ref: str):
        text = git.out("show", f"{ref}:{path}")
        try:
            data = tomllib.loads(text) if text is not None else None
        except tomllib.TOMLDecodeError:
            return None
        packages = data.get("package") if data else None
        if not isinstance(packages, list):
            return None
        for package in packages:
            source = package.get("source")
            if isinstance(source, dict) and source in ({"virtual": "."}, {"editable": "."}):
                package.pop("version", None)
        return data

    before, after = without_own_versions(old), without_own_versions(new)
    return before is not None and before == after


def release_only(git: Git, old: str, new: str, path: str, cfg: ProjectConfig) -> bool:
    """True when the change to this path is only what `make bump-*` writes."""
    if path == cfg.version.file:
        return version_only(git, old, new, cfg)
    return path == "uv.lock" and lock_version_only(git, old, new, path)


def skipped_changes(git: Git, start: str, reviewed: str, end: str, cfg: ProjectConfig) -> list[str]:
    before = {
        p
        for p in changed_paths(git, start, reviewed)
        if not exempt_path(p, cfg) and not release_only(git, start, reviewed, p, cfg)
    }
    after = {p for p in changed_paths(git, reviewed, end) if not exempt_path(p, cfg)}
    return sorted(before & after)


def chain(git: Git, base_sha: str, head: str, ranges, cfg: ProjectConfig):
    reviewed, used, skipped = base_sha, [], {}
    for _ in range(len(ranges)):
        steps = []
        for where, start, end in ranges:
            if not (
                end != reviewed
                and git.is_ancestor(start, reviewed)
                and git.is_ancestor(reviewed, end)
                and git.is_ancestor(end, head)
            ):
                continue
            if start != reviewed:
                paths = skipped_changes(git, start, reviewed, end, cfg)
                if paths:
                    skipped[where] = (reviewed, paths)
                    continue
            steps.append((where, end))
        if not steps:
            break
        where, end = next(
            ((w, e) for w, e in steps if all(git.is_ancestor(o, e) for _, o in steps)),
            steps[0],
        )
        reviewed = end
        used.append(where)
    return reviewed, used, {w: v for w, v in skipped.items() if w not in used}


def exempt(git: Git, path: str, reviewed: str, cfg: ProjectConfig) -> bool:
    return exempt_path(path, cfg) or release_only(git, reviewed, "HEAD", path, cfg)


def unreviewed_paths(git: Git, reviewed: str, cfg: ProjectConfig) -> list[str]:
    out = git.out("diff", "--name-only", "-z", "--no-renames", tree(reviewed), "HEAD")
    if out is None:
        raise GateError(
            f"git diff {short(reviewed)} HEAD failed",
            "Run git status and git fsck, then retry",
        )
    return [p for p in out.split("\0") if p and not exempt(git, p, reviewed, cfg)]


def check_origin(git: Git, official: re.Pattern[str], repo_slug: str) -> None:
    code, stdout, stderr = git("remote", "get-url", "origin")
    url = stdout.strip()
    if code != 0 or not url:
        reason = (stderr.strip().splitlines() or [f"exit {code}"])[-1]
        raise GateError(
            f"cannot read the URL of the origin remote ({reason})",
            f"Release from a clone of github.com/{repo_slug} whose origin is that repository: "
            "only its v* tags mark a release",
        )
    if not official.fullmatch(url):
        masked = URL_CREDENTIALS.sub(r"\1***@", url)
        raise GateError(
            f"origin is {masked}, not the official repository ({repo_slug})",
            f"Release from a clone of github.com/{repo_slug} whose origin is "
            f"git@github.com:{repo_slug}.git, ssh://git@github.com/{repo_slug}.git "
            f"or https://github.com/{repo_slug}.git",
        )


def check(root: str | Path, run=git_runner, official: re.Pattern[str] | None = None) -> Result:
    """Return one Result: PASS when everything since the last release was reviewed."""
    git = Git(str(root), run)
    try:
        head = git.commit("HEAD")
        if not head:
            raise GateError("HEAD is not a commit", "Run it inside the repository, on a branch with commits")
        code, stdout, _ = git("rev-parse", "--is-shallow-repository")
        if code != 0 or stdout.strip() != "false":
            raise GateError(
                "the repository is a shallow clone (or git cannot tell whether it is one)",
                "Run git fetch --unshallow, then run this again",
            )
        try:
            cfg = load_config(Path(root), from_head=True)
        except (OSError, ValueError) as exc:
            raise GateError(
                f"cannot load project.toml from HEAD ({exc})",
                "Commit a valid project.toml to HEAD before cutting a release",
            ) from exc
        if not cfg.project.repo:
            raise GateError(
                "[project].repo is not configured in HEAD:project.toml",
                'Set [project].repo = "owner/repo" in project.toml and commit it before cutting a release',
            )
        origin_re = official_origin_pattern(cfg.project.repo) if official is None else official
        check_origin(git, origin_re, cfg.project.repo)
        tags = origin_tags(git)
        released = {name: sha for name, sha in tags.items() if name.startswith("v")}
        base_name, base_sha = choose_base(git, released, head)
        lines, ignored, near_misses, broken = report_lines(git)
        if broken:
            raise GateError(
                "code fence or HTML that may start or end elsewhere for a reader: " + ", ".join(broken),
                "Close the block, or move it to the line start: put a longer fence around text that "
                "shows a fence and write <!-- or HTML tags in code spans",
            )
        if near_misses:
            raise GateError(
                "line that reads as a FAIL gate line but is not one: " + ", ".join(near_misses),
                "Write a FAIL gate line exactly as 'Security gate: FAIL <base>..<end>' at the line start, "
                "outside code fences and HTML comments; mention examples inside a code fence using "
                "<base>..<end> instead of a real range",
            )
        ranges, unusable, errors, dead_fails, hidden_fails, voiders = resolve_ranges(git, lines, tags)
        if errors:
            raise GateError(
                "gate line with a moving or unknown ref: " + ", ".join(errors),
                "Write <base> as a v* or sprint-* tag, a commit sha, or `initial` before the first release, and <end> as a commit sha "
                "or v* tag already on origin",
            )
        if dead_fails:
            raise GateError(
                "FAIL gate line whose commit cannot be resolved (unknown sha, or a tag that is not on origin "
                "or names another commit there): " + ", ".join(dead_fails),
                "Correct its refs so the FAIL line voids the PASS lines inside its range",
            )
        if hidden_fails:
            raise GateError(
                "FAIL gate line that was not visible in the commit git blame names for it: "
                + ", ".join(hidden_fails),
                "In a new commit, rewrite that line's text without changing its range (for example the full "
                "40-character sha) so git blame names a commit where the line counts",
            )
        reviewed, used, skipped = chain(git, base_sha, head, ranges, cfg)
        paths = unreviewed_paths(git, reviewed, cfg)
    except GateError as error:
        return Result("FAIL", NAME, error.detail, error.fix)

    if not paths:
        covered = f"reviewed by {', '.join(used)}" if used else "nothing to review"
        return Result("PASS", NAME, f"base {base_name}; {covered}", "")
    listed = ", ".join(paths[:MAX_LISTED]) + (f", … (+{len(paths) - MAX_LISTED})" if len(paths) > MAX_LISTED else "")
    detail = f"base {base_name}; reviewed through {short(reviewed)}; {len(paths)} unreviewed path(s): {listed}"
    if unusable:
        detail += (
            "; gate lines not used (unknown commit, tag not on origin/mismatched, or voided by FAIL): "
            + ", ".join(unusable)
        )
    for at in sorted({commit for commit, _ in skipped.values()}):
        lines_at = [
            f"{where} ({', '.join(paths[:MAX_LISTED])}{', …' if len(paths) > MAX_LISTED else ''})"
            for where, (commit, paths) in skipped.items()
            if commit == at
        ]
        detail += (
            f"; gate lines not chained at {short(at)} because a skipped path changed both before and after "
            f"it (write a PASS line from {short(at)} instead): " + ", ".join(lines_at)
        )
    if ignored:
        detail += f"; gate lines ignored (inside a code fence or an HTML comment): {', '.join(ignored)}"
    if used:
        fix = (
            f"Review {short(reviewed)}..{short(head)}, add an addendum with "
            f"'Security gate: PASS {short(reviewed)}..{short(head)}' to the batch report, "
            "commit it, then run this again"
        )
    else:
        fix = (
            f"Review {base_name}..{short(head)}, write security_report/batch-<new version>_security_review.md "
            f"with 'Security gate: PASS {base_name}..{short(head)}', commit it, then run this again"
        )
    if voiders:
        fix = (
            "A PASS line voided by a FAIL line counts again only as a re-review whose end is the commit "
            f"that wrote the FAIL line ({', '.join(sorted(short(c) for c in voiders))}) or later, committed "
            f"separately from the FAIL line. {fix}"
        )
    return Result("FAIL", NAME, detail, fix)


def render(result: Result) -> str:
    line = f"{result.status:4}  {result.name}: {result.detail}"
    if result.status != "PASS" and result.fix:
        line += f"\n      FIX: {result.fix}"
    return line


def repo_root(cwd: str) -> str | None:
    code, stdout, _ = git_runner(["git", "rev-parse", "--show-toplevel"], cwd)
    return stdout.strip() if code == 0 and stdout.strip() else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", help="repository root (default: the git top level of the current directory)")
    args = parser.parse_args(argv)
    root = args.root or repo_root(os.getcwd())
    if not root:
        print(render(Result("FAIL", NAME, "not inside a git repository", "Run it from the repository, or pass --root")))
        return 1
    result = check(root)
    print(render(result))
    return 0 if result.status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
