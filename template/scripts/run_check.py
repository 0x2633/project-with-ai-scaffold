#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Run one project check, and fail when the check is not wired or checked nothing.

  python3 scripts/run_check.py {setup,lint,test,extra}

The command comes from the variable of the same name in mk/project.mk
(LINT_CMD, TEST_CMD, ...), which the Makefile exports. A green `make verify`
has to mean that something was checked, so these all fail:

  - an empty LINT_CMD or TEST_CMD, unless project.toml [checks] gives a written
    reason why it does not apply, and never both at once;
  - a command that only prints or succeeds (`true`, `:`, `echo ...`);
  - a missing manifest ([checks] manifest, such as pyproject.toml): the command
    could only work by accident, with tools from elsewhere on this computer;
  - lint while the project has no source file of its own ([checks]
    source_extensions), or does not say what its source files look like: it
    could only have seen the scaffold's scripts;
  - a test run whose own summary says that it ran zero tests.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.lib.project_config import ProjectConfig, load_config  # noqa: E402
from scripts.lib.scaffold_files import has_own_source  # noqa: E402

REQUIRED = ("lint", "test")
HOOKS = ("setup", *REQUIRED, "extra")
CREATE_MANIFEST = {
    "pyproject.toml": "uv init --bare && uv add --dev ruff pytest",
    "package.json": "npm init -y, then give it `lint` and `test` scripts",
    "go.mod": "go mod init <module path>",
    "Cargo.toml": "cargo init",
    "pubspec.yaml": "flutter create .",
}
NO_OPS = {"true", ":", "echo", "printf", "exit"}

# Runners that exit 0 after running no test. pytest and flutter already fail.
ZERO_TESTS = (
    (re.compile(r"^(?:#|ℹ) tests 0$", re.M), re.compile(r"^(?:#|ℹ) tests [1-9]", re.M)),  # node --test
    (re.compile(r"^running 0 tests$", re.M), re.compile(r"^running [1-9]\d* tests?$", re.M)),  # cargo test
    (re.compile(r"\[no test files\]|matched no packages|\[no tests to run\]"), re.compile(r"^ok\s+\S+\s+(?!.*\[no tests to run\])", re.M)),  # go test
    (re.compile(r"^Ran 0 tests in ", re.M), re.compile(r"^Ran [1-9]\d* tests? in ", re.M)),  # unittest < 3.12
)
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def is_no_op(command: str) -> bool:
    parts = [p.split() for p in re.split(r"&&|\|\||;|\n", command) if p.strip()]
    return bool(parts) and all(p[0].lstrip("@-") in NO_OPS for p in parts)


def ran_no_tests(output: str) -> bool:
    text = ANSI.sub("", output)
    return any(zero.search(text) for zero, _ in ZERO_TESTS) and not any(
        some.search(text) for _, some in ZERO_TESTS
    )


def wiring_problem(hook: str, command: str, cfg: ProjectConfig) -> tuple[str, str] | None:
    """(problem, fix) when the hook cannot count as a check; None when it can."""
    variable = f"{hook.upper()}_CMD"
    if command:
        if hook in REQUIRED and is_no_op(command):
            return f"{variable} only prints or succeeds, so it checks nothing", f"Put the real {hook} command in mk/project.mk"
        return None
    if hook not in REQUIRED:
        return None
    reasons = {"lint": cfg.checks.lint_not_applicable, "test": cfg.checks.test_not_applicable}
    if all(reasons.values()):
        return (
            "both lint and test are marked not applicable, so nothing checks this project",
            "Wire at least one of LINT_CMD and TEST_CMD in mk/project.mk",
        )
    if reasons[hook]:
        return None
    return (
        f"{hook} is not wired: {variable} is empty in mk/project.mk",
        f"Set {variable} in mk/project.mk to your {hook} command; or, if this project can never have one, "
        f"write the reason in project.toml: [checks] {hook}_not_applicable = \"...\"",
    )


def manifest_problem(root: Path, cfg: ProjectConfig) -> tuple[str, str] | None:
    manifest = cfg.checks.manifest
    if not manifest or (root / manifest).is_file():
        return None
    create = CREATE_MANIFEST.get(Path(manifest).name)
    return (
        f"{manifest} is missing, so the project does not declare its dependencies",
        (f"Create it: {create}. " if create else "Create it. ")
        + "If it lives elsewhere, correct [checks] manifest in project.toml",
    )


def source_problem(root: Path, cfg: ProjectConfig) -> tuple[str, str] | None:
    extensions = tuple(e for e in cfg.checks.source_extensions if e.strip())
    if not extensions:
        return (
            "project.toml does not say what your source files look like, so lint may have seen only the scaffold's scripts",
            'List their endings in project.toml, for example: [checks] source_extensions = [".java"]',
        )
    if has_own_source(root, extensions):
        return None
    return (
        f"this project has no {' or '.join(extensions)} file of its own yet, so lint would check nothing",
        "Write the first test or source file; or correct [checks] source_extensions in project.toml",
    )


def fail(hook: str, problem: str, fix: str) -> int:
    print(f"FAIL  {hook}: {problem}\n      FIX: {fix}", file=sys.stderr)
    return 1


def run(hook: str, command: str) -> int:
    """Stream the command's output, then judge its exit code and its test count."""
    print(f"==> {hook}: {command}", flush=True)
    process = subprocess.Popen(
        command,
        shell=True,
        cwd=str(_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    seen: list[str] = []
    assert process.stdout is not None
    for line in process.stdout:
        print(line, end="", flush=True)
        seen.append(line)
    code = process.wait()
    if code:
        return fail(hook, f"the command exited {code}", "Fix what it reports above, then rerun")
    if hook == "test" and ran_no_tests("".join(seen)):
        return fail(hook, "the test command passed but ran no tests", "Add a test, or point TEST_CMD at the real suite")
    print(f"PASS  {hook}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one wired project check.")
    parser.add_argument("hook", choices=HOOKS)
    hook = parser.parse_args(argv).hook
    command = os.environ.get(f"{hook.upper()}_CMD", "").strip()
    try:
        cfg = load_config(_ROOT)
    except (OSError, ValueError) as exc:
        return fail(hook, f"invalid project.toml: {exc}", "Fix project.toml")
    problem = wiring_problem(hook, command, cfg)
    if problem:
        return fail(hook, *problem)
    if not command:
        reason = {"lint": cfg.checks.lint_not_applicable, "test": cfg.checks.test_not_applicable}.get(hook)
        print(f"SKIP  {hook}: " + (f"not applicable ({reason})" if reason else "nothing configured"))
        return 0
    problem = manifest_problem(_ROOT, cfg) or (source_problem(_ROOT, cfg) if hook == "lint" else None)
    if problem:
        return fail(hook, *problem)
    return run(hook, command)


if __name__ == "__main__":
    sys.exit(main())
