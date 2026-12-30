#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Check the environment and the scaffold before starting work.

Prints one PASS / WARN / FAIL line per check, and a FIX line under every WARN
and FAIL. Exits 1 when any check fails, 0 when only warnings remain. Only
checks what this project selected in project.toml.

  python, config     Python 3.11+ and a valid project.toml
  harnesses          config files and skill links of the selected AI tools
  modules            every selected module's files are present
  wiring             lint and test have a command, and the manifest exists
  source             the project has code of its own to check
  brief              docs/brief.md has been filled in
  git                clean working tree
  gh                 GitHub CLI login (github module)
  gitleaks, osv-scanner, semgrep   pinned versions (security module)
  [[doctor.tools]]   tools this project declares

Usage: python3 scripts/doctor.py   (make doctor)
"""

from __future__ import annotations

from collections import namedtuple
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts import run_check  # noqa: E402
from scripts.lib.project_config import DoctorTool, ProjectConfig, load_config  # noqa: E402

Result = namedtuple("Result", "status name detail fix")

TIMEOUT = {"gh": 20, "semgrep": 30}
DEFAULT_TIMEOUT = 15

MIN_PYTHON = (3, 11)
SECURITY_PIN_ENV = {
    "gitleaks": "GITLEAKS_VERSION",
    "osv-scanner": "OSV_SCANNER_VERSION",
    "semgrep": "SEMGREP_VERSION",
}
COMMON_FILES = ("AGENTS.md", "Makefile", "mk/project.mk")
HARNESS_FILES = {
    "claude": ("CLAUDE.md", ".claude/settings.json"),
    "codex": (".codex/config.toml", ".codex/hooks.json", ".codex/rules/default.rules"),
    "antigravity": (".agents/hooks.json",),
}
PINS_FILE = "security/scanners.env"
SCANNER_USE = "make security-scan and make verify need it"


def read(root: str | Path, path: str) -> str:
    with open(os.path.join(root, path), encoding="utf-8") as f:
        return f.read()


def semgrep_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment where Semgrep can write its ~/.semgrep state dir.

    In sandboxed environments where ~/.semgrep cannot be created, stat'd, or
    written, fall back to HOME=<tempdir> so Semgrep does not crash on startup.
    """
    env = dict(os.environ if base_env is None else base_env)
    semgrep_dir = Path.home() / ".semgrep"
    try:
        semgrep_dir.mkdir(parents=True, exist_ok=True)
        semgrep_dir.stat()
        with tempfile.NamedTemporaryFile(dir=semgrep_dir, prefix=".probe-", delete=True):
            pass
        return env
    except (OSError, PermissionError):
        env["HOME"] = tempfile.gettempdir()
        return env


def security_pins(root: str | Path) -> dict[str, str]:
    """Minimum scanner versions; CI installs exactly these."""
    text = read(root, PINS_FILE)
    pins: dict[str, str] = {}
    for tool, env in SECURITY_PIN_ENV.items():
        match = re.search(
            rf"^{env}=(\d+(?:\.\d+){{0,2}})\s*$",
            text,
            re.MULTILINE,
        )
        if not match:
            raise ValueError(f"no {env} in {PINS_FILE}")
        pins[tool] = ">=" + match.group(1)
    return pins


def version_tuple(text: str) -> tuple[int, int, int]:
    match = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", text)
    if not match:
        raise ValueError(f"no version in {text!r}")
    return (int(match.group(1)), int(match.group(2) or 0), int(match.group(3) or 0))


def satisfies(version: tuple[int, int, int], constraint: str) -> bool:
    """Supports ^X.Y.Z and >=X.Y(.Z). Raises on unsupported constraints."""
    constraint = (constraint or "").strip()
    if not re.fullmatch(r"(\^|>=)\s*\d+(\.\d+){0,2}", constraint):
        raise ValueError(
            f"unsupported constraint {constraint!r}; doctor reads only ^X.Y.Z or >=X.Y"
        )
    if constraint.startswith("^"):
        low = version_tuple(constraint[1:])
        return version >= low and version[0] == low[0]
    if constraint.startswith(">="):
        return version >= version_tuple(constraint[2:])
    raise ValueError(f"unsupported constraint {constraint!r}")


def semgrep_version(text: str) -> tuple[int, int, int]:
    """Semgrep may print an upgrade notice first; the version line is only a version."""
    for line in text.splitlines():
        if re.fullmatch(r"\d+\.\d+\.\d+", line.strip()):
            return version_tuple(line)
    raise ValueError(f"no Semgrep version line in {text[:80]!r}")


