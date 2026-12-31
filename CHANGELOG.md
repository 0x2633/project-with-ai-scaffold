# Changelog

## Unreleased

### Added

- The scaffold is released under the MIT License. The `LICENSE` file is not copied into generated projects.

## [0.1.4] - 2026-12-30

### Fixed

- With the language "other", lint no longer passes after seeing only the scaffold's scripts. It fails until `source_extensions` in `project.toml` lists the endings of your source files and one such file exists.

### When you update a project whose language is "other"

`make verify` fails until you list the endings, for example:

```toml
[checks]
source_extensions = [".java"]
```

## [0.1.3] - 2026-12-30

### Fixed

- Go projects with dependencies can pass `make verify`. The vulnerability scan gave osv-scanner `go.sum`, which it cannot read; it now gives it the `go.mod` beside it.
- When osv-scanner cannot read a lockfile, the scan says so. Before, it blamed the network.

## [0.1.2] - 2026-12-28

Four problems found by building a small todo project from an empty folder.

### Fixed

- Python projects come with a `pyproject.toml`, so `make setup` works right away.
- `make doctor`, `make setup`, lint, and tests fail when the file that declares the dependencies is missing (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `pubspec.yaml`).
- Lint fails while the project has no source file of its own. Before, it could pass after seeing only the scaffold's scripts.
- Python lint and tests run the tools the project declares, never a copy from elsewhere on the computer.
- Install hints for the scanners name Homebrew on macOS only.
- An emoji in the project name no longer breaks `project.toml`.
- `make bump-*` also updates the version in `uv.lock`, and the security gate accepts that one change.

### When you update a Python project from 0.1.1

`mk/project.mk` is yours, so an update does not change it. Set these two lines yourself:

```make
LINT_CMD = uv run --locked python -m ruff check .
TEST_CMD = uv run --locked python -m pytest
```

## [0.1.1] - 2026-12-28

First version, rebuilt from `project_template` as a small core with eight optional modules.

### Fixed compared with `project_template`

- `make verify` fails when lint or tests are not connected, do nothing, or run zero tests.
- Generated projects no longer contain the scaffold's own tests, including the one that banned the owner's GitHub name.
- CI runs the project's own lint and tests through `make verify`.
- The first release no longer needs an earlier `v*` tag: its review starts at `initial`.
- A Semgrep root of `"."` means the whole repository, and code outside the roots fails the scan.
- The project's linter no longer reports the scaffold's own scripts.
- A lockfile without packages is not reported as a broken vulnerability scan.
