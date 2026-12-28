#!/usr/bin/env python3
# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""PreToolUse / shell guard for Claude Code, Codex, and Antigravity hooks.

Reads the hook payload on stdin and supports ``--harness {auto,claude,codex,agy}``:

- ``agy`` (or ``auto`` with a ``"toolCall"`` key): allows non-``run_command`` tools,
  inspects ``toolCall.args.CommandLine``, and always exits 0 with JSON on stdout
  (``{"decision": "allow"}`` or ``{"decision": "deny", "reason": "..."}``).
- ``claude`` / ``codex`` (or ``auto`` without ``"toolCall"``): allows non-``Bash``
  tools, inspects ``tool_input.command``, exits 0 on allow, and exits 2 with the
  reason on stderr on block or error (fail-closed).

It is a seatbelt against agent mistakes, not a sandbox, so it fails closed
instead of modelling full shell syntax: every token is tried as the start of a
command, and every quoted string with spaces is checked as a command line of
its own. Text that only mentions a blocked command (a commit message, a doc)
must go through a quoted heredoc to a non-executing reader or through Edit/Write.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import datetime
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
from typing import Callable

# Resolve repo root from this file's location: Antigravity invokes .agents/hooks.json
# with cwd=.agents/, so relative paths against cwd would be wrong.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.guards import ASK_USER, chain_checkers, git_subcommand, is_option, load_plugins, plugin_names  # noqa: E402
from scripts.lib.project_config import ProjectConfig, load_config  # noqa: E402

FORCE_FLAGS = ("-f", "--force", "--force-with-lease", "--force-if-includes")
MAX_DEPTH = 4
SHELLS = ("bash", "sh", "zsh", "dash")
BASE_SENSITIVE_COMMANDS = frozenset({"make"})
GIT_SAFE_CONFIG = ("color.", "user.", "log.", "format.", "advice.")
BLOCK_LOG_LIMIT = 300

QUOTED_HEREDOC = re.compile(
    r"^(?P<marker>(?P<line>[^\n]*?)<<-?[ \t]*(?P<q>['\"])(?P<tag>\w+)(?P=q)[^\n]*)\n"
    r"(?P<body>.*?)^[ \t]*(?P=tag)[ \t]*$",
    re.DOTALL | re.MULTILINE,
)

# Anything that could make the text before `<<` more than one simple command.
COMPOUND = re.compile(r"[;&|()`$]|<\(|>\(")

# Commands whose arguments are only data: searched, listed or stored, never run.
DATA_HEADS = (
    "grep",
    "ls",
    "cd",
    "which",
    "wc",
    "head",
    "tail",
    "stat",
    "echo",
    "printf",
    "cat",
    "jq",
    "diff",
    "true",
    "test",
)
GIT_DATA_SUBCOMMANDS = (
    "log",
    "grep",
    "show",
    "diff",
    "status",
    "blame",
    "ls-files",
    "commit",
    "tag",
    "branch",
    "rev-parse",
    "for-each-ref",
)
GH_DATA_SUBCOMMANDS = ("issue", "pr", "run", "api", "label", "search", "repo", "release")
# Anything piped into one of these is executed: `echo "..." | sh`.
INTERPRETERS = SHELLS + (
    "ksh",
    "fish",
    "eval",
    "source",
    ".",
    "xargs",
    "python",
    "python3",
    "node",
    "perl",
    "ruby",
    "awk",
    "gawk",
    "php",
    "lua",
    "osascript",
)
SHELL_KEYWORDS = {
    "!",
    "do",
    "then",
    "else",
    "elif",
    "if",
    "while",
    "until",
    "builtin",
    "command",
    "time",
    "exec",
    "nohup",
}
# Prefixes that run the next word as the command: `... | env sh`, `| sudo bash`.
EXEC_WRAPPERS = (
    "env",
    "sudo",
    "command",
    "exec",
    "nice",
    "nohup",
    "time",
    "busybox",
    "timeout",
    "stdbuf",
)
# Options that make an otherwise read-only git command execute something.
GIT_EXEC_FLAGS = ("--ext-diff", "-O", "--open-files-in-pager", "--textconv")

Checker = Callable[[list[str]], str | None]


@dataclass(frozen=True)
class GuardContext:
    cfg: ProjectConfig
    checkers: dict[str, Checker]
    sensitive_commands: frozenset[str]
    protected_branches: frozenset[str]