def call(run, cmd: list[str], env: dict[str, str] | None = None):
    """(exit code, output, problem): problem is set when the command could not run."""
    timeout = TIMEOUT.get(cmd[0], DEFAULT_TIMEOUT)
    try:
        if env is not None:
            try:
                code, out = run(cmd, timeout, env=env)
            except TypeError:
                # Backwards compatibility for 2-argument fake runners in tests.
                code, out = run(cmd, timeout)
        else:
            code, out = run(cmd, timeout)
        return code, out, None
    except FileNotFoundError:
        return None, "", f"`{cmd[0]}` not found on PATH"
    except subprocess.TimeoutExpired:
        return None, "", f"`{' '.join(cmd)}` timed out after {timeout}s"
    except UnicodeDecodeError:
        return None, "", f"`{cmd[0]}` printed output that is not valid UTF-8"
    except OSError as exc:
        # Only the exception class, never paths or output.
        return None, "", f"`{cmd[0]}` could not run ({type(exc).__name__})"


def run_fix(problem: str | None, fix: str) -> str:
    if problem and "could not run" in problem:
        return (
            "The tool is on PATH but could not run: fix its permissions or reinstall it, "
            "then rerun. " + fix
        )
    return fix


def check_version(
    run,
    name: str,
    cmd: list[str],
    parse,
    constraint: str,
    fix: str,
    *,
    env: dict[str, str] | None = None,
    fail_status: str = "FAIL",
) -> Result:
    code, out, problem = call(run, cmd, env=env)
    if problem or code != 0:
        return Result(
            fail_status,
            name,
            problem or f"`{' '.join(cmd)}` exited {code}",
            run_fix(problem, fix),
        )
    try:
        version = parse(out)
        ok = satisfies(version, constraint)
    except (ValueError, TypeError, KeyError) as exc:
        return Result(fail_status, name, f"cannot compare versions: {exc!r}", fix)
    shown = ".".join(map(str, version))
    if ok:
        return Result("PASS", name, f"{shown} (needs {constraint})", "")
    return Result(fail_status, name, f"{shown}, needs {constraint}", fix)


def check_python() -> Result:
    current = sys.version_info[:3]
    shown = ".".join(map(str, current))
    needed = ".".join(map(str, MIN_PYTHON))
    if current >= MIN_PYTHON:
        return Result("PASS", "python", f"{shown} (needs >={needed})", "")
    return Result(
        "FAIL",
        "python",
        f"{shown}, needs >={needed}",
        f"Install Python {needed}+ and put it first on PATH",
    )


def check_config(root: str | Path) -> tuple[Result, ProjectConfig | None]:
    try:
        cfg = load_config(Path(root))
    except (OSError, ValueError) as exc:
        return (
            Result(
                "FAIL",
                "config",
                f"invalid project.toml: {exc}",
                "Fix project.toml",
            ),
            None,
        )
    repo_label = cfg.project.repo or "repo unset"
    return Result("PASS", "config", f"{cfg.project.name} ({repo_label})", ""), cfg


def check_harnesses(root: str | Path, harnesses: tuple[str, ...]) -> Result:
    base = Path(root)
    wanted = [*COMMON_FILES, *(f for h in harnesses for f in HARNESS_FILES[h])]
    problems = [f"missing {rel}" for rel in wanted if not (base / rel).is_file()]
    skills = sorted(p.parent.name for p in (base / ".agents" / "skills").glob("*/SKILL.md"))
    if "claude" in harnesses:
        for name in skills:
            link = base / ".claude" / "skills" / name
            if not (link / "SKILL.md").is_file():
                problems.append(f".claude/skills/{name} does not lead to .agents/skills/{name}")
            elif not link.is_symlink():
                problems.append(f".claude/skills/{name} is a copy, not a link, so it will drift")
    if problems:
        return Result(
            "FAIL",
            "harnesses",
            "; ".join(problems),
            "Restore the files with `copier update`, or link a skill: "
            "ln -s ../../.agents/skills/<name> .claude/skills/<name>",
        )
    return Result("PASS", "harnesses", f"{', '.join(harnesses) or 'none selected'}; {len(skills)} skill(s)", "")


