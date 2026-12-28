# Custom Semgrep Rules & Tests

Project-specific Semgrep rules live in this directory and are executed by `make security-scan` (`scripts/security_scan.py`) against `security.semgrep_roots` configured in `project.toml`.

## Adding a Rule & Test Pair

1. Add or edit a rule file `<lang>.yml` (for example `python.yml`, `ts.yml`, `go.yml`).
2. Create a matching test fixture `<lang>.<ext>` (for example `python.py`, `ts.ts`, `go.go`) containing both positive (`# ruleid: <rule-id>`) and negative (`# ok: <rule-id>`) cases using the target language's comment syntax.
3. Ensure the file extension is included in `[security].semgrep_local_extensions` in `project.toml`.
4. Validate rule fixtures locally:

```bash
semgrep --test security/semgrep/
```

`scripts/security_scan.py` runs `semgrep --test` when local `.yml` rules are present, and fails closed if any rule lacks passing test fixtures.
