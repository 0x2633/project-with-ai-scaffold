#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""make security-scan: repository-wide secret, dependency, and SAST checks.

Runs, in order, and prints one PASS / FAIL line for each (a FIX line under
every FAIL; exit 1 when any line fails):

  gitleaks, osv-scanner, semgrep  the tools exist, run, and meet the versions in security/scanners.env
  allowlists          every exception in security/ has a reason
  gitleaks-history    secrets in every commit of every ref (git log --all)
  gitleaks-tree       secrets in git-visible files (temp copy with repo-relative paths)
  osv                 known vulnerabilities in every lockfile git can see, minus
                      [security].ignored_lockfiles; fails when dependencies are
                      declared but nothing pins them
  semgrep-rules       project rules in security/semgrep/ (when rules and targets exist)
  semgrep-registry    packs from [security].semgrep_registry_packs
  semgrep-allowlist   no unused entry in security/semgrep-allowlist.toml

Nothing is skipped silently: missing tools, network failures, timeouts, code
outside [security].semgrep_roots, and unpinned dependencies fail closed. SKIP
means there was nothing of that kind to check, and says so. Inline suppressions are ignored
(--ignore-gitleaks-allow for gitleaks, --disable-nosem for Semgrep).

Output names rules, files, lines, and commits only — never secrets or raw
tool output. gitleaks always runs with --redact.

Usage: python3 scripts/security_scan.py   (make security-scan)
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    print(
        "FAIL  python             scripts/security_scan.py needs Python 3.11+ (tomllib); "
        f"this is {sys.version.split()[0]}"
    )
    print(
        "      FIX: Run it with Python 3.11+ first on PATH"
    )
    sys.exit(1)

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts import doctor  # noqa: E402
from scripts.lib.project_config import ProjectConfig, load_config  # noqa: E402
from scripts.lib.scaffold_files import is_scaffold_file  # noqa: E402

Result = doctor.Result

KNOWN_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lock",
        "bun.lockb",
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
        "Cargo.lock",
        "go.sum",
        "pubspec.lock",
        "Gemfile.lock",
        "composer.lock",
        "gradle.lockfile",
        "packages.lock.json",
    }
)

MAX_IGNORE_DAYS = 90
TIMEOUT = {"git": 60, "gitleaks": 180, "osv-scanner": 240, "semgrep": 600}
SHOWN_FINDINGS = 40

NETWORK_FIX = (
    "This scan needs the network (api.osv.dev for osv-scanner, semgrep.dev for registry packs) "
    "and never skips: connect and rerun. If online, run the command by hand to see the error"
)
GITLEAKS_FIX = (
    "Remove the secret; if it was ever pushed, rotate it (rewriting history needs the user's approval). "
    "A false positive goes in security/gitleaks.toml (a rule-level allowlist with a description) or, for one "
    "historical commit, security/.gitleaksignore (its fingerprint under a '# reason:' line)"
)
OSV_FIX = (
    "Upgrade the package; or add an [[IgnoredVulns]] entry with a reason and an effectiveUntil at most "
    f"{MAX_IGNORE_DAYS} days ahead to security/osv-scanner.toml"
)
OSV_UNREADABLE_FIX = (
    "osv-scanner cannot read this file. Regenerate the lockfile with its package "
    "manager, or use a format that osv-scanner supports (for bun: bun.lock, not bun.lockb)"
)
SEMGREP_FIX = (
    "Fix the code; or add an [[allow]] entry (rule, path, reason) to security/semgrep-allowlist.toml. "
    "nosemgrep comments are ignored"
)

ANSI = re.compile(r"\x1b\[[0-9;]*m")
# gitleaks logs this at ERR when the origin URL is not a GitHub/GitLab URL; findings are unaffected.
BENIGN_GITLEAKS_ERROR = re.compile(r"unable to parse remote", re.IGNORECASE)
GITLEAKS_ERROR_FIX = (
    "gitleaks hit an error and may have scanned nothing: fix it (git fsck; a broken ref under .git/refs; "
    "an unreadable file) and rerun. The scan never passes on a partial read"
)
STRAY_IGNORE_FIX = (
    "gitleaks loads a .gitleaksignore from the directory it scans by itself, so one outside security/ would "
    "hide findings unreviewed. Move each fingerprint, under a '# reason:' line, to security/.gitleaksignore "
    "and delete the stray file"
)
UNREADABLE_FIX = (
    "Make each file readable (chmod u+r <file>) or delete it; the scan never skips a file it cannot read"
)