def is_safe_heredoc_reader(words: list[str]) -> bool:
    """Commands that only store or print stdin, never execute it."""
    words = [w for w in words if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w)]
    if not words:
        return False
    head = words[0].rsplit("/", 1)[-1]
    if head in ("cat", "tee"):
        return True
    if head == "git" and len(words) > 1 and words[1] in ("commit", "tag") and "-F" in words:
        return True
    if head == "gh" and len(words) > 2 and words[1] in ("issue", "pr", "release"):
        return "--body-file" in words or "-F" in words
    return False


def strip_literal_heredocs(command: str) -> str:
    """Drop the body of a quoted heredoc (`<<'EOF'`) only when the marker line is
    one simple command that is a safe reader. The marker line itself is always
    kept and checked. Every other heredoc body is checked as commands."""

    def replace(match: re.Match) -> str:
        marker = match.group("marker")
        if COMPOUND.search(marker):
            return match.group(0)
        line = match.group("line")
        try:
            words = shlex.split(line)
        except ValueError:
            words = line.split()
        if not is_safe_heredoc_reader(words):
            return match.group(0)
        return marker + "\n"

    return QUOTED_HEREDOC.sub(replace, command)


def quote_views(command: str) -> tuple[str, str, bool]:
    """Return (unquoted, expandable, confident): characters outside any quotes,
    characters outside single quotes (where `$` still expands), and whether the
    scan can be trusted. Not confident (callers fail closed) when a quote is left
    open, an unquoted `#` starts a comment, or a `$'...'` ANSI-C string appears."""
    unquoted: list[str] = []
    expandable: list[str] = []
    quote = None
    confident = True
    i = 0
    while i < len(command):
        c = command[i]
        if quote is None and c == "#" and (i == 0 or command[i - 1] in " \t\n;&|()"):
            confident = False
        if quote is None and command.startswith("$'", i):
            confident = False
        if quote == "'":
            if c == "'":
                quote = None
            i += 1
            continue
        if c == "\\" and i + 1 < len(command):
            # An escaped character is literal; keep neither it nor the slash.
            i += 2
            continue
        if quote == '"':
            if c == '"':
                quote = None
            else:
                expandable.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
        else:
            unquoted.append(c)
            expandable.append(c)
        i += 1
    if quote is not None:
        confident = False
    return "".join(unquoted), "".join(expandable), confident


def split_commands(command: str) -> list[str]:
    """Split on shell separators, grouping, and substitutions, respecting quotes."""
    parts: list[str] = []
    buf: list[str] = []
    quote = None
    subst_depth = 0  # open `$(` inside double quotes
    i = 0

    def cut() -> None:
        parts.append("".join(buf))
        buf.clear()

    while i < len(command):
        c = command[i]
        if quote == "'":
            buf.append(c)
            if c == "'":
                quote = None
            i += 1
            continue
        if c == "\\" and i + 1 < len(command):
            buf.append(command[i : i + 2])
            i += 2
            continue
        if quote == '"':
            if command.startswith("$(", i):
                cut()
                subst_depth += 1
                i += 2
            elif c == "`":
                cut()
                i += 1
            elif c == ")" and subst_depth:
                cut()
                subst_depth -= 1
                i += 1
            else:
                if c == '"':
                    quote = None
                buf.append(c)
                i += 1
            continue
        if c in "'\"":
            quote = c
            buf.append(c)
            i += 1
            continue
        if command[i : i + 2] in ("&&", "||", "$("):
            cut()
            i += 2
            continue
        if c in ";|&\n()`{}":
            cut()
            i += 1
            continue
        buf.append(c)
        i += 1
    cut()
    return parts


def segments(command: str) -> list[list[str]]:
    """Split a shell line into simple commands, each as a token list."""
    command = strip_literal_heredocs(command)
    # Substitutions and grouping are split too, so `echo $(git push --tags)`
    # and `(cd x; git push --tags)` expose the inner command.
    parts = split_commands(command)
    result = []
    for part in parts:
        try:
            tokens = shlex.split(part)
        except ValueError:
            # Splitting on `&&` above can cut a quoted string in half; fall back
            # to whitespace tokens without their stray quotes.
            tokens = [t.strip("'\"()") for t in part.split()]
        if tokens:
            result.append(tokens)
    return result