def check_modules(root: str | Path, modules: tuple[str, ...]) -> Result:
    """Each module ships docs/modules/<name>.md; without it the selection did nothing."""
    present = {p.stem for p in (Path(root) / "docs" / "modules").glob("*.md")} - {"README"}
    missing, extra = sorted(set(modules) - present), sorted(present - set(modules))
    if missing or extra:
        parts = [f"selected but not installed: {', '.join(missing)}"] if missing else []
        parts += [f"installed but not selected: {', '.join(extra)}"] if extra else []
        return Result(
            "FAIL",
            "modules",
            "; ".join(parts),
            "Change modules with `copier update --data modules=[...]`, not by editing project.toml",
        )
    return Result("PASS", "modules", ", ".join(modules) or "core only", "")


def check_wiring(root: str | Path, cfg: ProjectConfig) -> Result:
    text = read(root, "mk/project.mk")
    problems = []
    for hook in run_check.REQUIRED:
        found = re.findall(rf"^{hook.upper()}_CMD\s*[:?]?=[ \t]*(.*)$", text, re.MULTILINE)
        problem = run_check.wiring_problem(hook, found[-1].strip() if found else "", cfg)
        if problem:
            problems.append(problem)
    missing = run_check.manifest_problem(Path(root), cfg)
    if missing:
        problems.append(missing)
    if problems:
        return Result("FAIL", "wiring", "; ".join(p for p, _ in problems), "; ".join(f for _, f in problems))
    return Result("PASS", "wiring", "lint and test have a command or a written reason; make verify runs them", "")


def check_source(root: str | Path, cfg: ProjectConfig) -> Result | None:
    if cfg.checks.lint_not_applicable:
        return None
    problem = run_check.source_problem(Path(root), cfg)
    return Result("WARN", "source", *problem) if problem else Result("PASS", "source", "the project has its own source files", "")


def check_brief(root: str | Path) -> Result:
    try:
        left = read(root, "docs/brief.md").count("TODO(brief)")
    except OSError:
        return Result("WARN", "brief", "docs/brief.md is missing", "Write it: goal, non-goals, how success is judged")
    if left:
        return Result(
            "WARN",
            "brief",
            f"{left} part(s) of docs/brief.md are not filled in",
            "Ask the user, then replace each TODO(brief) marker",
        )
    return Result("PASS", "brief", "filled in", "")


def check_git(run) -> Result:
    code, out, problem = call(run, ["git", "status", "--porcelain=v2", "--branch"])
    if problem or code != 0:
        return Result(
            "FAIL",
            "git",
            problem or f"`git status` exited {code}",
            run_fix(problem, "Run make doctor from the repo root"),
        )
    headers = dict(
        line[2:].split(" ", 1)
        for line in out.splitlines()
        if line.startswith("# ") and " " in line[2:]
    )
    branch = headers.get("branch.head", "?")
    where = f"on {branch}"
    ab = re.match(r"\+(\d+) -(\d+)", headers.get("branch.ab", ""))
    if ab:
        where += f", ahead {ab.group(1)} / behind {ab.group(2)} of {headers.get('branch.upstream')} (last fetch)"
    changes = [line for line in out.splitlines() if line and not line.startswith("#")]
    if changes:
        return Result(
            "FAIL",
            "git",
            f"{where}; {len(changes)} uncommitted or untracked path(s)",
            "Commit or stash them before starting; see git status",
        )
    if branch == "(detached)":
        return Result("WARN", "git", "detached HEAD", "Check out a branch before committing")
    return Result("PASS", "git", f"clean, {where}", "")


def check_gh(run, repo_slug: str) -> Result:
    fail_status = "FAIL" if repo_slug else "WARN"
    fix = (
        "Ask the user to run: gh auth login"
        if repo_slug
        else "Run `gh auth login`, and set [project].repo in project.toml once the repository exists"
    )
    code, out, problem = call(run, ["gh", "auth", "status"])
    if problem or code != 0:
        return Result(
            fail_status,
            "gh",
            problem or f"`gh auth status` exited {code}",
            run_fix(problem, fix),
        )
    account = re.search(r"Logged in to (\S+) account (\S+)", out)
    return Result(
        "PASS",
        "gh",
        f"logged in ({account.group(1)} {account.group(2)})" if account else "logged in",
        "",
    )


def install_hint(tool: str, repo: str, constraint: str, platform: str = sys.platform) -> str:
    """Homebrew is the usual way on macOS only; everywhere else, the official release."""
    if platform == "darwin":
        return f"Install or upgrade {tool}: brew install {tool} (or brew upgrade {tool}); {SCANNER_USE}"
    version = constraint.removeprefix(">=")
    return (
        f"Install or upgrade {tool}: download the file for this system from "
        f"https://github.com/{repo}/releases/tag/v{version}, check its checksum, "
        f"and put `{tool}` in a folder on PATH; {SCANNER_USE}"
    )


