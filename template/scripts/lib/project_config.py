# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Load and validate project.toml using Python 3.11+ stdlib tomllib."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import subprocess
import sys

try:
    import tomllib
except ModuleNotFoundError as exc:  # pragma: no cover
    raise SystemExit(
        "ERROR: Python 3.11+ is required (missing stdlib tomllib). "
        f"Current Python: {sys.version.split()[0]}"
    ) from exc


CONFIG_FILENAME = "project.toml"
SUPPORTED_VERSION_FORMATS = frozenset(
    {"plain", "package.json", "pyproject.toml", "cargo.toml", "pubspec.yaml", "regex"}
)
SUPPORTED_VERSION_SCHEMES = frozenset({"semver", "semver+build"})
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
GITHUB_REMOTE_RE = re.compile(
    r"^(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)


@dataclass(frozen=True)
class ProjectSection:
    name: str = "project-template"
    repo: str = ""
    default_branch: str = "main"
    timezone: str = "UTC"


@dataclass(frozen=True)
class VersionSection:
    file: str = "VERSION"
    format: str = "plain"
    scheme: str = "semver"
    regex: str = ""
    pre_bump_cmd: str = ""
    post_bump_cmd: str = ""


@dataclass(frozen=True)
class ScaffoldSection:
    """Which optional modules and AI tools this project selected."""

    modules: tuple[str, ...] = ()
    harnesses: tuple[str, ...] = ("claude", "codex", "antigravity")


@dataclass(frozen=True)
class ChecksSection:
    """Written reasons for a check hook that genuinely does not apply."""

    lint_not_applicable: str = ""
    test_not_applicable: str = ""
    # The file that declares the project's dependencies; commands cannot work without it.
    manifest: str = ""
    # Endings of the project's source files. Lint fails while this is empty or no such file exists.
    source_extensions: tuple[str, ...] = ()


@dataclass(frozen=True)
class TasksSection:
    path: str = "docs/tasks"
    manual_id_prefixes: tuple[str, ...] = ("M",)
    checklist_path: str = "docs/manual_test_checklist.md"
    roadmap_path: str = "docs/ROADMAP.md"


@dataclass(frozen=True)
class SecuritySection:
    lockfiles: tuple[str, ...] = ()
    ignored_lockfiles: tuple[str, ...] = ()
    semgrep_roots: tuple[str, ...] = ("src/",)
    semgrep_local_extensions: tuple[str, ...] = (".py", ".ts", ".js", ".cjs", ".go", ".rs", ".dart")
    semgrep_registry_extensions: tuple[str, ...] = ()
    semgrep_registry_packs: tuple[str, ...] = ()
    gate_exempt_dirs: tuple[str, ...] = (
        "docs/",
        "agent-ops/",
        "security_report/",
        ".github/",
        ".agents/",
        ".claude/",
        ".codex/",
    )
    gate_exempt_files: tuple[str, ...] = (
        "AGENTS.md",
        "CLAUDE.md",
        "README.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
    )


@dataclass(frozen=True)
class GuardSection:
    enabled_plugins: tuple[str, ...] = ()
    blocked_make_targets: tuple[str, ...] = ("nuke-prod", "destroy-prod")
    protected_tag_regex: str = r"^v\d+\.\d+\.\d+"
    prod_identifiers: tuple[str, ...] = ()
    dev_identifier_regex: str = ""


@dataclass(frozen=True)
class LabelsSection:
    file: str = "scripts/issue_labels.json"
    allowed_prefixes: tuple[str, ...] = ("area:", "priority:", "type:")


@dataclass(frozen=True)
class DoctorTool:
    name: str
    cmd: tuple[str, ...]
    version_regex: str = r"(\d+\.\d+(?:\.\d+)?)"
    min_version: str = ""
    required: bool = True
    fix: str = ""


@dataclass(frozen=True)
class DoctorSection:
    tools: tuple[DoctorTool, ...] = ()


@dataclass(frozen=True)
class ProjectConfig:
    project: ProjectSection = field(default_factory=ProjectSection)
    version: VersionSection = field(default_factory=VersionSection)
    scaffold: ScaffoldSection = field(default_factory=ScaffoldSection)
    checks: ChecksSection = field(default_factory=ChecksSection)
    tasks: TasksSection = field(default_factory=TasksSection)
    security: SecuritySection = field(default_factory=SecuritySection)
    guard: GuardSection = field(default_factory=GuardSection)
    labels: LabelsSection = field(default_factory=LabelsSection)
    doctor: DoctorSection = field(default_factory=DoctorSection)


def find_repo_root(start: Path | None = None) -> Path:
    """Resolve the repository root from scripts/lib/project_config.py or start."""
    if start is None:
        return Path(__file__).resolve().parents[2]
    current = start.resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / CONFIG_FILENAME).is_file() or (candidate / ".git").exists():
            return candidate
    return current


