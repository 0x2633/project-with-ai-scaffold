#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Create configured GitHub labels and attach them to issues.

Reads the label snapshot file configured in project.toml ([labels].file,
default: scripts/issue_labels.json), validates prefixes against
[labels].allowed_prefixes, compares with GitHub, and prints the plan.
Dry-run is the default; pass `--apply` to execute.

Only two kinds of writes are ever issued:
  gh label create <name> --color <hex> --description <text> --force
  gh issue edit <n> --add-label a,b
It never removes a label, never edits an issue's text or state, and never
calls `gh api`. The plan is idempotent.

Usage:
  python3 scripts/sync_labels.py              (dry-run: print the plan)
  python3 scripts/sync_labels.py --dry-run    (explicit dry-run)
  python3 scripts/sync_labels.py --apply      (execute the plan)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from lib.project_config import CONFIG_FILENAME, find_repo_root, load_config

ROOT = find_repo_root()
LABEL_LIMIT = 200
ISSUE_LIMIT = 500
GH_TIMEOUT = 60
COLOR = re.compile(r"^[0-9a-fA-F]{6}$")


class SyncError(Exception):
    """Message is the ERROR/WHY/FIX text."""


def error(what: str, why: str, fix: str) -> SyncError:
    return SyncError(f"ERROR: {what}\nWHY: {why}\nFIX: {fix}")


class Action:
    def __init__(self, kind: str, text: str, argv: list[str]):
        self.kind, self.text, self.argv = kind, text, argv


class Plan:
    def __init__(self):
        self.actions: list[Action] = []
        self.warnings: list[str] = []
        self.unmapped: list[int] = []


def validate(data: dict, allowed_prefixes: tuple[str, ...] = ()) -> None:
    """Reject a data file the script must not act on, before any gh call."""
    fix = "Edit the labels JSON file configured in project.toml and review the diff."
    if not isinstance(data, dict) or set(data) - {"labels", "issues"}:
        extra = sorted(set(data) - {"labels", "issues"}) if isinstance(data, dict) else ["(not an object)"]
        raise error(
            f"unexpected keys in the data file: {extra}",
            "Only labels and issues are supported.",
            fix,
        )
    names: set[str] = set()
    for label in data.get("labels", []):
        name = label.get("name", "")
        if allowed_prefixes and not any(name.startswith(prefix) for prefix in allowed_prefixes):
            allowed_str = ", ".join(allowed_prefixes)
            raise error(
                f"label {name!r} does not match any allowed prefix ({allowed_str})",
                "project.toml [labels].allowed_prefixes restricts managed label prefixes.",
                fix,
            )
        if not name:
            raise error("label entry is missing a non-empty 'name'", "GitHub requires a label name.", fix)
        if not COLOR.match(label.get("color", "")):
            raise error(f"label {name} has the color {label.get('color')!r}", "GitHub needs six hex digits.", fix)
        if len(label.get("description", "")) > 100:
            raise error(f"label {name} has a description over 100 characters", "GitHub rejects it.", fix)
        names.add(name)
    for number, labels in data.get("issues", {}).items():
        if not str(number).isdigit():
            raise error(f"issue key {number!r} is not a number", "Keys are issue numbers.", fix)
        for name in labels:
            if name not in names:
                raise error(
                    f"issue #{number} uses the undefined label {name}",
                    "Every label must be defined in labels first.",
                    fix,
                )


def plan(data: dict, labels: list[dict], issues: list[dict]) -> Plan:
    result = Plan()
    existing = {label["name"]: label for label in labels}
    for label in data.get("labels", []):
        have = existing.get(label["name"])
        argv = [
            "gh",
            "label",
            "create",
            label["name"],
            "--color",
            label["color"],
            "--description",
            label["description"],
            "--force",
        ]
        if have is None:
            result.actions.append(Action("CREATE LABEL", f"CREATE LABEL {label['name']} #{label['color']}", argv))
        elif (
            have.get("color", "").lower() != label["color"].lower()
            or have.get("description", "") != label["description"]
        ):
            result.actions.append(Action("UPDATE LABEL", f"UPDATE LABEL {label['name']} #{label['color']}", argv))
    by_number = {i["number"]: {label["name"] for label in i.get("labels", [])} for i in issues}
    mapped = {int(n) for n in data.get("issues", {})}
    for number in sorted(mapped):
        wanted = data["issues"][str(number)]
        if number not in by_number:
            result.warnings.append(f"SKIP #{number}: not in the repository")
            continue
        missing = [name for name in wanted if name not in by_number[number]]
        if missing:
            joined = ",".join(missing)
            result.actions.append(
                Action(
                    "ADD LABELS",
                    f"ADD LABELS #{number} {joined}",
                    ["gh", "issue", "edit", str(number), "--add-label", joined],
                )
            )
    result.unmapped = sorted(n for n in by_number if n not in mapped)
    return result


