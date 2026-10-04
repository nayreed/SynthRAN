# Local source CI

SynthRAN exposes one versioned Nox session surface for source-side CI. The full
local command runs all source blocks in sequence; GitHub calls the same sessions
through reusable workflows:

```bash
python -m pip install -e '.[model,deployment,ci]'
python -m nox -s quality tests contracts deployment package
```

The sessions are deliberately small and composable:

| Session | Responsibility |
| --- | --- |
| `quality` | Fail-fast source boundary: dependency-free compilation/public import/Bash/retirement/presentation sanity first; Ruff next; ShellCheck/yamllint/actionlint/mypy/schema+CI inventory after that; ansible-lint last. |
| `tests` | Authoritative Python 3.11 full source suite and coverage producer. On `main`, GitHub also runs the same source suite through `tests312` and `tests313` compatibility sessions without duplicating coverage artifacts. |
| `contracts` | Permanent deterministic platform tests under `tests/platform/`. |
| `deployment` | Portable qualification/inventory tests plus Ansible syntax checks for retained service playbooks. It does not claim SOP or RF qualification. |
| `package` | Fresh tracked-source staging, isolated sdist/wheel build, strict Twine, archive payload checks, clean installed wheel/CLI/resource/import smoke and retained artifacts. |

Tool versions are pinned in `pyproject.toml` under the `ci` extra. The Nox
sessions use the same pinned pytest/coverage/build versions so GitHub does not
own an implicit second toolchain.

Quality deliberately stages its environment instead of installing the complete
quality stack before doing work. Compilation, the public package/CLI import
smoke, Bash syntax, retirement reachability, and repository-presentation sanity
run before third-party quality tools are installed. Ruff is installed and run
next. ShellCheck, yamllint, actionlint, the declared strict mypy scope, source
configuration validation and CI migration accounting follow. The heavier
Ansible quality stack is installed only after those checks pass, and
`ansible-lint --profile=safety` remains mandatory. Full package-wide import
smoke remains in `tests`, where the model/deployment extras are legitimately
available.

ShellCheck is installed through the pinned `shellcheck-py` distribution, so the
shared session does not depend on the host's ShellCheck version. Its scope covers
the three shell entrypoints and versioned deployment fixture scripts. The cancellation callback has a narrow SC2329
exception because it is invoked through signal traps. See
[quality-tool research](quality-tool-research.md) for the measured findings,
behavior-preserving fixes, and subsequent tool boundaries.

YAML policy is versioned in `.yamllint.yml`. The session checks tracked YAML/CFF
files, including workflows, scenarios, Ansible and CI inventories. Document-start
markers are optional, and line length is unrestricted to preserve embedded
scripts. The one raw Helm template is excluded until rendering in the
OAI N320 deployment contract; the roadmap issue form retains its intentional Markdown blank
lines. All other default rules remain active, with explicit boolean spelling,
two-space indentation and consistent sequence indentation per file.

Committed source configuration is validated through production parsing contracts,
not a workflow-only heredoc. The quality session runs
`tests/test_source_configs.py`, which checks the deployment-matrix JSON Schema
and semantic authority, all committed network profiles, the UE catalog, every
supported core/RAN topology pair, the reference Ambient-IoT configuration,
`pyproject.toml`, and `CITATION.cff`. This is source validation only; it does
not claim deployment rendering or live qualification.

## GitHub workflow architecture

The public `ci.yml` is orchestration only: it calls one reusable workflow per
source block and aggregates their results. Quality is the prerequisite for the
Python, Contracts, Deployment and Package blocks, so a cheap source-quality
failure prevents those more expensive jobs from starting. The full local Nox
surface uses `stop_on_first_error` for the same reason: once Quality fails, later
sessions do not continue.

Seven workflow files own the complete GitHub source surface:

| Workflow | Responsibility |
| --- | --- |
| `ci.yml` | PR/main entrypoint, Quality prerequisite and the single `Required` aggregate status. |
| `_quality.yml` | Shared fail-fast Quality session. |
| `_python.yml` | Python 3.11 coverage on every run; 3.12/3.13 compatibility on `main`. |
| `_contracts.yml` | Deterministic platform contracts. |
| `_deployment.yml` | Portable contracts; one job running all 27 canonical source rows (`deployment_rows`) and the pinned external-source contracts; disposable-host bootstrap. |
| `_package.yml` | Independent built-package qualification and artifacts. |
| `codeql.yml` | Security analysis on every `main` push and weekly. |
| `_qualification.yml` | Shared protected Duckburg pipeline called only by the manual `controller-qualification.yml`, `integration-rfsim.yml` and `hil-r2lab.yml` launchers. |

