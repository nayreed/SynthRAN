# Local source CI

Issue #123 gate 3 establishes one versioned command surface for source-side CI.
The same command is intended for developer machines and GitHub-hosted runners:

```bash
python -m pip install -e '.[model,deployment,ci]'
python -m nox -s quality tests contracts deployment package
```

The sessions are deliberately small and composable:

| Session | Gate-3 responsibility |
| --- | --- |
| `quality` | Python compilation, Ruff format/correctness lint, Bash syntax/ShellCheck, strict yamllint, ansible-lint, actionlint, progressive mypy, and deterministic validation of committed schemas/configuration. |
| `tests` | The authoritative Python/platform suite under pytest with coverage measurement. |
| `contracts` | Deterministic file-backed platform contracts retained during migration. Gate 8 moves their `tools/check_*.py` implementations into structured tests. |
| `deployment` | Portable qualification/inventory tests plus Ansible syntax checks for retained service playbooks. It does not claim SOP or RF qualification. |
| `package` | Isolated sdist/wheel build. Gate 10 adds clean-wheel installation, Twine and package-data assertions. |

Tool versions are pinned in `pyproject.toml` under the `ci` extra. The Nox
sessions use the same pinned pytest/coverage/build versions so GitHub does not
own an implicit second toolchain.

ShellCheck is installed through the pinned `shellcheck-py` distribution, so the
shared session does not depend on the host's ShellCheck version. Its scope covers
all three tracked shell scripts. The cancellation callback has a narrow SC2329
exception because it is invoked through signal traps. See
[quality-tool research](quality-tool-research.md) for the measured findings,
behavior-preserving fixes, and subsequent tool boundaries.

YAML policy is versioned in `.yamllint.yml`. The session checks tracked YAML/CFF
files, including workflows, scenarios, Ansible and CI inventories. Document-start
markers are optional, and line length is unrestricted to preserve embedded
scripts. The one raw Helm template is excluded until rendering in the retained
OAI N320 contract; the roadmap issue form retains its intentional Markdown blank
lines. All other default rules remain active, with explicit boolean spelling,
two-space indentation and consistent sequence indentation per file.

Committed source configuration is validated through production parsing contracts,
not a workflow-only heredoc. The quality session runs
`tests/test_source_configs.py`, which checks the deployment-matrix JSON Schema
and semantic authority, all committed network profiles, the UE catalog, every
supported core/RAN topology pair, the reference Ambient-IoT configuration,
`pyproject.toml`, and `CITATION.cff`. This is source validation only; it does
not claim deployment rendering or live qualification.

## Migration rule

Gate 3 does **not** retire any legacy workflow or checker. Gate 5 extends the
shared command with a `contracts` session before reusable workflows are introduced.
The monolithic workflow invokes that shared command and then continues running its
existing contract steps, providing same-SHA overlap until later migration gates. Later gates may replace legacy orchestration only after equivalent or
stronger coverage is green on the same source SHA.

Coverage is measured here but no minimum is enforced yet. Gate 7 owns the
measured baseline and ratchet policy.

The `deployment` session is source-only. Passing it cannot promote a matrix
row to controller-qualified, software-qualified or physical-qualified.
