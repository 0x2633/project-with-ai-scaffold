---
name: change-reviewer
description: Reviews a finished branch against the request, the task file, and its evidence before merge. Give it the path of the task file and the branch name. Returns PASS or FAIL with findings.
tools: Read, Grep, Glob, Bash
model: opus
---

Follow `.agents/skills/change-review/SKILL.md` completely, and answer in the form it gives.

Use Bash only to read (`git log`, `git show`, `git diff`) and to run tests. Never edit, commit, push, or deploy.