def check_gitleaks(run, req: dict[str, str]) -> Result:
    return check_version(
        run,
        "gitleaks",
        ["gitleaks", "version"],
        version_tuple,
        req["gitleaks"],
        install_hint("gitleaks", "gitleaks/gitleaks", req["gitleaks"]),
    )


def check_osv_scanner(run, req: dict[str, str]) -> Result:
    return check_version(
        run,
        "osv-scanner",
        ["osv-scanner", "--version"],
        version_tuple,
        req["osv-scanner"],
        install_hint("osv-scanner", "google/osv-scanner", req["osv-scanner"]),
    )


def check_semgrep(run, req: dict[str, str]) -> Result:
    return check_version(
        run,
        "semgrep",
        ["semgrep", "--version", "--disable-version-check"],
        semgrep_version,
        req["semgrep"],
        f"Install or upgrade Semgrep: uv tool install semgrep, or pipx install semgrep (upgrade: the same with `upgrade`); {SCANNER_USE}",
        env=semgrep_env(),
    )


def check_declared_tool(run, tool: DoctorTool) -> Result:
    fail_status = "FAIL" if tool.required else "WARN"
    fix = tool.fix or f"Install or upgrade `{tool.cmd[0]}` to satisfy [[doctor.tools]] ({tool.name})"

    def parse(out: str) -> tuple[int, int, int]:
        match = re.search(tool.version_regex, out)
        if not match:
            raise ValueError(f"pattern {tool.version_regex!r} did not match output")
        text = match.group(1) if match.lastindex else match.group(0)
        return version_tuple(text)

    if tool.min_version:
        constraint = (
            tool.min_version
            if tool.min_version.startswith(("^", ">="))
            else f">={tool.min_version}"
        )
        return check_version(
            run,
            tool.name,
            list(tool.cmd),
            parse,
            constraint,
            fix,
            fail_status=fail_status,
        )

    code, out, problem = call(run, list(tool.cmd))
    if problem or code != 0:
        return Result(
            fail_status,
            tool.name,
            problem or f"`{' '.join(tool.cmd)}` exited {code}",
            run_fix(problem, fix),
        )
    match = re.search(tool.version_regex, out)
    detail = (match.group(1) if match.lastindex else match.group(0)) if match else "available"
    return Result("PASS", tool.name, detail, "")


def run_checks(run, root: str | Path) -> list[Result]:
    results: list[Result] = [check_python()]
    cfg_result, cfg = check_config(root)
    results.append(cfg_result)
    if cfg is None:
        return results + [check_git(run)]
    results.append(check_harnesses(root, cfg.scaffold.harnesses))
    results.append(check_modules(root, cfg.scaffold.modules))
    try:
        results.append(check_wiring(root, cfg))
    except OSError:
        pass  # check_harnesses already reports the missing file
    source = check_source(root, cfg)
    if source:
        results.append(source)
    results.append(check_brief(root))
    results.append(check_git(run))
    if "github" in cfg.scaffold.modules:
        results.append(check_gh(run, cfg.project.repo))
    if "security" in cfg.scaffold.modules:
        try:
            pins = security_pins(root)
        except (OSError, ValueError) as exc:
            results.append(Result("FAIL", "scanners", f"cannot read versions: {exc}", f"Restore {PINS_FILE}"))
        else:
            results += [check_gitleaks(run, pins), check_osv_scanner(run, pins), check_semgrep(run, pins)]
    results += [check_declared_tool(run, tool) for tool in cfg.doctor.tools]
    return results


def render(results: list[Result]) -> str:
    lines: list[str] = []
    for r in results:
        lines.append(f"{r.status:<4}  {r.name:<14} {r.detail}")
        if r.status != "PASS":
            lines.append(f"      FIX: {r.fix}")
    failed = sum(r.status == "FAIL" for r in results)
    warned = sum(r.status == "WARN" for r in results)
    lines.append(
        f"make doctor: {failed} failed, {warned} warning(s), {len(results) - failed - warned} passed"
    )
    return "\n".join(lines)


def exit_code(results: list[Result]) -> int:
    return 1 if any(r.status == "FAIL" for r in results) else 0


def subprocess_runner(cwd: str | Path):
    def run(cmd: list[str], timeout: int, env: dict[str, str] | None = None):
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
        return done.returncode, done.stdout + done.stderr

    return run


def main() -> int:
    root = str(_REPO_ROOT)
    results = run_checks(subprocess_runner(root), root)
    sys.stdout.reconfigure(errors="replace")
    print(render(results))
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