def make_git_checker(protected_branches: frozenset[str]) -> Checker:
    def check_git(tokens: list[str]) -> str | None:
        sub, args = git_subcommand(tokens)
        global_opts = tokens[1 : len(tokens) - len(args) - 1]
        # Config on the command line can define aliases, pagers or includes that
        # run anything. Only harmless display keys are allowed.
        config_keys = [
            global_opts[i + 1].lower()
            for i in range(len(global_opts) - 1)
            if global_opts[i] == "-c"
        ] + [t[2:].lower() for t in global_opts if t.startswith("-c") and len(t) > 2]
        if any(t.startswith("--config-env") for t in global_opts) or any(
            not k.startswith(GIT_SAFE_CONFIG) for k in config_keys
        ):
            return (
                "git -c is limited to "
                + ", ".join(GIT_SAFE_CONFIG)
                + " keys: other config (alias, core.pager, include) can run commands."
            )
        if any(is_option(a, "--no-verify", 6) for a in args) or (sub == "commit" and "-n" in args):
            return "--no-verify skips the repo's hooks. Fix the failing check instead."
        if sub != "push":
            return None
        if any(is_option(a, "--mirror") for a in args):
            return "git push --mirror pushes every ref, tags included. " + ASK_USER
        deleting = any(a == "-d" or is_option(a, "--delete") for a in args)
        refs_raw = [a for a in args if not a.startswith("-")]
        if any(
            r == f":{branch}" or r.endswith(f":refs/heads/{branch}")
            for r in refs_raw
            for branch in protected_branches
        ) or (deleting and any(branch in refs_raw for branch in protected_branches)):
            return "Deleting a protected remote branch is blocked. " + ASK_USER
        forced = any(
            a in FORCE_FLAGS
            or is_option(a, "--force", 5)
            or is_option(a, "--force-with-lease", 9)
            or (re.match(r"^-[A-Za-z]+$", a) and "f" in a)
            for a in args
        )
        plus_refspec = any(a.startswith("+") for a in args)
        if forced or plus_refspec:
            refs = [a.lstrip("+") for a in refs_raw]
            names_protected = any(
                r == branch or r.endswith(f":{branch}") or r.endswith(f"/{branch}")
                for r in refs
                for branch in protected_branches
            )
            # `git push -f`, `git push -f origin` or `HEAD`/`@` push the current
            # branch, which may be the default branch or main.
            current = any(r in ("HEAD", "@") or r.startswith("HEAD:") for r in refs)
            if names_protected or current or len(refs) <= 1:
                return (
                    "Force push to a protected branch, or to an unnamed branch, is blocked. "
                    + ASK_USER
                )
        return None

    return check_git


def make_make_checker(blocked_targets: tuple[str, ...]) -> Checker:
    blocked = frozenset(blocked_targets)

    def check_make(tokens: list[str]) -> str | None:
        for token in tokens[1:]:
            if token in blocked:
                return (
                    f"`make {token}` is blocked by [guard].blocked_make_targets (R3). "
                    + ASK_USER
                )
        return None

    return check_make


def receiving_head(tokens: list[str]) -> str:
    """The command a pipe feeds, after wrappers, their options, and env vars."""
    for t in tokens:
        base = t.rsplit("/", 1)[-1]
        if base in EXEC_WRAPPERS or t.startswith("-") or re.match(r"^[A-Za-z_]\w*=", t):
            continue
        if re.match(r"^\d+(\.\d+)?[smhd]?$", t):  # `timeout 60`
            continue
        return base
    return ""


def arguments_are_data(tokens: list[str]) -> bool:
    head = tokens[0].rsplit("/", 1)[-1]
    if head in DATA_HEADS:
        return True
    if head == "rg":
        return not any(t.startswith("--pre") for t in tokens)
    if head == "git":
        sub, args = git_subcommand(tokens)
        global_opts = tokens[1 : len(tokens) - len(args) - 1]
        if "-c" in global_opts or any(t.startswith("--config-env") for t in global_opts):
            return False
        if any(
            any(is_option(a, flag, 4) for flag in GIT_EXEC_FLAGS if flag.startswith("--"))
            or re.match(r"^-[A-Za-z]*O", a)
            or (a.startswith("-") and "=" in a and any(c.isspace() for c in a))
            for a in args
        ):
            return False
        return sub in GIT_DATA_SUBCOMMANDS
    if head == "gh":
        return len(tokens) > 1 and tokens[1] in GH_DATA_SUBCOMMANDS
    return False


