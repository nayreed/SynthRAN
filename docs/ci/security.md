# Security and dependency controls

The repository is private and personally owned on GitHub Pro. GitHub's secret
scanning, dependency review and code-scanning upload need paid security
features on such a repository, so each control below either uses the GitHub
feature that the plan includes or runs an open-source equivalent in CI and
retains its report. Reviewed exceptions live in
[`security-policy.json`](security-policy.json), each with a reason and a
review-by date; an exception past its date stops applying.

| Control | Where | What fails |
| --- | --- | --- |
| CodeQL | `codeql.yml` on every `main` push and weekly | A finding at or above the policy's blocking security severity (7.0, high and critical) that is not a current reviewed exception. The full SARIF is retained for 30 days. |
| Python vulnerabilities | `nox -s security` in `security.yml` on every PR, `main` push and weekly | Any known vulnerability in the frozen set of every pinned dependency group in `pyproject.toml`, reported by `pip-audit --strict`, that is not a current reviewed exception. |
| Dependency review on pull requests | the same session on every PR | A PR that pins a vulnerable version fails the audit before merge. |
| Secrets | the same session | `detect-secrets` finds a secret in a tracked file that is not in `.secrets.baseline`. The baseline holds only reviewed test values; commit SHAs and image digests are hex by design, so the hex-entropy detector is off. |
| Scorecard | `security.yml` on `main` and weekly | Results are retained as SARIF; publishing is off for a private repository. |
| Dependabot | `.github/dependabot.yml` | Weekly version updates for the pinned Python dependencies and the full-SHA action pins. |
| Token permissions | every workflow | `tests/test_security_controls.py` fails if any workflow or job requests a `write` permission. |
| Action pins | every workflow | `tests/test_workflows.py` fails on an external action that is not pinned to a full commit with a version comment. |

## Capabilities the plan does not include

- **GitHub secret scanning and push protection.** Replaced by the
  `detect-secrets` audit above.
- **Code-scanning alerts and dependency review.** CodeQL and Scorecard keep
  their SARIF as artifacts and the CodeQL gate enforces the policy; the
  dependency audit runs on pull requests instead of the dependency-review
  action.
- **Branch protection and rulesets** are available on GitHub Pro. The required
  settings are listed in the release and governance section of #163 and are
  applied by the repository owner.

## OCI components

SynthRAN builds and publishes no container image. Its deployments run upstream
5G core, RAN and UE images selected by the pinned upstream charts, and the
cluster snapshot in the deployment evidence records the digest-qualified
image ID of every running container. The OCI build,
scanning, SBOM and attestation requirements therefore have no SynthRAN
component to apply to. A component promoted to an image later must add them
before its architecture is claimed as supported.
