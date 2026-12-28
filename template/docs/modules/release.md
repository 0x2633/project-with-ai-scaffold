# Module: release

**Problem:** hand-made releases skip steps, and a published version cannot be taken back.
**Turn on when** other people receive versions of this project. Needs the `security` module and a GitHub `origin`.
**Turn off when** you deploy continuously and nobody refers to version numbers.

## Steps

1. Merge everything for the release into the default branch.
2. Review the security of every change since the last release. Write `security_report/batch-<version>_security_review.md` from `security_report/TEMPLATE.md`, with this line at the start of a line, and commit it:

   ```text
   Security gate: PASS v1.2.0..<commit you reviewed up to>
   ```

   **First release:** there is no earlier tag, so write `initial` instead of `v1.2.0` and review the whole repository.
3. `make bump-patch`, `make bump-minor`, or `make bump-major`. This runs the gate and `make verify`, then writes the version and changelog, commits, and tags.
4. `make release`. This runs `project-release` from `mk/project.mk`, then pushes the default branch and that one tag.

Do not push tags or create GitHub releases by hand; the guard blocks it, because that would skip the gate.

## When it goes wrong

- **The gate names unreviewed files:** review them, add a new `PASS` line that starts where the last one ended, and commit.
- **A review finds something serious:** write `Security gate: FAIL <base>..<end>`, fix it, then review again with a new `PASS` line in a later commit.
- **A bad version is out:** never move or delete its tag. Release a fix with `make bump-patch`.

Files that need no review are listed in `project.toml` under `[security]`. The version format is under `[version]`.