The 13 legacy workflows were retired after all 15 old/new entry workflows and
all 39 reusable CI jobs passed on `0678acabdaefa8960d96b137499f6a2d1cdadc95`.
The [migration inventory](workflow-migration.yml) retains every old workflow's
content/command hashes, replacement owners, exact-SHA run URLs and replacement
job evidence. [CI run 36968025745](https://github.com/nayreed/SynthRAN/actions/runs/36968025745)
is the replacement proof. Tests enforce the seven-file architecture, immutable
Action pins, ownership accounting and the absence of embedded Python/heredoc
assertions or historical issue/sub labels in active workflow steps.

Coverage policy is versioned in `docs/ci/coverage-baseline.json`. Python 3.11
is the sole coverage authority and publishes XML/JSON evidence; the configured
minimum is a non-decreasing ratchet derived from a measured green SHA. Python
3.12 and 3.13 run the same source test tree for compatibility without publishing
duplicate coverage artifacts.

### Hosted runner cost

Private-repository hosted jobs are billed per job, each rounded up to a whole
minute, so many short jobs cost far more than their run time. The source CI
therefore keeps every check but runs them in few jobs:

- `deployment_rows` runs all 27 canonical rows one after another in one job,
  with a log group per row, an error annotation per failed check and a row
  table in the step summary. A failed row does not stop the later rows; the
  session fails at the end. The same session runs locally with the pinned
  external sources checked out at the workflow paths, optionally limited to
  rows given as positional arguments.
- Pull requests run Python 3.11 only; pushes to `main` add 3.12 and 3.13.
- CodeQL scans `main` on every push and weekly, not each pull-request push.
- One `Required` job aggregates the blocks.

### Duckburg fallback

Self-hosted runners are not billed. When hosted minutes are unavailable (a
failed payment or a reached spending limit stops hosted jobs before they
start), set the repository variable `SYNTHRAN_CI_RUNNER` to `duckburg` under
Settings → Secrets and variables → Actions → Variables, and bring the Duckburg
runner online. `ci.yml` then passes the Duckburg labels to every source CI job
and runs `Required` there, and the qualification `Authorize exact source` job
follows the same switch. Delete the variable to return to hosted runners.

- Pull requests from forks always stay on hosted runners.
- `Disposable host bootstrap` mutates the machine it runs on, so it runs only
  on a hosted runner and is skipped while the fallback is on; `Required`
  treats the skipped job as part of a successful `Deployment` block.
- CodeQL stays on hosted runners and does not run while hosted minutes are
  unavailable.
- Duckburg runs one job at a time, so CI jobs queue behind each other and
  behind any running qualification.
- `actions/setup-python` has no builds for Duckburg's Debian 12, so each job
  there runs from a virtual environment made with the native `python3.11`,
  as the qualification pipeline does. Only the Python 3.11 suite runs; the
  3.12 and 3.13 suites need hosted runners. The authorize job needs `curl`
  and `jq` on the runner.

Protected qualification (`_qualification.yml`) accepts a pull-request CI run
only in debug mode. Qualification mode requires a successful `push` or
`workflow_dispatch` CI run on the exact target SHA, which is the full CI that
runs once the source is on `main`.

The `deployment` session remains a separate Python 3.11 source-only block and
is deliberately not multiplied across the compatibility matrix. Passing it
cannot promote a matrix row to controller-qualified, software-qualified or
physical-qualified.

## Built package qualification

`python -m nox -s package` builds from a fresh copy of tracked working-tree files
(stage newly added files first). PyPA build creates the sdist and then builds the
wheel from it with the pinned isolated backend. Twine checks both archives.
`tests/test_package.py` compares all tracked `synthran/` bytes with both payloads
and rejects any unexpected wheel or sdist content. Legal notices remain included.
Repository deployment code, tests, tools and results are not distributed; the
package-owned reader/MQTT Ansible resources are required runtime data.

A new venv installs the wheel with base dependencies only. From outside the
checkout, isolated Python verifies installed module origin, CLI parsing, matrix
loading and resources; the installed console script exercises command help.
The same wheel's model/deployment extras are then installed and every package
module imported. No editable installation or test/build dependencies can satisfy
the installed-runtime checks. This does not make `deploy.sh` wheel-distributed.

`artifacts/package/` contains the sdist, wheel, SHA-256 payload/archive manifest,
JUnit results and base/extras smoke reports. GitHub retains that directory for
14 days as `package-<workflow SHA>`, including available diagnostics on failure.
These are source/package qualification artifacts, not published releases.

## External source and disposable-host execution

Reusable Deployment also runs `python -m nox -s deployment_sources`. It installs
pinned Ansible collections, materializes the production pinned 5g-Ansible cache,
and requires the reviewed checkouts at `open5gs-source`, `free5gc-source`, `chart`
(srsRAN) and `oai5g-rru-reference`. Their exact revisions remain in
`_deployment.yml` and the corresponding source contracts. Local paths can be
provided after `--`, for example `--chart-root /path/to/reviewed/srsran-helm`.
Helm must be on PATH. This session fails for missing prerequisites and resolves
both chart-selected srsUE and N320 gNB images through the real registry client;
the resolved UE image is used by the RFSIM render and retained in JUnit properties.

`python -m nox -s hosted_bootstrap` is an explicit, separate disposable
GitHub-hosted runner session. It executes mounted/unmounted loop-storage and
fresh/preserve bootstrap fixtures. It requires GitHub-hosted runner identity and
passwordless sudo, and is excluded from ordinary local CI/test discovery.
Never invoke it on a controller or testbed. These local fixtures do not prove
SOP or RF operation. Fixture scripts, expected behavior and assertions are
versioned under `tests/deployment/`; workflow YAML only selects and invokes them.

Both jobs feed the existing Deployment/Required boundary and retain JUnit results
for 14 days. The equivalence run executed all 42 external-source tests and both
host-bootstrap tests without skips. Source checks and fixture execution remain
below controller, software and physical qualification; the canonical matrix
continues to record 21 source-qualified rows and six unsupported physical
UERANSIM rows.
