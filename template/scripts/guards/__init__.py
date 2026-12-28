# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Guard plugin protocol and declarative CLI guard helpers.

Plugins live at ``scripts/guards/<name>.py``. A plugin named after a module in
``[scaffold].modules`` (``cloud-firebase`` -> ``cloud_firebase``) is active as
soon as that module is selected; your own go in ``[guard].enabled_plugins``.
Each plugin exposes:

- ``build(cfg: ProjectConfig) -> GuardPluginSpec``

returning the plugin's ``sensitive_commands`` (commands that must not be paired
with command substitutions, globs, or variable expansions) and ``checkers``
(mapping command basename -> checker function).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib
from pathlib import Path
import re
from typing import Callable, Protocol

from scripts.lib.project_config import ProjectConfig

GH_VALUE_OPTIONS = ("-R", "--repo", "--hostname")
ASK_USER = "Ask the user to run it directly if it is really needed."

Checker = Callable[[list[str]], str | None]


@dataclass(frozen=True)
class GuardPluginSpec:
    """Extensions contributed by one guard plugin."""

    sensitive_commands: frozenset[str] = frozenset()
    checkers: dict[str, Checker] = field(default_factory=dict)


class GuardPlugin(Protocol):
    """Protocol implemented by modules under scripts/guards/."""

    def build(self, cfg: ProjectConfig) -> GuardPluginSpec: ...


def chain_checkers(first: Checker, second: Checker) -> Checker:
    """Both must allow the command; the first reason to block wins."""

    def chained(tokens: list[str]) -> str | None:
        return first(tokens) or second(tokens)

    return chained


def git_subcommand(tokens: list[str]) -> tuple[str, list[str]]:
    """Return (subcommand, args) for a git call, skipping `-C dir` style options."""
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    if i >= len(tokens):
        return "", []
    return tokens[i], tokens[i + 1 :]


def is_option(arg: str, name: str, min_len: int = 4) -> bool:
    """True for `--name`, `--name=...`, or an abbreviation git would accept."""
    flag = arg.split("=", 1)[0]
    return flag.startswith("--") and len(flag) >= min_len and name.startswith(flag)


def gh_words(tokens: list[str]) -> list[str]:
    """gh's non-option words, wherever options sit (`gh -R o/r release create`)."""
    words, i = [], 1
    while i < len(tokens):
        t = tokens[i]
        if t in GH_VALUE_OPTIONS:
            i += 2
            continue
        if not t.startswith("-"):
            words.append(t)
        i += 1
    return words


def gh_api_writes(tokens: list[str]) -> bool:
    """Fail closed: any field, input or non-GET method, in any spelling."""
    for i, t in enumerate(tokens):
        if t.startswith(("-f", "-F", "--field", "--raw-field", "--input")):
            return True
        if re.match(r"^-[A-Za-z]", t) and not t.startswith("-X"):
            flags = t[1:].split("=", 1)[0]
            if any(ch in "fFX" for ch in flags) and not flags.endswith("XGET"):
                return True
        if t in ("-X", "--method") and i + 1 < len(tokens):
            if tokens[i + 1].upper() != "GET":
                return True
        elif t.startswith("--method="):
            if t.split("=", 1)[1].upper() != "GET":
                return True
        elif t.startswith("-X") and len(t) > 2:
            if t[2:].lstrip("=").upper() != "GET":
                return True
    return False


def plugin_names(cfg: ProjectConfig) -> tuple[str, ...]:
    """Plugins shipped by selected modules, then the project's own, without repeats."""
    here = Path(__file__).resolve().parent
    shipped = [
        name
        for name in (module.replace("-", "_") for module in cfg.scaffold.modules)
        if (here / f"{name}.py").is_file()
    ]
    return tuple(dict.fromkeys([*shipped, *cfg.guard.enabled_plugins]))


