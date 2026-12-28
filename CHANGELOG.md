# Changelog

## [0.1.0] - 2026-12-28

First version, rebuilt from `project_template` as a small core with eight optional modules.

### Fixed compared with `project_template`

- `make verify` fails when lint or tests are not connected, do nothing, or run zero tests.
- Generated projects no longer contain the scaffold's own tests, including the one that banned the owner's GitHub name.
- CI runs the project's own lint and tests through `make verify`.
- The first release no longer needs an earlier `v*` tag: its review starts at `initial`.
- A Semgrep root of `"."` means the whole repository, and code outside the roots fails the scan.
- The project's linter no longer reports the scaffold's own scripts.
- A lockfile without packages is not reported as a broken vulnerability scan.
