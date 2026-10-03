# CI qualification baseline — issue #123, gate 0

Starting source: `3ebacd05974397e9657b7b1d03c8070985e62916` (main after #152 and #153).
The machine-readable [inventory](baseline-inventory.yml) freezes all 14 workflows,
9 test modules (69 test methods), 43 source checkers and one artifact validator.
Every entry records its original SHA-256, purpose, owner and intended migration
location. Workflow entries retain every step and command, including inline tests,
so equivalence cannot silently ignore assertions that have no checker filename.
This is a historical snapshot, not a claim that future destinations already exist.

## Baseline defects found before migration

- Main's [CI run](https://github.com/nayreed/SynthRAN/actions/runs/36857125874)
  failed two retirement tests: the restored README lacked its forward-architecture
  authority paragraph. All 69 tests ran; 67 passed. Restore only that link.
- Main's [CodeQL run](https://github.com/nayreed/SynthRAN/actions/runs/36857125787)
  passed. The remaining workflows do not run on main pushes, so their absence is
  not a green result.
- OAI RFSIM UE contracts targeted only PRs against the retired `rework` branch.
  Software UE diagnostics ran only for a narrow file-path filter. Both must run
  for every PR during baseline establishment; their existing test steps remain.
- `check_reader_service_contract.py` is an intentional wrapper for the retained
  unittest module. It is migration debt, not additional independent coverage.
- `check_issue124_regressions.py` also invokes three predecessor checkers. Preserve
  its additional regression assertions when removing duplicate invocations later.

## Workflow ownership

| Workflow | Baseline responsibility |
| --- | --- |
| ci.yml | Package metadata/import, model/reader/service semantics, retirement, archive, accepted state, YAML and presentation |
| codeql.yml | Python security analysis |
| reference-contract.yml | Exact upstream checkout, source delegation and resource/bootstrap ownership |
| reservation-authority.yml | Provider policy, POS/R2Lab fakes, imaging order, CLI, failure evidence and timing |
| host-bootstrap-contract.yml | Host policy, SOP preflight, reconciliation, storage, yq lifecycle and Ansible plans |
| transport-contract.yml | N2/N3/N4 ownership and pinned upstream boundary |
| core-lifecycle-contract.yml | OAI/Open5GS/free5GC ownership, profile rendering, negative validation and syntax |
| oai-rfsim-ue-contract.yml | OAI software UE authority and physical verifier syntax |
| oai-n320-contract.yml | Pinned OAI helper prerequisites, local N320 adaptation and legacy absence |
| srsran-contract.yml | Chart/reference contracts, RAN transition, image digests, RFSIM/N320 rendering and syntax |
| r2lab-ue-contract.yml | Selected physical UE lifecycle, identity fixtures, reader semantics and syntax |
| selected-cleanup-contract.yml | Exact resource cleanup, release and secret handling |
| software-ue-acceptance-diagnostics.yml | Stage-specific software UE diagnostics |
| reopened-predecessor-contracts.yml | Retained issue 50/53 regressions |

All these checks currently run without testbed access. An upstream checkout,
registry query or GitHub-hosted privileged fixture does not constitute live
SOP/R2Lab qualification. No old checker or workflow is deleted at gate 0.

## Exit evidence

Gate 0 passed on `410b135e0ac8fda6e05d2f2a0f81841757d9d5f7`: all 14 workflows
succeeded. [Retained run identities](baseline-runs.json) record the exact candidate
and run URLs. The original 69-test suite also passed locally on Python 3.12;
GitHub CI ran the authoritative Python 3.11 suite.
