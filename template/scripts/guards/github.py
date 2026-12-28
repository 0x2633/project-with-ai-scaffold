# ruff: noqa  (scaffold file: checked in the scaffold's own repository, not by your linter)
"""Guard plugin for the github module: no raw API writes.

``gh api`` can do anything the token allows, including deleting a repository,
and hides it in flags. The dedicated ``gh`` commands stay available.
"""

from __future__ import annotations

from scripts.guards import GuardPluginSpec, gh_api_writes, gh_words
from scripts.lib.project_config import ProjectConfig


def check_gh(tokens: list[str]) -> str | None:
    if gh_words(tokens)[:1] == ["api"] and gh_api_writes(tokens):
        return "Writing through `gh api` is blocked; use the gh command for it, or ask the user."
    return None


def build(cfg: ProjectConfig) -> GuardPluginSpec:
    return GuardPluginSpec(checkers={"gh": check_gh})