def subprocess_runner():
    def run(cmd, timeout, cwd=None, env=None):
        done = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return done.returncode, done.stdout, done.stderr

    return run


def call(run, cmd, cwd=None, env=None):
    """(exit code, stdout, stderr, problem): problem is set when the command could not run."""
    timeout = TIMEOUT.get(cmd[0], 120)
    try:
        if env is not None:
            try:
                code, out, err = run(cmd, timeout, cwd, env=env)
            except TypeError:
                code, out, err = run(cmd, timeout, cwd)
        else:
            code, out, err = run(cmd, timeout, cwd)
        return code, out, err, None
    except FileNotFoundError:
        return None, "", "", f"`{cmd[0]}` not found on PATH"
    except subprocess.TimeoutExpired:
        return None, "", "", f"`{cmd[0]} {cmd[1]}` timed out after {timeout}s"
    except OSError as exc:
        return None, "", "", f"`{cmd[0]}` could not run ({type(exc).__name__})"


def first_line(text: str, limit: int = 160) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    errors = [line for line in lines if re.search(r"error|failed|refused|timeout", line, re.IGNORECASE)]
    return (errors or lines or [""])[-1][:limit]


def listing(count_text: str, lines: list[str]) -> str:
    shown = lines[:SHOWN_FINDINGS]
    more = len(lines) - len(shown)
    return "\n".join(
        [count_text]
        + [f"- {line}" for line in shown]
        + ([f"- ... and {more} more"] if more > 0 else [])
    )


# --- preflight -------------------------------------------------------------


def preflight(run, pins: dict[str, str]) -> list[Result]:
    def doctor_run(cmd, timeout, env=None):
        if env is not None:
            try:
                code, out, err = run(cmd, timeout, None, env=env)
            except TypeError:
                code, out, err = run(cmd, timeout, None)
        else:
            code, out, err = run(cmd, timeout, None)
        return code, out + err

    req = dict(pins)
    return [
        doctor.check_gitleaks(doctor_run, req),
        doctor.check_osv_scanner(doctor_run, req),
        doctor.check_semgrep(doctor_run, req),
    ]


# --- allowlists --------------------------------------------------------------


def load_toml(path: str, problems: list[str]):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        problems.append(f"{os.path.basename(path)}: missing")
    except (tomllib.TOMLDecodeError, OSError) as exc:
        problems.append(f"{os.path.basename(path)}: cannot read ({exc})")
    return None


