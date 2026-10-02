# Gate 4 quality-tool decisions

Research date: 2026-10-01. These are implementation decisions and measured
source findings, not evidence that later gates have passed.

## Preserve behavior while enabling Ruff

Ruff distinguishes safe from unsafe fixes. Do not batch-apply unsafe fixes to
make CI green: E712 explicitly warns about libraries that overload equality.
The packet-analysis collision column uses vectorized pandas equality; `.eq(True)`
and `.eq(False)` preserve those masks without converting a Series to a scalar
truth value. Standalone checker imports after repository-path setup need narrow
E402 exceptions, not a project-wide import-order exemption. [1, 2]

After lint corrections, run both `ruff check` and `ruff format --check` over the
same declared surface. A lint-clean edit can still violate the formatter, as the
readiness-test lambda-to-function conversion demonstrated. Both commands belong
in the shared Nox quality session.

## ShellCheck scope and measured debt

The current tracked shell surface is `deploy.sh`, `teardown.sh`, and
`deployment/scripts/run_deployment.sh`. Use a pinned ShellCheck binary through
the versioned local runner, so developer and GitHub results use the same tool.
Checking only the top-level entrypoints misses the deployment process owner.

ShellCheck 0.11.0 (shellcheck-py 0.11.0.1), measured against the source tree at
`77dec0aa334ae9753516c6a8c14b75ca2d939071`, reports:

| Finding | Count | Required disposition |
| --- | ---: | --- |
| SC2034, unused broker default | 1 | Verify the value has no consumer; remove unused assignments without shifting the scenario-default tuple. |
| SC2329, cancellation callback | 1 | Keep the callback: INT/TERM traps invoke it. Document a function-local exception. |
| SC2004, indexed-array assignment | 3 | Use the arithmetic index variable directly; preserve argument-array semantics. |

ShellCheck documents trap-invoked functions as an SC2329 limitation. This warrants
a targeted directive, not deletion of cancellation handling or a global rule
disable. Array-index fixes must retain quoted replacement values. [3, 4, 5]

## Subsequent quality tools

Enable each only after its predecessor is verified. These scopes guide the next
measurements; they are not a waiver for unresolved findings.

- **yamllint:** enumerate tracked YAML/CFF inputs, avoiding generated evidence and
  virtual environments. Preserve block-scalar script contents. Treat GitHub's
  `on` key explicitly when choosing YAML truthiness rules. Templates requiring
  rendering need separate rendered validation rather than pretending raw Jinja
  is plain YAML. Configuration controls file discovery and exclusions. [6]
- **ansible-lint:** supply the actual role paths and pinned collection dependencies.
  Offline mode disables dependency installation and schema refresh; it does not
  provide absent dependencies. Select and document a profile after measuring its
  findings. A `min` pass proves loadability, not the stronger safety rules. The
  named `production` profile targets Ansible Automation Platform certification;
  its name alone is not the definition of this project's production readiness.
  Keep syntax checks and source/render contracts independently visible. [7, 8]
- **actionlint:** validate expressions, workflow dependencies and reusable calls.
  Explicitly install/configure its ShellCheck and Pyflakes integrations: automatic
  executable discovery otherwise changes coverage between environments. Pyflakes
  integration recognizes `shell: python`, not arbitrary Python heredocs inside
  Bash. The workflow consolidation moved those fixtures/assertions into versioned
  tests and scripts; `tests/test_workflow_migration.py` guards that boundary. [9]
- **types/import/schema:** declare the typed modules and prove imports and canonical
  config validation separately. Do not count compilation as an import or schema
  check, or silence errors with project-wide ignores to claim gate completion.

## Primary sources

1. [Ruff fix safety](https://docs.astral.sh/ruff/linter/#fix-safety)
2. [Ruff E712](https://docs.astral.sh/ruff/rules/true-false-comparison/)
3. [ShellCheck SC2329](https://www.shellcheck.net/wiki/SC2329)
4. [ShellCheck SC2004](https://www.shellcheck.net/wiki/SC2004)
5. [ShellCheck SC2034](https://www.shellcheck.net/wiki/SC2034)
6. [yamllint configuration](https://yamllint.readthedocs.io/en/stable/configuration.html)
7. [Ansible Lint profiles](https://docs.ansible.com/projects/lint/profiles/)
8. [Ansible Lint configuration](https://docs.ansible.com/projects/lint/configuring/)
9. [actionlint checks](https://github.com/rhysd/actionlint/blob/main/docs/checks.md)
