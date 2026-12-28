# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Guard plugin for the release module: tags and releases only through `make release`.

A pushed release tag is public the moment it lands, and `make release` is the
only path that runs the security gate first.
"""

from __future__ import annotations

import re

from scripts.guards import Checker, GuardPluginSpec, gh_api_writes, gh_words, git_subcommand, is_option
from scripts.lib.project_config import ProjectConfig

USE_RELEASE = "Use `make release` (it runs `make push-release`)."


def make_git_checker(tag_re: re.Pattern[str] | None) -> Checker:
    def check_git(tokens: list[str]) -> str | None:
        if any("push.followtags" in t.lower() for t in tokens):
            return "Setting push.followTags makes every push carry tags. " + USE_RELEASE
        sub, args = git_subcommand(tokens)
        if sub != "push":
            return None
        refs = [a for a in args if not a.startswith("-")]
        sides = [side for r in refs for side in r.lstrip("+").split(":")]
        # `git push origin tag v1.2.3` names the tag after the word `tag`.
        if any(re.match(r"^(refs/)?tags/", s) or (tag_re is not None and tag_re.match(s)) for s in sides):
            return "Pushing or deleting a release tag by hand is blocked. " + USE_RELEASE
        if any(is_option(a, "--tags", 5) or is_option(a, "--follow-tags", 5) for a in args):
            return "git push --tags / --follow-tags pushes tags as if they were releases. " + USE_RELEASE
        return None

    return check_git


def check_gh(tokens: list[str]) -> str | None:
    words = gh_words(tokens)
    if words[:2] == ["workflow", "run"]:
        return "Starting workflows by hand skips the release checks. " + USE_RELEASE
    if words[:1] == ["release"] and words[1:2] and words[1] in ("create", "delete", "edit", "upload"):
        return "Creating or changing releases by hand is blocked. " + USE_RELEASE
    if words[:1] == ["api"] and any("git/refs" in t or "refs/tags" in t for t in tokens) and gh_api_writes(tokens):
        return "Writing git refs through the API skips the release checks. " + USE_RELEASE
    return None


def build(cfg: ProjectConfig) -> GuardPluginSpec:
    pattern = cfg.guard.protected_tag_regex
    git = make_git_checker(re.compile(pattern) if pattern else None)
    return GuardPluginSpec(checkers={"git": git, "gh": check_gh})
