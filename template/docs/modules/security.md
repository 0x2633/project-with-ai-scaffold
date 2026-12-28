# Module: security

**Problem:** secrets, known vulnerabilities, and unsafe code reach the repository unnoticed.
**Turn on when** the project has dependencies or is pushed anywhere.
**Turn off when** your platform runs equivalent scans on every change and blocks on them.

`make security-scan` runs as part of `make verify`. It needs gitleaks, osv-scanner, and Semgrep in at least the versions in `security/scanners.env`, and a network connection. `make doctor` says what is missing. A tool that is missing, too old, or cannot reach the network fails the scan; `SKIP` means there was nothing of that kind to check.

| Finding | What to do |
| --- | --- |
| Secret | Remove it. If it was ever pushed, treat it as leaked and replace it. Rewriting history needs the user's approval |
| Known vulnerability | Upgrade. If you cannot yet, add an entry with a reason and an end date within 90 days to `security/osv-scanner.toml` |
| Unsafe code | Fix it. A false positive goes in `security/semgrep-allowlist.toml` with a reason |
| Dependencies without a lockfile | Commit the lockfile |
| Source files outside `semgrep_roots` | Add the folder in `project.toml` |

Comments such as `nosemgrep` and `gitleaks:allow` have no effect, so every exception is visible in `security/`. An exception that nothing uses fails the scan too.

Semgrep does not read notebooks (`.ipynb`); gitleaks does. Keep logic worth checking in ordinary source files. Your own rules go in `security/semgrep/`.
