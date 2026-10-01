# Local source CI

Issue #123 gate 3 establishes one versioned command surface for source-side CI.
The same command is intended for developer machines and GitHub-hosted runners:

```bash
python -m pip install -e '.[model,deployment,ci]'
python -m nox -s quality tests deployment package
```

The sessions are deliberately small and composable:

| Session | Gate-3 responsibility |
| --- | --- |
| `quality` | Python compilation, Ruff format/correctness lint, and Bash syntax/ShellCheck for both entrypoints and the deployment controller. Gate 4 adds the remaining tools sequentially. |
| `tests` | The authoritative Python/platform suite under pytest with coverage measurement. |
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

## Migration rule

Gate 3 does **not** retire any legacy workflow or checker. The monolithic
workflow invokes the shared Nox command and then continues running its existing
steps. Later gates may replace legacy orchestration only after equivalent or
stronger coverage is green on the same source SHA.

Coverage is measured here but no minimum is enforced yet. Gate 7 owns the
measured baseline and ratchet policy.

The `deployment` session is source-only. Passing it cannot promote a matrix
row to controller-qualified, software-qualified or physical-qualified.