def _as_str(data: dict, key: str, default: str, section: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"[{section}].{key} must be a string")
    return value


def _as_int(data: dict, key: str, default: int, section: str) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"[{section}].{key} must be an integer")
    return value


def _as_bool(data: dict, key: str, default: bool, section: str) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"[{section}].{key} must be a boolean")
    return value


def _as_str_tuple(data: dict, key: str, default: tuple[str, ...], section: str) -> tuple[str, ...]:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"[{section}].{key} must be a list of strings")
    return tuple(value)


def _as_table(raw: dict, section: str) -> dict:
    value = raw.get(section, {})
    if not isinstance(value, dict):
        raise ValueError(f"[{section}] must be a table")
    return value


def _read_config_bytes(root: Path, *, from_head: bool) -> bytes:
    if from_head:
        proc = subprocess.run(
            ["git", "show", f"HEAD:{CONFIG_FILENAME}"],
            cwd=str(root),
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(f"Cannot read {CONFIG_FILENAME} from HEAD: {err or 'missing'}")
        return proc.stdout
    path = root / CONFIG_FILENAME
    if not path.is_file():
        raise ValueError(f"Missing {CONFIG_FILENAME} at {path}")
    return path.read_bytes()


def parse_config(raw: dict) -> ProjectConfig:
    """Validate and convert a parsed TOML dict into a ProjectConfig."""
    p_raw = _as_table(raw, "project")
    project = ProjectSection(
        name=_as_str(p_raw, "name", "project-template", "project").strip(),
        repo=_as_str(p_raw, "repo", "", "project").strip(),
        default_branch=_as_str(p_raw, "default_branch", "main", "project").strip() or "main",
        timezone=_as_str(p_raw, "timezone", "UTC", "project").strip() or "UTC",
    )
    if project.repo and not REPO_SLUG_RE.match(project.repo):
        raise ValueError(f"[project].repo must be 'owner/repo', got {project.repo!r}")

    v_raw = _as_table(raw, "version")
    version = VersionSection(
        file=_as_str(v_raw, "file", "VERSION", "version").strip() or "VERSION",
        format=_as_str(v_raw, "format", "plain", "version").strip(),
        scheme=_as_str(v_raw, "scheme", "semver", "version").strip(),
        regex=_as_str(v_raw, "regex", "", "version"),
        pre_bump_cmd=_as_str(v_raw, "pre_bump_cmd", "", "version"),
        post_bump_cmd=_as_str(v_raw, "post_bump_cmd", "", "version"),
    )
    if version.format not in SUPPORTED_VERSION_FORMATS:
        raise ValueError(
            f"[version].format {version.format!r} is unsupported; "
            f"choose one of {sorted(SUPPORTED_VERSION_FORMATS)}"
        )
    if version.scheme not in SUPPORTED_VERSION_SCHEMES:
        raise ValueError(
            f"[version].scheme {version.scheme!r} is unsupported; "
            f"choose one of {sorted(SUPPORTED_VERSION_SCHEMES)}"
        )
    if version.format == "regex":
        if not version.regex:
            raise ValueError("[version].regex must be set when format = 'regex'")
        try:
            compiled = re.compile(version.regex, re.MULTILINE)
        except re.error as exc:
            raise ValueError(f"[version].regex is invalid: {exc}") from exc
        if "version" not in compiled.groupindex:
            raise ValueError("[version].regex must define a named group (?P<version>...)")

    sc_default = ScaffoldSection()
    sc_raw = _as_table(raw, "scaffold")
    scaffold = ScaffoldSection(
        modules=_as_str_tuple(sc_raw, "modules", sc_default.modules, "scaffold"),
        harnesses=_as_str_tuple(sc_raw, "harnesses", sc_default.harnesses, "scaffold"),
    )
    unknown = sorted(set(scaffold.harnesses) - set(sc_default.harnesses))
    if unknown:
        raise ValueError(f"[scaffold].harnesses has unknown entries {unknown}; choose from {list(sc_default.harnesses)}")

    c_raw = _as_table(raw, "checks")
    checks = ChecksSection(
        lint_not_applicable=_as_str(c_raw, "lint_not_applicable", "", "checks").strip(),
        test_not_applicable=_as_str(c_raw, "test_not_applicable", "", "checks").strip(),
        manifest=_as_str(c_raw, "manifest", "", "checks").strip(),
        source_extensions=_as_str_tuple(c_raw, "source_extensions", (), "checks"),
    )

    t_default = TasksSection()
    t_raw = _as_table(raw, "tasks")
    prefixes = _as_str_tuple(t_raw, "manual_id_prefixes", t_default.manual_id_prefixes, "tasks")
    if not prefixes or any(not re.fullmatch(r"[A-Z]", p) or p == "A" for p in prefixes):
        raise ValueError(
            "[tasks].manual_id_prefixes must be a non-empty list of single uppercase letters other than 'A'"
        )
    tasks = TasksSection(
        path=_as_str(t_raw, "path", t_default.path, "tasks").strip().strip("/") or t_default.path,
        manual_id_prefixes=prefixes,
        checklist_path=_as_str(t_raw, "checklist_path", t_default.checklist_path, "tasks").strip(),
        roadmap_path=_as_str(t_raw, "roadmap_path", t_default.roadmap_path, "tasks").strip(),
    )

    sec_default = SecuritySection()
    sec_raw = _as_table(raw, "security")
    security = SecuritySection(
        lockfiles=_as_str_tuple(sec_raw, "lockfiles", sec_default.lockfiles, "security"),
        ignored_lockfiles=_as_str_tuple(sec_raw, "ignored_lockfiles", sec_default.ignored_lockfiles, "security"),
        semgrep_roots=_as_str_tuple(sec_raw, "semgrep_roots", sec_default.semgrep_roots, "security"),
        semgrep_local_extensions=_as_str_tuple(
            sec_raw, "semgrep_local_extensions", sec_default.semgrep_local_extensions, "security"
        ),
        semgrep_registry_extensions=_as_str_tuple(
            sec_raw, "semgrep_registry_extensions", sec_default.semgrep_registry_extensions, "security"
        ),
        semgrep_registry_packs=_as_str_tuple(
            sec_raw, "semgrep_registry_packs", sec_default.semgrep_registry_packs, "security"
        ),
        gate_exempt_dirs=_as_str_tuple(sec_raw, "gate_exempt_dirs", sec_default.gate_exempt_dirs, "security"),
        gate_exempt_files=_as_str_tuple(sec_raw, "gate_exempt_files", sec_default.gate_exempt_files, "security"),
    )

    g_default = GuardSection()
    g_raw = _as_table(raw, "guard")
    tag_re = _as_str(g_raw, "protected_tag_regex", g_default.protected_tag_regex, "guard")
    try:
        re.compile(tag_re)
    except re.error as exc:
        raise ValueError(f"[guard].protected_tag_regex is invalid: {exc}") from exc
    dev_re = _as_str(g_raw, "dev_identifier_regex", g_default.dev_identifier_regex, "guard")
    if dev_re:
        try:
            re.compile(dev_re)
        except re.error as exc:
            raise ValueError(f"[guard].dev_identifier_regex is invalid: {exc}") from exc
    guard = GuardSection(
        enabled_plugins=_as_str_tuple(g_raw, "enabled_plugins", g_default.enabled_plugins, "guard"),
        blocked_make_targets=_as_str_tuple(g_raw, "blocked_make_targets", g_default.blocked_make_targets, "guard"),
        protected_tag_regex=tag_re,
        prod_identifiers=_as_str_tuple(g_raw, "prod_identifiers", g_default.prod_identifiers, "guard"),
        dev_identifier_regex=dev_re,
    )

    l_default = LabelsSection()
    l_raw = _as_table(raw, "labels")
    labels = LabelsSection(
        file=_as_str(l_raw, "file", l_default.file, "labels").strip(),
        allowed_prefixes=_as_str_tuple(l_raw, "allowed_prefixes", l_default.allowed_prefixes, "labels"),
    )

    d_raw = _as_table(raw, "doctor")
    tools_raw = d_raw.get("tools", [])
    if not isinstance(tools_raw, list):
        raise ValueError("[doctor].tools must be an array of tables")
    tools: list[DoctorTool] = []
    for idx, entry in enumerate(tools_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"[doctor].tools[{idx}] must be a table")
        name = _as_str(entry, "name", "", f"doctor.tools[{idx}]").strip()
        cmd = _as_str_tuple(entry, "cmd", (), f"doctor.tools[{idx}]")
        if not name or not cmd:
            raise ValueError(f"[doctor].tools[{idx}] requires non-empty 'name' and 'cmd'")
        v_re = _as_str(entry, "version_regex", r"(\d+\.\d+(?:\.\d+)?)", f"doctor.tools[{idx}]")
        try:
            re.compile(v_re)
        except re.error as exc:
            raise ValueError(f"[doctor].tools[{idx}].version_regex is invalid: {exc}") from exc
        tools.append(
            DoctorTool(
                name=name,
                cmd=cmd,
                version_regex=v_re,
                min_version=_as_str(entry, "min_version", "", f"doctor.tools[{idx}]").strip(),
                required=_as_bool(entry, "required", True, f"doctor.tools[{idx}]"),
                fix=_as_str(entry, "fix", "", f"doctor.tools[{idx}]").strip(),
            )
        )
    doctor = DoctorSection(tools=tuple(tools))

    return ProjectConfig(
        project=project,
        version=version,
        scaffold=scaffold,
        checks=checks,
        tasks=tasks,
        security=security,
        guard=guard,
        labels=labels,
        doctor=doctor,
    )


def load_config(root: Path | None = None, *, from_head: bool = False) -> ProjectConfig:
    """Load and validate project.toml from disk or HEAD commit."""
    repo_root = find_repo_root(root)
    raw_bytes = _read_config_bytes(repo_root, from_head=from_head)
    try:
        parsed = tomllib.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Invalid TOML in {CONFIG_FILENAME}: {exc}") from exc
    return parse_config(parsed)


def parse_github_slug(url: str) -> str:
    """Extract 'owner/repo' from a GitHub HTTPS or SSH remote URL."""
    match = GITHUB_REMOTE_RE.match(url.strip())
    return match.group(1) if match else ""


def resolve_repo_slug(root: Path, cfg: ProjectConfig | None = None) -> str:
    """Return configured [project].repo or infer it from git remote origin."""
    config = cfg if cfg is not None else load_config(root)
    if config.project.repo:
        return config.project.repo
    proc = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=str(root),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode == 0:
        return parse_github_slug(proc.stdout)
    return ""
