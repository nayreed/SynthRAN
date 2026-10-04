# Failure reporting

How SynthRAN code raises, records and reports failures.
`tests/test_failure_reporting.py` checks every rule marked **checked**.

## Exception classes

Package exception classes keep the ancestry their callers catch and add
`synthran.core.errors.SynthranError` as a second base (**checked**). Existing
`except RuntimeError`, `except ValueError` and domain `except` clauses keep
matching, and class identity is the same under every compatibility path.

| Class | Module | Ancestry |
|---|---|---|
| `ReservationError` | `synthran.testbed.reservation.pos` | `RuntimeError`, `SynthranError` |
| `FreshNodePreparationError` | `synthran.testbed.reservation.pos` | `ReservationError`; keeps `node`, `phase`, `record` and `cause` |
| `FreshNodePreparationCancelled` | `synthran.testbed.reservation.pos` | `ReservationError`; keeps `node` and `record` |
| `FreshPreparationError` | `synthran.testbed.reservation.pos` | `ReservationError`; keeps `nodes` and `failures` |
| `ReservationReleaseError` | `synthran.testbed.reservation.release` | `RuntimeError`, `SynthranError` |
| `TeardownError` | `synthran.testbed.teardown.state` | `RuntimeError`, `SynthranError` |
| `TeardownControllerError` | `synthran.testbed.teardown.controller` | `RuntimeError`, `SynthranError` |
| `AttachmentError` | `synthran.testbed.attachment` | `ValueError`, `SynthranError` |
| `PhaseTimingError` | `synthran.testbed.support.phase_timing` | `ValueError`, `SynthranError` |
| `ArchiveError` | `synthran.results.archive` | `RuntimeError`, `SynthranError` |
| `SoftwareBaselineError` | `synthran.qualification.baseline` | `RuntimeError`, `SynthranError` |
| `SoftwareCampaignError` | `synthran.qualification.campaign.software` | `RuntimeError`, `SynthranError` |
| `PhysicalCampaignError` | `synthran.qualification.campaign.physical` | `RuntimeError`, `SynthranError` |

Invalid input stays a `ValueError` (or a `ValueError` subclass) and an
operational failure stays a `RuntimeError` subclass. Raises are converted one
module family at a time; there is no mechanical replacement of `ValueError`.

## Failure metadata

`annotate(error, stage=..., code=..., evidence=...)` and the
`failure_stage(...)` context manager attach metadata to any exception without
changing its type or replacing it. The innermost stage wins, so the boundary
that knows the most precise stage names it. `failure_detail(error)` returns
the record below; its message and the cause's message are redacted with the
credential environment names in `CREDENTIAL_ENVIRONMENT`.

```json
{
  "schema": "synthran/failure-detail/v1",
  "type": "subprocess.CalledProcessError",
  "message": "...",
  "stage": "source-clone",
  "code": null,
  "evidence": null,
  "raised_in": "synthran.qualification.campaign.base",
  "cause": {"type": "...", "message": "...", "raised_in": "..."}
}
```

`raised_in` is the innermost `synthran` module on the traceback, so a failure
is not attributed to the module that only defines its class. `cause` is the
explicit cause, or the implicit context when it is not suppressed.

## Failure records

Every failure record keeps its existing fields and adds one `detail` object
(**checked**). `read_failure(record)` returns the detail of a current record
and derives the same fields from a record written before `detail` existed.

| Record | Producer | Existing fields | `detail.stage` |
|---|---|---|---|
| `failure.json` of a reader operation | `synthran.execution.runner` | `status`, `error` | `preparation`, `model`, `composition`, `service`, `path-plan`, `publish`, `collect`, `attestation` or `wrong-route` |
| `reader-cleanup-failure.json` | `synthran.execution.runner` | `status`, `error` | `reader-recovery` |
| `cleanup-failure.json` | `synthran.execution.runner` | `status`, `error` | `service-cleanup` |
| `operation.json` | `synthran.execution.runner` | `operation_id`, `status` | adds `failed_stage` when the operation failed |
| campaign `failure` in `campaign.json` and `active.json` | `synthran.qualification.campaign.base` | `phase`, `reason`, `row_id` | the campaign phase |
| fresh-node preparation `failure` | `synthran.testbed.reservation.pos` | `type`, `message` | the preparation phase |
| reservation evidence `failure` | `synthran.testbed.reservation.pos` | `type`, `message` | `reserve` |

The acceptance and teardown failure records (`phase`, `exit_code`, `reason`)
are written by shell scripts from a shell status and carry no Python
exception; `read_failure` reads them as they are. Distinct cleanup failures
keep their own files, and no record is overwritten by a later failure.

## Deployment stage ledger