def load_plugins(plugin_names: tuple[str, ...], cfg: ProjectConfig) -> GuardPluginSpec:
    """Dynamically import and merge enabled guard plugins from scripts.guards.*."""
    sensitive: set[str] = set()
    checkers: dict[str, Checker] = {}
    for name in plugin_names:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"Invalid guard plugin name {name!r} in [guard].enabled_plugins")
        module = importlib.import_module(f"scripts.guards.{name}")
        builder = getattr(module, "build", None)
        if not callable(builder):
            raise TypeError(f"Guard plugin scripts.guards.{name} must define build(cfg)")
        spec = builder(cfg)
        if not isinstance(spec, GuardPluginSpec):
            raise TypeError(
                f"Guard plugin scripts.guards.{name}.build() must return GuardPluginSpec, "
                f"got {type(spec).__name__}"
            )
        sensitive.update(spec.sensitive_commands)
        for command, checker in spec.checkers.items():
            checkers[command] = (
                chain_checkers(checkers[command], checker) if command in checkers else checker
            )
    return GuardPluginSpec(sensitive_commands=frozenset(sensitive), checkers=checkers)


def extract_flag_values(
    tokens: list[str],
    *,
    short_flags: tuple[str, ...] = (),
    long_flags: tuple[str, ...] = (),
) -> list[str]:
    """Extract flag values in ``--flag val``, ``-f val``, and ``--flag=val`` forms."""
    values: list[str] = []
    exact_flags = set(short_flags) | set(long_flags)
    long_prefixes = tuple(f"{flag}=" for flag in long_flags)
    for i, token in enumerate(tokens):
        if token in exact_flags and i + 1 < len(tokens):
            values.append(tokens[i + 1])
        elif long_prefixes and token.startswith(long_prefixes):
            values.append(token.split("=", 1)[1])
    return values


def is_read_only_path(
    tokens: list[str],
    read_paths: tuple[tuple[str, ...], ...],
    *,
    allowed_leading_flags: tuple[str, ...] = (),
) -> bool:
    """True when leading non-option tokens match an allowlisted read-only path.

    An option (or option value) placed before the subcommand fails the check
    unless it is listed in ``allowed_leading_flags``, preventing hidden flags
    from masking a write command.
    """
    positional = [t for t in tokens[1:] if not t.startswith("-")]
    if not positional:
        return False
    lead = [t for t in tokens[1:2] if t not in allowed_leading_flags]
    starts_clean = not lead or lead[0] == positional[0]
    if not starts_clean:
        return False
    return any(tuple(positional[: len(path)]) == path for path in read_paths)


def names_any_prod(joined_command: str, prod_identifiers: tuple[str, ...]) -> bool:
    """True if any configured production identifier appears in the command."""
    return any(identifier and identifier in joined_command for identifier in prod_identifiers)


def all_targets_dev(
    targets: list[str],
    dev_pattern: re.Pattern[str] | None,
    *,
    target_validator: Callable[[str], bool] | None = None,
) -> bool:
    """True when targets is non-empty and every target is authorized as dev.

    Fails closed when ``dev_pattern`` is None and no custom validator approves.
    """
    if not targets:
        return False
    if target_validator is not None:
        return all(target_validator(t) for t in targets)
    if dev_pattern is None:
        return False
    return all(bool(dev_pattern.match(t)) for t in targets)


def make_path_guard(
    *,
    tool_label: str,
    read_paths: tuple[tuple[str, ...], ...],
    prod_identifiers: tuple[str, ...],
    dev_identifier_regex: str,
    extract_targets: Callable[[list[str]], list[str]],
    allowed_leading_flags: tuple[str, ...] = (),
    target_validator: Callable[[str, re.Pattern[str] | None], bool] | None = None,
    reason_suffix: str = ASK_USER,
) -> Checker:
    """Build a declarative CLI guard using a read-only path allowlist and dev-allow/prod-deny."""
    prod_ids = tuple(p for p in prod_identifiers if p)
    dev_re = re.compile(dev_identifier_regex) if dev_identifier_regex else None

    def checker(tokens: list[str]) -> str | None:
        if is_read_only_path(tokens, read_paths, allowed_leading_flags=allowed_leading_flags):
            return None
        joined = " ".join(tokens)
        if names_any_prod(joined, prod_ids):
            return (
                f"{tool_label} command names a production identifier and is blocked. "
                f"{reason_suffix}"
            )
        targets = extract_targets(tokens)
        validator = (lambda t: target_validator(t, dev_re)) if target_validator else None
        if all_targets_dev(targets, dev_re, target_validator=validator):
            return None
        return (
            f"{tool_label} commands that are not read-only must name an explicit dev target "
            f"and never prod. {reason_suffix}"
        )

    return checker
