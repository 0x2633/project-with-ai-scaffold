# Security Assessment Report: <Sprint N / Release vX.Y.Z batch>

<!--
How reviews and gate lines work: `docs/modules/release.md`.
For release batches, name the file `security_report/batch-<version>_security_review.md`
and use title `Release <version> batch`.
Severity uses CVSS v3.1 base score computed by tooling (e.g., Python `cvss`), not by hand.
Write only high-level evidence summaries; never include copy-pasteable exploit payloads.
-->

## 1. Document Control

| Item | Detail |
| --- | --- |
| Document | <Sprint N / Release vX.Y.Z> Security Review Report |
| Version | 1.0 |
| Date | YYYY-MM-DD |
| Classification | Confidential — Project Team Only |
| Reviewers | <Reviewer / Subagent Role & Model> |
| Target Range | `<base_ref>..<end_sha>` (branch `<branch>`) |

| Version | Date | Change |
| --- | --- | --- |
| 1.0 | YYYY-MM-DD | Initial report |

### Security Gate Line

For the first release, `<base>` is the word `initial`. Otherwise replace `<base>` and `<end sha>` with real refs before committing (`scripts/check_security_gate.py` parses lines starting at column 0):

- Passing gate syntax (exact prefix at start of line):
  `Security gate: PASS <base>..<end sha>`
- Failing gate syntax (when Critical/High findings block release; remediate in later commits and add a subsequent PASS line covering through the fix commit):
  `Security gate: FAIL <base>..<end sha>`

## 2. Executive Summary

<Overall risk conclusion (2–4 sentences): gate verdict, highest-severity finding, and top priority action.>

| Severity | In Scope | Pre-existing (Out of Scope) |
| --- | --- | --- |
| Critical | 0 | 0 |
| High | 0 | 0 |
| Medium | 0 | 0 |
| Low | 0 | 0 |
| Informational | 0 | 0 |

## 3. Scope

**In Scope**: <Features, commit range, primary modified files/modules>

**Out of Scope**: <Generated files, untouched modules, live dynamic testing, etc.>

## 4. Methodology

1. **Automated Scans (Gate 1)**: `make security-scan` (`gitleaks`, `osv-scanner`, `Semgrep`) and project test suites; see Appendix A.
2. **Source Review (Gate 2)**: Independent fresh-context adversarial review of the diff against expected security properties.
3. **False-Positive Filtering**: Each candidate finding independently verified; only findings with confidence ≥ 8/10 retained.
4. **Scoring**: CVSS v3.1 base score mapped via Section 6.

## 5. Limitations & Assumptions

- <Unverified runtime/environment configurations>
- <Tests not executed and why>

## 6. Risk Rating & Handling

| Severity | CVSS v3.1 Base Score | Action |
| --- | --- | --- |
| Critical | 9.0–10.0 | Fix via TDD before merge / `make bump-*`, then re-run gates |
| High | 7.0–8.9 | Fix via TDD before merge / `make bump-*`, then re-run gates |
| Medium | 4.0–6.9 | Say how likely it is and what it would cost. Likely or costly -> open a task in `docs/tasks/`; otherwise -> keep it in this report with the reason |
| Low | 0.1–3.9 | Same as Medium |
| Informational | N/A | Record only |

## 7. Findings Summary

| ID | Title | Severity | CVSS | CWE | Status | Issue or Rating |
| --- | --- | --- | --- | --- | --- | --- |
| SEC-01 | <Title> | Medium | 5.4 | CWE-xxx | Open | `#xx` or `<prob, sev, reach (below)>` |

## 8. Detailed Findings

### SEC-01: <Title>

| Field | Value |
| --- | --- |
| Severity | <Severity> |
| CVSS v3.1 | <score> (`CVSS:3.1/AV:_/AC:_/PR:_/UI:_/S:_/C:_/I:_/A:_`) |
| CWE | CWE-xxx <Name> |
| OWASP Top 10:2021 | Axx:2021 <Name> |
| Location | `path/to/file:line` |
| Verification | <TRUE_POSITIVE / PARTIAL, confidence x/10> |
| Status | Open (`#xx`) or below-threshold rating |

**Description**: <What the issue is and where it occurs>

**Impact**: <Who is affected and what can happen>

**Evidence**: <High-level summary and code location; no copy-pasteable exploit steps>

**Scoring Rationale**: <Justification for judgment-dependent vector metrics and alternative score>

**Remediation**: <Concrete fix guidance>

**References**: <CWE / official documentation links>

## 9. Pre-existing Out-of-Scope Issues

<Same format as Section 8 using IDs `PRE-01`, `PRE-02`, ...>

## Appendix A: Automated Scan Results

| Tool | Version | Scope | Result | Notes |
| --- | --- | --- | --- | --- |
| gitleaks | x.y.z | `<base>..HEAD` + working tree | | |
| osv-scanner | x.y.z | Configured lockfiles (`project.toml`) | | |
| Semgrep | x.y.z | Configured `semgrep_roots` & packs | | |
| Project security/unit tests | — | <test targets> | | |

## Appendix B: Expected Security Properties Verified

| # | Property | Outcome |
| --- | --- | --- |
| 1 | | |