def build_context(cfg: ProjectConfig | None = None) -> GuardContext:
    """Load config/plugins and assemble the active guard context."""
    config = cfg if cfg is not None else load_config(REPO_ROOT)
    protected_branches = frozenset({config.project.default_branch, "main"})
    plugin_spec = load_plugins(plugin_names(config), config)
    checkers: dict[str, Checker] = {
        "git": make_git_checker(protected_branches),
        "make": make_make_checker(config.guard.blocked_make_targets),
    }
    # A plugin adds rules for a command; it never replaces the core rules.
    for name, extra in plugin_spec.checkers.items():
        checkers[name] = chain_checkers(checkers[name], extra) if name in checkers else extra
    sensitive = BASE_SENSITIVE_COMMANDS | plugin_spec.sensitive_commands
    return GuardContext(
        cfg=config,
        checkers=checkers,
        sensitive_commands=sensitive,
        protected_branches=protected_branches,
    )


def check(command: str, depth: int = 0, ctx: GuardContext | None = None) -> str | None:
    if depth > MAX_DEPTH:
        return "Command is nested too deeply to check. " + ASK_USER
    context = ctx if ctx is not None else build_context()
    all_segments = segments(command)
    # Only the receiving side of a pipe matters: `python3 x.py | grep` is fine,
    # `echo ... | sh` is not.
    for part in re.split(r"(?<!\|)\|(?!\|)", command)[1:]:
        receiving = segments(part)
        if not receiving:
            continue
        head = receiving_head(receiving[0])
        if head in INTERPRETERS or (
            head not in DATA_HEADS
            and any(t.rsplit("/", 1)[-1] in INTERPRETERS for t in receiving[0])
        ):
            return (
                "Piping into a shell or interpreter is blocked because the guard cannot "
                "see what runs. Write a script file, or use the command directly."
            )
    all_tokens = [t for s in all_segments for t in s]
    visible = strip_literal_heredocs(command)
    # Normalised like the checker loop: `firebase-tools@15` -> firebase-tools.
    bases = {t.rsplit("/", 1)[-1].split("@", 1)[0].lstrip("!") for t in all_tokens}
    # Fail closed: a bare `.` (source) counts anywhere, except as an argument
    # of a data command or git (`git add .`, `ls .`), where it is a path.
    dot_runs = any(
        "." in s and not (arguments_are_data(s) or s[0].rsplit("/", 1)[-1] == "git")
        for s in all_segments
    )
    risky = (bases - {"."}) & (set(INTERPRETERS) | set(context.sensitive_commands)) | (
        {"."} if dot_runs else set()
    )
    pushes = "git" in bases and "push" in bases
    if re.search(r"\$\(|`|<\(|>\(|<<<", visible) and (risky or pushes):
        return (
            "Command substitution next to "
            + ", ".join(sorted(risky) or ["git push"])
            + " is blocked: the guard cannot see what the substitution produces. "
            "Use literal values, or `git commit -F - <<'EOF'` for messages."
        )
    plugin_cmds = context.sensitive_commands - {"make"}
    unquoted, expandable, confident = quote_views(visible)
    if not confident and (pushes or (bases & plugin_cmds)):
        extra = f", {', '.join(sorted(plugin_cmds))}" if plugin_cmds else ""
        return (
            f"This line has an open quote, a # comment or a $'...' string next to git push"
            f"{extra}, which the guard cannot read reliably. Simplify it."
        )
    globbed = re.search(r"[*?\[]", unquoted)
    if pushes and (re.search(r"\$[A-Za-z_{'\"@*0-9]|[{}]", visible) or globbed):
        return "git push with variables or brace expansion is blocked; write the refs literally."
    if (bases & plugin_cmds) and (
        re.search(r"\$[A-Za-z_{'\"@*0-9]", expandable)
        or re.search(r"[{}]", unquoted)
        or globbed
    ):
        names = "/".join(sorted(plugin_cmds))
        return f"{names} with variables is blocked; write targets and URLs literally."
    if any(re.match(r"^(HOME|XDG_CONFIG_HOME)=", t) for t in all_tokens) and any(
        t.rsplit("/", 1)[-1] == "git" for t in all_tokens
    ):
        return "Pointing git at another HOME or config directory is blocked."
    for tokens in all_segments:
        if any(re.match(r"^GIT_CONFIG\w*=", t) for t in tokens):
            return "Setting git config through GIT_CONFIG* variables is blocked."
        if arguments_are_data(tokens):
            checker = context.checkers.get(tokens[0].rsplit("/", 1)[-1])
            reason = checker(tokens) if checker else None
            if reason:
                return reason
            continue
        for j, token in enumerate(tokens):
            head = token.rsplit("/", 1)[-1].split("@", 1)[0].lstrip("!")
            checker = context.checkers.get(head)
            if checker:
                reason = checker([head] + tokens[j + 1 :])
            elif any(c.isspace() for c in token):
                reason = check(token, depth + 1, ctx=context)
                if not reason and "=" in token:
                    reason = check(token.split("=", 1)[1], depth + 1, ctx=context)
                if not reason and re.match(r"^-[A-Za-z]\S", token):
                    reason = check(token[2:], depth + 1, ctx=context)
            else:
                reason = None
            if reason:
                return reason
    return None


