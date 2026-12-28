# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Guard plugin for the cloud-firebase module: Firebase, gcloud, and gsutil.

Configure in ``project.toml``:

    [guard]
    prod_identifiers = ["my-prod-project", "my-prod-bucket"]
    dev_identifier_regex = '^(my-dev-project|demo-[A-Za-z0-9-]+)$'

Denies by default: any command that is not allowlisted as read-only must name
explicit dev targets matching ``dev_identifier_regex`` and never reference any
entry in ``prod_identifiers``.
"""

from __future__ import annotations

import re

from scripts.guards import (
    ASK_USER,
    GuardPluginSpec,
    all_targets_dev,
    extract_flag_values,
    is_read_only_path,
    names_any_prod,
)
from scripts.lib.project_config import ProjectConfig

SENSITIVE_COMMANDS = frozenset({"firebase", "firebase-tools", "gcloud", "gsutil"})

FIREBASE_READS = re.compile(
    r"^(login(:.*)?|logout|help|projects:list|functions:log|firestore:indexes|"
    r"apps:sdkconfig|emulators:.*|[a-z:]+:list|[a-z:]+:get|--version|-V)$"
)

# Tokens that look like a firebase command: `deploy`, `use`, `functions:delete`.
FIREBASE_COMMAND = re.compile(
    r"^([a-z]+(:[a-z0-9-]+)+|deploy|use|init|serve|open|login|logout|help)$"
)

# Exact read-only command paths. A command is read-only only when its leading
# non-option tokens match one of these paths.
GCLOUD_READ_PATHS = (
    ("logging", "read"),
    ("functions", "list"),
    ("functions", "describe"),
    ("functions", "logs", "read"),
    ("builds", "list"),
    ("builds", "log"),
    ("builds", "describe"),
    ("storage", "ls"),
    ("storage", "cat"),
    ("storage", "du"),
    ("storage", "buckets", "list"),
    ("storage", "buckets", "describe"),
    ("config", "list"),
    ("config", "get-value"),
    ("auth", "list"),
    ("auth", "login"),
    ("auth", "application-default", "login"),
    ("auth", "print-access-token"),
    ("auth", "application-default", "print-access-token"),
    ("projects", "list"),
    ("projects", "describe"),
    ("run", "services", "list"),
    ("run", "services", "describe"),
    ("run", "revisions", "list"),
    ("firestore", "databases", "list"),
    ("firestore", "databases", "describe"),
    ("firestore", "indexes", "composite", "list"),
    ("version",),
    ("info",),
    ("help",),
)

GSUTIL_READ_PATHS = (
    ("ls",),
    ("cat",),
    ("stat",),
    ("du",),
    ("hash",),
    ("version",),
    ("help",),
    ("lifecycle", "get"),
    ("iam", "get"),
)

# Well-known Firebase/GCP storage bucket host suffixes whose prefix is the project ID.
STORAGE_BUCKET_SUFFIXES = (".firebasestorage.app", ".appspot.com")


def firebase_projects(tokens: list[str]) -> list[str]:
    """Every project the command names, in any of the CLI's spellings."""
    return extract_flag_values(tokens, short_flags=("-P",), long_flags=("--project",))


def _is_dev_target(target: str, dev_re: re.Pattern[str] | None) -> bool:
    if dev_re is None:
        return False
    if target.startswith("gs://"):
        bucket = target[5:].split("/", 1)[0]
        if dev_re.match(bucket):
            return True
        for suffix in STORAGE_BUCKET_SUFFIXES:
            if bucket.endswith(suffix) and dev_re.match(bucket[: -len(suffix)]):
                return True
        return False
    return bool(dev_re.match(target))


def build(cfg: ProjectConfig) -> GuardPluginSpec:
    """Construct Firebase/GCP checkers parameterized by ProjectConfig."""
    prod_ids = tuple(p for p in cfg.guard.prod_identifiers if p)
    dev_re = re.compile(cfg.guard.dev_identifier_regex) if cfg.guard.dev_identifier_regex else None

    def check_firebase(tokens: list[str]) -> str | None:
        joined = " ".join(tokens)
        positional = [t for t in tokens[1:] if not t.startswith("-")]
        if not positional:
            # Bare `firebase`, `firebase --version`, or the word as an argument.
            return None
        # The subcommand is the first non-option token. An option value placed
        # in front of it (`--project x functions:log`) fails the read check.
        sub = positional[0]
        commands = [t for t in positional if FIREBASE_COMMAND.match(t)]
        if sub == "use":
            if names_any_prod(joined, prod_ids):
                return "Switching the firebase CLI to prod is blocked; name --project per command."
            if commands == ["use"]:
                return None
        elif (
            tokens[1] == sub  # no option or option value in front of the subcommand
            and FIREBASE_READS.match(sub)
            and all(FIREBASE_READS.match(c) for c in commands)
        ):
            return None
        projects = firebase_projects(tokens)
        # Deny by default: the active project (`firebase use`) may be prod. Allow
        # only when every named project matches dev_identifier_regex and prod is absent.
        if not names_any_prod(joined, prod_ids) and all_targets_dev(projects, dev_re):
            return None
        if "deploy" in tokens:
            return (
                "firebase deploy must name a dev project with --project; prod deploys go "
                "through the gated make targets."
            )
        return (
            f"`firebase {sub}` is not known to be read-only, so it must name only dev "
            "projects with --project. Changing prod is R3. " + ASK_USER
        )

    def check_gcloud(tokens: list[str]) -> str | None:
        """Allowlist read-only paths; anything else must name explicit dev targets and never prod."""
        joined = " ".join(tokens)
        positional = [t for t in tokens[1:] if not t.startswith("-")]
        is_gsutil = tokens[0] == "gsutil"
        paths = GSUTIL_READ_PATHS if is_gsutil else GCLOUD_READ_PATHS
        leading_flags = ("-m",) if is_gsutil else ()
        if is_read_only_path(tokens, paths, allowed_leading_flags=leading_flags):
            return None
        names_prod = names_any_prod(joined, prod_ids)
        # Every --project value and gs:// URL must explicitly be a dev target.
        targets = firebase_projects(tokens) + [t for t in tokens if t.startswith("gs://")]
        if positional[:3] == ["config", "set", "project"]:
            targets += positional[3:4]
        if not names_prod and all_targets_dev(
            targets,
            dev_re,
            target_validator=lambda t: _is_dev_target(t, dev_re),
        ):
            return None
        return (
            "gcloud/gsutil commands that are not read-only must name a dev target and never "
            "prod: use the gated make target if there is one, otherwise it is R3. " + ASK_USER
        )

    return GuardPluginSpec(
        sensitive_commands=SENSITIVE_COMMANDS,
        checkers={
            "firebase": check_firebase,
            "firebase-tools": check_firebase,
            "gcloud": check_gcloud,
            "gsutil": check_gcloud,
        },
    )