def gh(runner, argv: list[str], what: str, cwd: Path = ROOT) -> str:
    try:
        done = runner(argv, capture_output=True, text=True, timeout=GH_TIMEOUT, cwd=str(cwd))
    except FileNotFoundError:
        raise error(
            "gh is not installed or not on PATH.",
            "Labels live on GitHub.",
            "Install the GitHub CLI and run `gh auth login`.",
        )
    except subprocess.TimeoutExpired:
        raise error(
            f"{what}: gh did not answer within {GH_TIMEOUT} seconds.",
            "A hung call would block the run.",
            "Run the same command again; finished steps are skipped.",
        )
    if done.returncode != 0:
        first = (done.stderr or "").strip().splitlines()[:1]
        raise error(
            f"{what}: gh exited with {done.returncode}: {first[0] if first else 'no message'}",
            "GitHub refused or could not be reached.",
            "Run `gh auth status`, then run the same command again; finished steps are skipped.",
        )
    return done.stdout


def read_json(runner, argv: list[str], what: str, limit: int, err, cwd: Path = ROOT) -> list[dict]:
    try:
        items = json.loads(gh(runner, argv, what, cwd=cwd))
    except ValueError:
        raise error(
            f"{what}: gh printed output that is not JSON.",
            "The state cannot be compared.",
            "Run the command by hand and check `gh --version`.",
        )
    if len(items) >= limit:
        print(f"WARN: {what} returned {len(items)} items, the --limit {limit}; older ones may be missing.", file=err)
    return items


def run(
    data: dict,
    apply: bool,
    runner,
    *,
    allowed_prefixes: tuple[str, ...] = (),
    cwd: Path = ROOT,
    out=None,
    err=None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    validate(data, allowed_prefixes=allowed_prefixes)
    labels = read_json(
        runner,
        ["gh", "label", "list", "--limit", str(LABEL_LIMIT), "--json", "name,color,description"],
        "gh label list",
        LABEL_LIMIT,
        err,
        cwd=cwd,
    )
    issues = read_json(
        runner,
        ["gh", "issue", "list", "--state", "all", "--limit", str(ISSUE_LIMIT), "--json", "number,labels"],
        "gh issue list",
        ISSUE_LIMIT,
        err,
        cwd=cwd,
    )
    result = plan(data, labels, issues)
    print(f"Plan ({'apply' if apply else 'dry-run'}): {len(result.actions)} action(s)", file=out)
    for action in result.actions:
        print(f"  {action.text}", file=out)
    for warning in result.warnings:
        print(f"  {warning}", file=out)
    if result.unmapped:
        print("Unmapped issues (not in the data file, left alone): " + ", ".join(f"#{n}" for n in result.unmapped), file=out)
    if not apply:
        print("Dry-run: nothing was changed. Add --apply to execute the plan.", file=out)
        return 0
    for done, action in enumerate(result.actions):
        try:
            gh(runner, action.argv, action.text, cwd=cwd)
        except SyncError as exc:
            raise SyncError(
                f"{exc}\nDone before the failure: {done} of {len(result.actions)}. Run the same command again to finish."
            )
        print(f"  done: {action.text}", file=out)
    print("Applied.", file=out)
    return 0


def main(argv: list[str], runner=None) -> int:
    root = find_repo_root()
    allowed_prefixes: tuple[str, ...] = ()
    default_data = root / "scripts" / "issue_labels.json"
    if (root / CONFIG_FILENAME).is_file():
        try:
            cfg = load_config(root)
            allowed_prefixes = cfg.labels.allowed_prefixes
            default_data = root / cfg.labels.file
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    parser = argparse.ArgumentParser(description="Sync GitHub labels from the configured JSON file.")
    parser.add_argument("--apply", action="store_true", help="Apply planned label changes.")
    parser.add_argument("--dry-run", action="store_true", help="Print plan without making changes (default).")
    parser.add_argument("--data", default=str(default_data), help="Path to label JSON file.")
    args = parser.parse_args(argv)

    data_path = Path(args.data)
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(
            error(
                f"cannot read {data_path}: {exc}",
                "The mapping is the single reviewed source.",
                "Restore the labels JSON file from git.",
            ),
            file=sys.stderr,
        )
        return 1
    try:
        apply = bool(args.apply and not args.dry_run)
        return run(data, apply, runner or subprocess.run, allowed_prefixes=allowed_prefixes, cwd=root)
    except SyncError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