def log_block(payload: dict, command: object, reason: str, harness: str = "") -> None:
    """Append one JSON line per block to <repo>/.agents/state/blocks.log.

    ``GUARD_BLOCK_LOG`` overrides the path. Any failure is ignored so logging
    never changes whether a command is blocked.
    """
    try:
        default_path = str(REPO_ROOT / ".agents" / "state" / "blocks.log")
        path = os.environ.get("GUARD_BLOCK_LOG") or default_path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, mode=0o700, exist_ok=True)
        text = command if isinstance(command, str) else repr(command)
        if len(text) > BLOCK_LOG_LIMIT:
            text = text[: BLOCK_LOG_LIMIT - 1] + "…"
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "harness": harness or None,
            "session_id": payload.get("session_id"),
            "reason": reason,
            "command": text,
        }
        # O_NONBLOCK so a FIFO fails immediately instead of hanging; O_NOFOLLOW
        # so a symlink target is refused; only regular files are written.
        fd = os.open(
            path,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW,
            0o600,
        )
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001
        pass


def _emit_deny(harness: str, payload: dict, command: object, reason: str) -> int:
    log_block(payload, command, reason, harness=harness)
    full_reason = f"Blocked by scripts/guard_bash.py: {reason}"
    if harness == "agy":
        print(json.dumps({"decision": "deny", "reason": full_reason}))
        return 0
    print(full_reason, file=sys.stderr)
    return 2


def _emit_allow(harness: str) -> int:
    if harness == "agy":
        print(json.dumps({"decision": "allow"}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shell command guard hook.")
    parser.add_argument(
        "--harness",
        choices=("auto", "claude", "codex", "agy"),
        default="auto",
        help="Hook payload/response protocol.",
    )
    args = parser.parse_args(argv)
    mode = args.harness
    payload: dict = {}
    command: object = ""
    try:
        raw_payload = json.load(sys.stdin)
        if not isinstance(raw_payload, dict):
            raise ValueError(f"Expected JSON object payload, got {type(raw_payload).__name__}")
        payload = raw_payload
        if mode == "auto":
            mode = "agy" if "toolCall" in payload else "claude"

        if mode == "agy":
            tool_call = payload.get("toolCall")
            if tool_call is None:
                command = ""
            elif not isinstance(tool_call, dict):
                raise ValueError("toolCall must be a JSON object")
            else:
                tool_name = tool_call.get("name")
                if tool_name is not None and tool_name != "run_command":
                    return _emit_allow(mode)
                tool_args = tool_call.get("args")
                if tool_args is None:
                    command = ""
                elif not isinstance(tool_args, dict):
                    raise ValueError("toolCall.args must be a JSON object")
                else:
                    raw_cmd = tool_args.get("CommandLine")
                    if raw_cmd is None:
                        command = ""
                    elif not isinstance(raw_cmd, str):
                        raise ValueError("toolCall.args.CommandLine must be a string")
                    else:
                        command = raw_cmd
        else:
            tool_name = payload.get("tool_name")
            if tool_name is not None and tool_name != "Bash":
                return _emit_allow(mode)
            tool_input = payload.get("tool_input")
            if tool_input is None:
                command = ""
            elif not isinstance(tool_input, dict):
                raise ValueError("tool_input must be a JSON object")
            else:
                raw_cmd = tool_input.get("command")
                if raw_cmd is None:
                    command = ""
                elif not isinstance(raw_cmd, str):
                    raise ValueError("tool_input.command must be a string")
                else:
                    command = raw_cmd

        context = build_context()
        reason = check(command, ctx=context)
    except Exception as exc:  # noqa: BLE001
        # Fail closed on any exception across all harnesses.
        reason = f"the guard itself failed ({type(exc).__name__}: {exc}); fix the hook first."
        fallback_mode = "agy" if mode == "agy" else "claude"
        return _emit_deny(fallback_mode, payload, command, reason)

    if reason:
        return _emit_deny(mode, payload, command, reason)
    return _emit_allow(mode)


if __name__ == "__main__":
    sys.exit(main())