def has_text(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def validate_allowlists(config_dir: str, today: datetime.date) -> list[str]:
    """Every exception needs a reason; OSV exceptions expire within MAX_IGNORE_DAYS."""
    problems: list[str] = []

    gitleaks = load_toml(os.path.join(config_dir, "gitleaks.toml"), problems)
    if gitleaks is not None:
        if gitleaks.get("extend", {}).get("useDefault") is not True:
            problems.append(
                "gitleaks.toml: needs [extend] useDefault = true (without it default rules are off)"
            )
        if gitleaks.get("extend", {}).get("disabledRules"):
            problems.append(
                "gitleaks.toml: [extend] disabledRules turns default rules off; "
                "use a narrow [[allowlists]] instead"
            )
        if gitleaks.get("rules"):
            problems.append(
                "gitleaks.toml: [[rules]] is not allowed (it can replace or weaken a default rule); "
                "use a global [[allowlists]] with targetRules"
            )
        for allow in gitleaks.get("allowlists", []):
            where = f"[[allowlists]] {str(allow.get('description', ''))[:40]!r}"
            if not allow.get("targetRules"):
                problems.append(f"gitleaks.toml: {where}: needs targetRules (the rules it applies to)")
            if allow.get("condition") != "AND":
                problems.append(f'gitleaks.toml: {where}: needs condition = "AND"')
            if not allow.get("regexes"):
                problems.append(f"gitleaks.toml: {where}: needs regexes (the shape it allows)")
        lists = [("[[allowlists]]", a) for a in gitleaks.get("allowlists", [])]
        if "allowlist" in gitleaks:
            problems.append("gitleaks.toml: use [[allowlists]] with a description, not [allowlist]")
        for rule in gitleaks.get("rules", []):
            if "allowlist" in rule:
                problems.append(
                    f"gitleaks.toml: rule {rule.get('id')}: use [[rules.allowlists]] with a description"
                )
            lists += [(f"rule {rule.get('id')}", a) for a in rule.get("allowlists", [])]
        for where, allow in lists:
            if not has_text(allow.get("description")):
                problems.append(
                    f"gitleaks.toml: {where}: an allowlist without a description (the reason)"
                )

    ignore = os.path.join(config_dir, ".gitleaksignore")
    try:
        with open(ignore, encoding="utf-8") as f:
            blocks = f.read().split("\n\n")
    except FileNotFoundError:
        problems.append(".gitleaksignore: missing")
        blocks = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        fingerprints = [line for line in lines if not line.startswith("#")]
        reasons = [line for line in lines if re.match(r"#\s*reason:\s*\S", line)]
        if fingerprints and not reasons:
            problems.append(f".gitleaksignore: {fingerprints[0]}: no '# reason:' line in its block")

    osv = load_toml(os.path.join(config_dir, "osv-scanner.toml"), problems)
    if osv is not None:
        if osv.get("PackageOverrides"):
            problems.append(
                "osv-scanner.toml: [[PackageOverrides]] is not allowed; "
                "ignore single advisories with [[IgnoredVulns]]"
            )
        limit = today + datetime.timedelta(days=MAX_IGNORE_DAYS)
        for entry in osv.get("IgnoredVulns", []):
            vid = entry.get("id") or "<no id>"
            if not has_text(entry.get("id")):
                problems.append("osv-scanner.toml: an [[IgnoredVulns]] entry without an id")
            if not has_text(entry.get("reason")):
                problems.append(f"osv-scanner.toml: {vid}: no reason")
            if "ignoreUntil" in entry:
                problems.append(
                    f"osv-scanner.toml: {vid}: ignoreUntil is deprecated; use effectiveUntil"
                )
            until = entry.get("effectiveUntil")
            if isinstance(until, datetime.datetime):
                until = until.date()
            if not isinstance(until, datetime.date):
                problems.append(f"osv-scanner.toml: {vid}: needs an effectiveUntil date")
            elif until > limit:
                problems.append(
                    f"osv-scanner.toml: {vid}: effectiveUntil {until} is more than "
                    f"{MAX_IGNORE_DAYS} days ahead (limit {limit})"
                )

    semgrep = load_toml(os.path.join(config_dir, "semgrep-allowlist.toml"), problems)
    if semgrep is not None:
        for entry in semgrep.get("allow", []):
            where = f"{entry.get('rule')} {entry.get('path')}"
            for key in ("rule", "path", "reason"):
                if not has_text(entry.get(key)):
                    problems.append(f"semgrep-allowlist.toml: {where}: no {key}")
    return problems


# --- what to scan ------------------------------------------------------------


def git_visible_files(run, target: str) -> tuple[list[str], str | None]:
    """Tracked plus untracked-but-not-ignored regular files; symlinks and deleted files excluded."""
    code, out, err, problem = call(
        run,
        ["git", "-C", target, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
    )
    if problem or code != 0:
        return [], problem or f"`git ls-files` exited {code}: {first_line(err)}"
    files = []
    for rel in dict.fromkeys(f for f in out.split("\0") if f):
        full = os.path.join(target, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        files.append(rel)
    return sorted(files), None


def under_roots(path: str, roots: tuple[str, ...]) -> bool:
    """`src` and `src/` mean the same folder; `.` is the whole repository."""
    for root in roots:
        folder = root.removeprefix("./").rstrip("/")
        if folder in ("", ".") or path == folder or path.startswith(folder + "/"):
            return True
    return False


def outside_roots(files: list[str], roots: tuple[str, ...], extensions: tuple[str, ...]) -> list[str]:
    """Source files that the configured roots would leave unscanned."""
    return [
        f for f in files if extensions and f.endswith(extensions) and not is_scaffold_file(f) and not under_roots(f, roots)
    ]


def semgrep_targets(
    files: list[str],
    roots: tuple[str, ...],
    extensions: tuple[str, ...],
) -> list[str]:
    if not roots or not extensions:
        return []
    return [f for f in files if under_roots(f, roots) and f.endswith(extensions) and not is_scaffold_file(f)]


def local_semgrep_rule_files(config_dir: str) -> list[str]:
    semgrep_dir = os.path.join(config_dir, "semgrep")
    if not os.path.isdir(semgrep_dir):
        return []
    rules: list[str] = []
    for dirpath, _, filenames in os.walk(semgrep_dir):
        for name in filenames:
            if name.endswith((".yml", ".yaml")):
                rules.append(os.path.join(dirpath, name))
    return sorted(rules)


# --- gitleaks ----------------------------------------------------------------


def gitleaks_errors(stderr: str) -> list[str]:
    """Detect errors logged by gitleaks even when it exits 0 with an empty report."""
    lines = (ANSI.sub("", line).strip() for line in stderr.splitlines())
    return [
        line
        for line in lines
        if line
        and re.search(r"\b(?:ERR|FTL|fatal)\b|stderr is not empty", line)
        and not BENIGN_GITLEAKS_ERROR.search(line)
    ]


def is_ignore_file(path: str) -> bool:
    """Case-insensitive check for .gitleaksignore on case-insensitive volumes."""
    return os.path.basename(path).lower() == ".gitleaksignore"


def same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def gitleaks_args(config_dir: str) -> list[str]:
    return [
        "--redact",
        "--ignore-gitleaks-allow",
        "--no-banner",
        "--no-color",
        "--log-level",
        "error",
        "--config",
        os.path.join(config_dir, "gitleaks.toml"),
        "--gitleaks-ignore-path",
        os.path.join(config_dir, ".gitleaksignore"),
        "--report-format",
        "json",
        "--report-path",
        "-",
    ]


def gitleaks_result(name, scope, code, out, err, problem, relpath) -> Result:
    if problem:
        return Result("FAIL", name, problem, "Run the command by hand to see why gitleaks failed")
    errors = gitleaks_errors(err)
    if errors:
        return Result(
            "FAIL",
            name,
            listing(f"gitleaks reported {len(errors)} error line(s) (exit {code})", [e[:200] for e in errors]),
            GITLEAKS_ERROR_FIX,
        )
    try:
        findings = json.loads(out) if code in (0, 1) else None
    except ValueError:
        findings = None
    if not isinstance(findings, list) or (code == 1 and not findings):
        return Result(
            "FAIL",
            name,
            f"gitleaks did not complete (exit {code})",
            "Run gitleaks by hand with the same arguments to see the error (a broken security/gitleaks.toml?)",
        )
    if not findings:
        return Result("PASS", name, f"no secrets in {scope}", "")
    lines = []
    for f in findings:
        # Only location metadata: never Secret, Match, or Line.
        line = f"{f.get('RuleID')} {relpath(f)}:{f.get('StartLine')}"
        if f.get("Commit"):
            line += f" commit {str(f.get('Commit'))[:8]}"
        lines.append(line)
    return Result(
        "FAIL",
        name,
        listing(f"{len(findings)} possible secret(s) in {scope}", sorted(set(lines))),
        GITLEAKS_FIX,
    )


def gitleaks_history(run, target: str, config_dir: str) -> Result:
    try:
        root_ignores = sorted(n for n in os.listdir(target) if is_ignore_file(n))
    except OSError:
        root_ignores = []
    if root_ignores:
        return Result(
            "FAIL",
            "gitleaks-history",
            f"{', '.join(root_ignores)} at the repo root: gitleaks would load it and skip listed findings",
            STRAY_IGNORE_FIX,
        )
    code, _, err, problem = call(run, ["git", "-C", target, "rev-list", "--all", "--count"])
    if problem or code != 0:
        return Result(
            "FAIL",
            "gitleaks-history",
            f"`git rev-list --all` failed (exit {code}), so the history cannot be scanned: "
            f"{problem or first_line(err)}",
            "Repair the repository (git fsck; a broken ref under .git/refs?), then rerun",
        )
    cmd = ["gitleaks", "git", *gitleaks_args(config_dir), "--log-opts=--all", target]
    code, out, err, problem = call(run, cmd)
    return gitleaks_result(
        "gitleaks-history",
        "git history (all refs)",
        code,
        out,
        err,
        problem,
        lambda f: f.get("File"),
    )


def gitleaks_tree(run, target: str, config_dir: str, files: list[str]) -> Result:
    real = os.path.realpath(target)
    own_ignore = os.path.join(config_dir, ".gitleaksignore")
    stray = [f for f in files if is_ignore_file(f) and not same_file(os.path.join(real, f), own_ignore)]
    files = [f for f in files if f not in stray]
    unreadable = []
    # Scan a temporary copy as "." so findings carry repo-relative paths that match history.
    with tempfile.TemporaryDirectory(prefix="security-scan-") as tree:
        for rel in files:
            copy = os.path.join(tree, rel)
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            try:
                shutil.copyfile(os.path.join(real, rel), copy)
            except OSError as exc:
                unreadable.append(f"{rel} ({type(exc).__name__})")

        def relpath(f):
            path = str(f.get("File") or "")
            return path[2:] if path.startswith("./") else path

        cmd = ["gitleaks", "dir", *gitleaks_args(config_dir), "."]
        code, out, err, problem = call(run, cmd, cwd=tree)
        result = gitleaks_result(
            "gitleaks-tree",
            f"the working tree ({len(files)} git-visible files)",
            code,
            out,
            err,
            problem,
            relpath,
        )
    parts, fixes = [], []
    if stray:
        parts.append(listing(f"{len(stray)} .gitleaksignore file(s) outside security/", stray))
        fixes.append(STRAY_IGNORE_FIX)
    if unreadable:
        parts.append(
            listing(
                f"{len(unreadable)} git-visible file(s) could not be read, so they were not scanned",
                unreadable,
            )
        )
        fixes.append(UNREADABLE_FIX)
    if not parts:
        return result
    if result.status != "PASS":
        parts.append(result.detail)
        fixes.append(result.fix)
    return Result("FAIL", "gitleaks-tree", "\n".join(parts), ". Then: ".join(fixes))


# --- osv-scanner -------------------------------------------------------------


def unused_ignores(stderr: str) -> list[str]:
    match = re.search(r"has unused ignores:\s*\n((?:[ \t]*-[ \t]*\S+[ \t]*\n?)+)", stderr)
    return re.findall(r"-[ \t]*(\S+)", match.group(1)) if match else []


def find_lockfiles(files: list[str], ignored: tuple[str, ...] | list[str]) -> list[str]:
    return [f for f in files if os.path.basename(f) in KNOWN_LOCKFILE_NAMES and f not in set(ignored)]


def declares_dependencies(name: str, text: str) -> bool:
    """True when a manifest names third-party packages. Unreadable counts as yes."""
    try:
        if name == "package.json":
            data = json.loads(text)
            return any(data.get(k) for k in ("dependencies", "devDependencies", "optionalDependencies"))
        if name == "go.mod":
            return bool(re.search(r"^\s*require\b", text, re.MULTILINE))
        data = tomllib.loads(text)
        if name == "Cargo.toml":
            return any(data.get(k) for k in ("dependencies", "dev-dependencies", "build-dependencies", "workspace"))
        project, poetry = data.get("project", {}), data.get("tool", {}).get("poetry", {})
        return bool(
            project.get("dependencies")
            or project.get("optional-dependencies")
            or data.get("dependency-groups")
            or poetry.get("dependencies")
        )
    except (ValueError, AttributeError):
        return True


def unpinned_manifests(target: str, files: list[str], known_locks: list[str]) -> list[str]:
    """Manifests with dependencies and no lockfile in their folder or above it."""
    folders = {os.path.dirname(f) for f in known_locks}
    found = []
    for f in files:
        if os.path.basename(f) not in ("package.json", "go.mod", "Cargo.toml", "pyproject.toml"):
            continue
        folder = os.path.dirname(f)
        above = {folder}
        while folder:
            folder = os.path.dirname(folder)
            above.add(folder)
        if above & folders:
            continue
        with open(os.path.join(target, f), encoding="utf-8", errors="replace") as handle:
            if declares_dependencies(os.path.basename(f), handle.read()):
                found.append(f)
    return found


OSV_NO_PACKAGES = 128  # its own exit code; being offline and a lockfile it cannot read both exit 127
OSV_UNREADABLE = re.compile(r"could not determine extractor|could not extract|extraction failed on specified lockfile")


def osv_input(lockfile: str) -> str:
    """The file osv-scanner reads for a lockfile. go.sum only holds checksums; the versions are in go.mod."""
    folder, name = os.path.split(lockfile)
    return os.path.join(folder, "go.mod") if name == "go.sum" else lockfile


def osv_failure_fix(stderr: str) -> str:
    return OSV_UNREADABLE_FIX if OSV_UNREADABLE.search(stderr) else NETWORK_FIX


def osv_scan(
    run,
    target: str,
    config_dir: str,
    lockfiles: tuple[str, ...] | list[str],
    *,
    files: list[str] | None = None,
    ignored_lockfiles: tuple[str, ...] | list[str] = (),
) -> Result:
    if files is not None:
        unpinned = unpinned_manifests(target, files, find_lockfiles(files, ()))
        if unpinned:
            return Result(
                "FAIL",
                "osv",
                listing(f"{len(unpinned)} manifest(s) declare dependencies but have no lockfile", unpinned),
                "Install the dependencies and commit the lockfile; without it nobody knows which versions run",
            )
        lockfiles = [*lockfiles, *find_lockfiles(files, ignored_lockfiles)]
    listed, lockfiles = lockfiles, list(dict.fromkeys(osv_input(lf) for lf in lockfiles))
    missing = [lf for lf in dict.fromkeys([*listed, *lockfiles]) if not os.path.isfile(os.path.join(target, lf))]
    if missing:
        return Result(
            "FAIL",
            "osv",
            f"lockfile missing: {', '.join(missing)}",
            "Update [security].lockfiles in project.toml when a lockfile moves or is removed",
        )
    if not lockfiles:
        return Result("SKIP", "osv", "no dependencies: no lockfiles in the repository", "")
    cmd = [
        "osv-scanner",
        "scan",
        "source",
        "--config",
        os.path.join(config_dir, "osv-scanner.toml"),
        "--format",
        "json",
    ]
    for lockfile in lockfiles:
        cmd += ["--lockfile", lockfile]
    code, out, err, problem = call(run, cmd, cwd=target)
    if problem:
        return Result("FAIL", "osv", f"did not complete: {problem}", NETWORK_FIX)
    if code == OSV_NO_PACKAGES:
        declared = unpinned_manifests(target, files, []) if files is not None else []
        if declared:
            return Result(
                "FAIL",
                "osv",
                listing("the lockfiles list no packages, but these manifests declare dependencies", declared),
                "Install the dependencies again and commit the updated lockfile",
            )
        return Result("SKIP", "osv", f"no dependencies: {len(lockfiles)} lockfile(s) list no packages", "")
    if code not in (0, 1):
        return Result("FAIL", "osv", f"did not complete (exit {code}): {first_line(err)}", osv_failure_fix(err))
    try:
        report = json.loads(out)
    except ValueError:
        report = None
    real = os.path.realpath(target)
    found = []
    for result in (report or {}).get("results", []) or []:
        source = os.path.realpath(result.get("source", {}).get("path", ""))
        lockfile = os.path.relpath(source, real) if source.startswith(real + os.sep) else source
        for package in result.get("packages", []) or []:
            info = package.get("package", {})
            groups = [g.get("ids", []) for g in package.get("groups", []) or []]
            if not groups:
                groups = [[v.get("id")] for v in package.get("vulnerabilities", []) or []]
            for ids in groups:
                found.append(f"{lockfile} {info.get('name')}@{info.get('version')} {', '.join(ids)}")
    if report is None or (code == 1 and not found):
        return Result(
            "FAIL",
            "osv",
            f"did not complete (exit {code}, no readable report): {first_line(err)}",
            NETWORK_FIX,
        )
    stale = unused_ignores(err)
    lines = sorted(found) + [f"unused ignore in security/osv-scanner.toml: {vid}" for vid in stale]
    if lines:
        fix = OSV_FIX if found else "Delete the unused [[IgnoredVulns]] entries"
        return Result(
            "FAIL",
            "osv",
            listing(f"{len(found)} known vulnerability group(s), {len(stale)} unused ignore(s)", lines),
            fix,
        )
    return Result("PASS", "osv", f"no known vulnerabilities in {len(lockfiles)} lockfile(s)", "")


# --- Semgrep -----------------------------------------------------------------


def semgrep_run(run, target: str, configs: list[str], files: list[str], name: str, local: bool):
    """(Result | None, findings as (rule, path, line), completed)."""
    if not files:
        return Result("SKIP", name, "no source files to scan yet", ""), [], True
    cmd = [
        "semgrep",
        "scan",
        "--metrics=off",
        "--disable-version-check",
        "--disable-nosem",
        "--error",
        "--json",
        "--quiet",
    ]
    for config in configs:
        cmd += ["--config", config]
    cmd += ["--", *files]
    code, out, err, problem = call(run, cmd, cwd=target, env=doctor.semgrep_env())
    fix = SEMGREP_FIX if local else NETWORK_FIX
    if problem:
        return Result("FAIL", name, f"did not complete: {problem}", fix), [], False
    try:
        report = json.loads(out)
    except ValueError:
        report = None
    errors = [e for e in (report or {}).get("errors", []) or [] if e.get("level") == "error"]
    if report is None or errors or code not in (0, 1):
        messages = [str(e.get("message", ""))[:160] for e in errors[:3]] or [
            m for m in [first_line(err)] if m
        ]
        state = f"exit {code}" + (", no readable report" if report is None else "")
        detail = f"did not complete ({state})" + (": " + " | ".join(messages) if messages else "")
        return Result("FAIL", name, detail, NETWORK_FIX), [], False
    findings = []
    for r in report.get("results", []) or []:
        rule = r.get("check_id", "")
        if local:
            rule = rule.rsplit(".", 1)[-1]
        findings.append((rule, r.get("path", ""), r.get("start", {}).get("line")))
    return None, findings, True


def semgrep_scan(
    run,
    target: str,
    config_dir: str,
    files: list[str],
    *,
    roots: tuple[str, ...],
    local_extensions: tuple[str, ...],
    registry_extensions: tuple[str, ...],
    registry_packs: tuple[str, ...] | list[str],
) -> list[Result]:
    allow_problems: list[str] = []
    allow = load_toml(os.path.join(config_dir, "semgrep-allowlist.toml"), allow_problems) or {}
    entries = allow.get("allow", [])
    used: set[int] = set()

    def allowed(rule: str, path: str) -> bool:
        for i, entry in enumerate(entries):
            if path == entry.get("path") and (
                rule == entry.get("rule") or rule.endswith("." + str(entry.get("rule")))
            ):
                used.add(i)
                return True
        return False

    def finish(name: str, result: Result | None, findings, scope: str) -> Result:
        if result is not None:
            return result
        kept = sorted({f"{rule} {path}:{line}" for rule, path, line in findings if not allowed(rule, path)})
        if kept:
            return Result("FAIL", name, listing(f"{len(kept)} finding(s) in {scope}", kept), SEMGREP_FIX)
        return Result("PASS", name, f"no findings in {scope}", "")

    unscanned = outside_roots(files, roots, tuple({*local_extensions, *registry_extensions}))
    if unscanned:
        return [
            Result(
                "FAIL",
                "semgrep",
                listing(f"{len(unscanned)} source file(s) outside [security].semgrep_roots", unscanned),
                'Add their folder to semgrep_roots in project.toml, or use ["."] for the whole repository',
            )
        ]
    rule_files = local_semgrep_rule_files(config_dir)
    targets = semgrep_targets(files, roots, local_extensions)
    results: list[Result] = []
    if not rule_files or not targets:
        local_done = True
        results.append(
            Result(
                "SKIP",
                "semgrep-rules",
                f"{len(rule_files)} rule file(s) in security/semgrep/, {len(targets)} matching target file(s)",
                "",
            )
        )
    else:
        result, findings, local_done = semgrep_run(
            run,
            target,
            [os.path.join(config_dir, "semgrep")],
            targets,
            "semgrep-rules",
            True,
        )
        results.append(finish("semgrep-rules", result, findings, f"{len(targets)} file(s), project rules"))

    if registry_packs:
        reg_targets = semgrep_targets(files, roots, registry_extensions)
        result, findings, registry_done = semgrep_run(
            run,
            target,
            list(registry_packs),
            reg_targets,
            "semgrep-registry",
            False,
        )
        results.append(
            finish(
                "semgrep-registry",
                result,
                findings,
                f"{len(reg_targets)} file(s), {', '.join(registry_packs)}",
            )
        )
    else:
        registry_done = True
        results.append(
            Result(
                "SKIP",
                "semgrep-registry",
                "no registry packs configured in project.toml",
                "",
            )
        )

    if not (local_done and registry_done):
        results.append(
            Result(
                "FAIL",
                "semgrep-allowlist",
                "not checked: a Semgrep run did not complete",
                NETWORK_FIX,
            )
        )
    else:
        unused = [f"{e.get('rule')} {e.get('path')}" for i, e in enumerate(entries) if i not in used]
        if unused:
            results.append(
                Result(
                    "FAIL",
                    "semgrep-allowlist",
                    listing(f"{len(unused)} unused entr(ies)", unused),
                    "Delete the unused entries from security/semgrep-allowlist.toml",
                )
            )
        else:
            results.append(Result("PASS", "semgrep-allowlist", f"{len(entries)} entr(ies), all used", ""))
    return results


# --- whole scan --------------------------------------------------------------


def run_scan(
    run,
    target: str,
    config_dir: str,
    pins: dict[str, str],
    today: datetime.date,
    cfg: ProjectConfig | None = None,
) -> list[Result]:
    config = cfg if cfg is not None else load_config(Path(target))
    tools = preflight(run, pins)
    usable = {r.name: r for r in tools}
    results = list(tools)

    problems = validate_allowlists(config_dir, today)
    if problems:
        results.append(
            Result(
                "FAIL",
                "allowlists",
                listing(f"{len(problems)} problem(s) in security/", problems),
                "Fix the entries above: every exception needs a reason (see headers in security/)",
            )
        )
    else:
        results.append(Result("PASS", "allowlists", "every exception has a reason", ""))

    def blocked(tool: str, *names: str):
        r = usable[tool]
        if r.status == "PASS":
            return None
        return [Result("FAIL", name, f"not run: {tool} is not usable ({r.detail})", r.fix) for name in names]

    files, git_problem = git_visible_files(run, target)

    results += blocked("gitleaks", "gitleaks-history") or [gitleaks_history(run, target, config_dir)]
    if git_problem:
        results.append(
            Result("FAIL", "gitleaks-tree", git_problem, "Run make security-scan from the repo root")
        )
    else:
        results += blocked("gitleaks", "gitleaks-tree") or [
            gitleaks_tree(run, target, config_dir, files)
        ]

    if git_problem:
        results.append(
            Result(
                "FAIL",
                "osv",
                f"cannot verify undeclared lockfiles: {git_problem}",
                "Run make security-scan from the repo root",
            )
        )
    else:
        results += blocked("osv-scanner", "osv") or [
            osv_scan(
                run,
                target,
                config_dir,
                config.security.lockfiles,
                files=files,
                ignored_lockfiles=config.security.ignored_lockfiles,
            )
        ]

    names = ("semgrep-rules", "semgrep-registry", "semgrep-allowlist")
    if git_problem:
        results += [
            Result("FAIL", name, git_problem, "Run make security-scan from the repo root")
            for name in names
        ]
    else:
        results += blocked("semgrep", *names) or semgrep_scan(
            run,
            target,
            config_dir,
            files,
            roots=config.security.semgrep_roots,
            local_extensions=config.security.semgrep_local_extensions,
            registry_extensions=config.security.semgrep_registry_extensions,
            registry_packs=config.security.semgrep_registry_packs,
        )
    return results


def render(results: list[Result]) -> str:
    lines: list[str] = []
    for r in results:
        first, *rest = (r.detail or "").split("\n")
        lines.append(f"{r.status:<4}  {r.name:<18} {first}")
        lines += [f"        {line}" for line in rest]
        if r.status == "FAIL":
            lines.append(f"      FIX: {r.fix}")
    failed = sum(r.status == "FAIL" for r in results)
    skipped = sum(r.status == "SKIP" for r in results)
    lines.append(
        f"make security-scan: {failed} failed, {len(results) - failed - skipped} passed, {skipped} had nothing to check"
    )
    return "\n".join(lines)


def exit_code(results: list[Result]) -> int:
    return 1 if any(r.status == "FAIL" for r in results) else 0


def main() -> int:
    root = str(_REPO_ROOT)
    sys.stdout.reconfigure(errors="replace")
    try:
        cfg = load_config(_REPO_ROOT)
    except (OSError, ValueError) as exc:
        print(
            render(
                [
                    Result(
                        "FAIL",
                        "config",
                        f"cannot load project.toml: {exc}",
                        "Fix project.toml and rerun make security-scan",
                    )
                ]
            )
        )
        return 1
    try:
        pins = doctor.security_pins(root)
    except (OSError, ValueError) as exc:
        print(
            render(
                [
                    Result(
                        "FAIL",
                        "pins",
                        f"cannot read scanner versions: {exc}",
                        "Restore security/scanners.env",
                    )
                ]
            )
        )
        return 1
    results = run_scan(
        subprocess_runner(),
        root,
        os.path.join(root, "security"),
        pins,
        datetime.date.today(),
        cfg=cfg,
    )
    print(render(results))
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