`synthran.testbed.support.stages` writes `deployment-stages.json`
(`synthran/deployment-stages/v1`) into a deployment run directory. It is
derived from evidence the run already retains, records the SHA-256 digest of
each evidence file it read and never changes that evidence. The controller
writes it when it exits, without changing its exit status, and teardown
rewrites it, whatever the teardown outcome, so cleanup is recorded
(`tests/test_deployment_stages.py`).

| Stage | Derived from |
|---|---|
| `reserve` | `reservation` timing records, `reservation-authority.json` |
| `prepare` | pos image staging, reset, SSH readiness, boot parameter and reboot timing records |
| `bootstrap` | `kubernetes_bootstrap` timing record |
| `transport`, `core`, `ran` | `stack_deployment` timing records of each network play (scope `transport`, `core` or `ran`); a run without them shares its whole `stack_deployment` record; `ran` also holds `r2lab_rru_setup` |
| `ue` | `ue_setup` timing record |
| `acceptance` | `deployment-fingerprint.json` status and failure phase, `verification` timing record |
| `workload` | `operation.json` of the reader operations named with `--operation` |
| `cleanup` | `teardown-result.json` |

Each stage is `succeeded`, `failed`, `skipped`, `not-reached` or `pending`. A
stage without records is `skipped` when the run passed it, `not-reached` when
the run failed before it and `pending` while the run or its cleanup has not
finished. Passed and not reached follow the order the controller runs the
stages in: R2Lab RRU and UE setup run after Kubernetes bootstrap and before the
network plays, and cleanup runs whatever the outcome. `outcome` keeps the controller exit status, the
fingerprint failure and `failed_stage`, the first failed stage in that order.

## Recovery ownership and live state

Recovery acts only on what the failed run acquired and leaves every retained
record in place until a supported recovery has run:

- A retained reader service claim refuses a new reader operation, testbed
  teardown and the next campaign row. `synthran.execution.runner.recover`
  cleans only when the claim names the same output directory and operation,
  the retained path plan keeps its hash and the plan belongs to the attached
  deployment; it then removes only that operation's credentials. A refused
  recovery runs no playbook and changes no record (`tests/test_reader_runner.py`).
- Teardown fences only the endpoint it resolved, unchanged, and refuses one
  that another teardown fenced or that names another deployment. It records
  reservations kept with `--keep-reservations` as preserved without releasing
  them, releases only through the accepted run's own reservation evidence and
  never releases a retained success again
  (`tests/test_teardown_ownership.py`).
- A campaign's live workspace never overlaps its source checkout, and an
  unresolved `active.json` or unfinished campaign refuses the next campaign
  without changing any retained file (`tests/test_live_policy.py`).
- The qualification workflow keeps live state under
  `${HOME}/.synthran/live-rfsim-qualification` and
  `${HOME}/.synthran/live-r2lab-qualification`, outside every checkout it
  cleans. It removes only the disposable paths of its own run, and only the
  controller layer removes the checkout-local `.synthran`
  (`tests/test_workflow_migration.py`).

## Command-line behavior

Every package command runs inside `run_command` (**checked**). Exit statuses
are unchanged:

| Outcome | Exit status | Output |
|---|---|---|
| Success | 0 | Unchanged stdout |
| Usage error | 2 | argparse usage line |
| Expected failure (`SynthranError`, `ValueError`, `OSError`) | 1 | One `<program>: error: <message>` line on stderr |
| Failure a command already reports itself | 1 | Its existing message, unchanged |
| Unexpected exception | 1 | Python traceback |

The program names are those of the `synthran` command, for example
`synthran testbed state`. The proposed exit statuses 3, 4, 5 and 6 are not
adopted: `deploy.sh`, `run_deployment.sh`, the Ansible tasks and the
qualification workflow only distinguish zero from non-zero, and the
acceptance and teardown records keep the shell's own status. Adopting them
needs a separately reviewed transition with tests of each caller.

The standalone host agents (`synthran.agents.*` and
`synthran.execution.translation`) are copied to hosts and import only the
standard library, so they keep their own output and do not use this boundary.

## Frozen model boundary

The frozen model and Ambient-IoT code are unchanged. Its exceptions keep their
types; the callers outside it stamp them with a stage: `model-run` for
`synthran model run` and `model` for a reader operation. A frozen-model origin
is visible as `raised_in` under `synthran.model` or `synthran.ambient_iot`.
The same exit policy applies: an expected exception is one line with status
1, any other keeps its traceback.

## Diagnostics

Diagnostics use the `synthran` logger on stderr; stdout stays reserved for the
machine-read results and the operator progress output that callers and tests
rely on. `SYNTHRAN_LOG_LEVEL` sets the level (default `WARNING`); at `DEBUG`
the traceback of a reported failure is logged before its one-line message.
Logged text is redacted like failure details.
