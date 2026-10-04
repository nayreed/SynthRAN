# Live qualification campaign lifecycle

The software campaign (`synthran.qualification.campaign.software`, SOP with
RFSIM radios) and the physical campaign
(`synthran.qualification.campaign.physical`, SOP with R2Lab N300/N320 radios)
run canonical matrix rows one at a time through the production `deploy.sh`
and selected `teardown.sh`. This record compares them step by step, so that
code is shared only where the call order and the decisions really match.
`tests/test_campaign_lifecycle.py` drives both campaigns through these steps
with recording fakes and checks the order, the journals and every failure
outcome below.

Steps marked shared run the same code in
`synthran.qualification.campaign.base`, configured by each campaign's
`CampaignKind` (error class, messages, journal identity fields and export
files). The workspace fencing is shared through
`synthran.qualification.policy.common`. Everything else stays in the
campaign's own module.

## Live output

`synthran.qualification.campaign.console` reports progress for both
campaigns. Each phase change prints a timestamped `Row i/N <row> > <phase>`
line with the time the previous phase took. The `deploy.sh` and
`teardown.sh` exit statuses are printed too, and so is the run identity.
Under GitHub Actions:

- Each Ansible play from `deploy.sh` is a collapsible log group, folded by
  `deployment/scripts/filter_ansible_output.py`.
- The `teardown.sh` output is one group per row.
- A failed or unreachable Ansible host and a failed campaign each raise an
  error annotation naming the play and task, or the row and phase.
- The campaign appends a row table to `GITHUB_STEP_SUMMARY`: result,
  duration, time per phase and retained run for every row, with rows after
  a failure marked not reached.

This output reports progress only. The campaign journals stay the record.

## Steps

| # | Step | Software | Physical | Shared |
|---|---|---|---|---|
| 1 | Inputs | Target and workflow-control SHAs; positive integer minimum coverage (`ValueError`); nine RFSIM rows, or one row in debug mode | Target and workflow-control SHAs; positive integer minimum coverage (`PhysicalCampaignError`); the supported rows of one radio unit, or one row in debug mode | No; both validate the SHAs with `validate_target_sha` |
| 2 | Workspace separation | The live root and the source checkout must not contain each other | Same, with the physical message | Yes |
| 3 | Exact source | `HEAD` is the target SHA and the checkout is clean | Same | Yes |
| 4 | Workspace lock and idle check | `campaign.lock`, shared with the software baseline; refuses `active.json`, unknown entries and any retained campaign that is not completed and torn down; errors are `ValueError` | `physical.lock`; the same checks for physical campaigns; errors are `PhysicalCampaignError` | Same mechanism in `policy.common`, configured by each campaign's `WorkspacePolicy` (lock file, schema, error type, messages) |
| 5 | Pre-mutation rejections | None | The three UERANSIM cells of the radio are rejected locally by `load_scenario` and recorded under `rejections/` | Physical only |
| 6 | Scarce-resource authority (read-only) | POS calendar coverage of the first row, checked before the campaign journal exists | After the journal exists: POS resource discovery, then the POS and R2Lab authority snapshot under `preflight/start` | No |
| 7 | Campaign journal | `campaigns/<id>/campaign.json` and `active.json` with status `running` | Same, with `radio_unit` | Yes |
| 8 | Source clone | Detached clone of the target without remote, then the exact-source check | Same | Yes |
| 9 | Row preflight | After the first row: previous deployment `torn-down` and no reader-service claim; exact source; POS coverage rechecked with unchanged reservation identity | After the first row: same two checks; exact source; resource discovery unchanged; authority snapshot rechecked with unchanged POS and R2Lab identity | Previous-row and source checks |
| 10 | Scenario | `live_scenario` written to `.synthran/qualification/scenarios/<row>.yml` | `physical_scenario` written to `.synthran/qualification/physical-scenarios/<row>.yml` | No |
| 11 | Deploy | `bash deploy.sh --config <scenario> --no-input` in the clone; exactly one new result directory; `current_run_id` journaled; `qualification-row.json` status `accepted-testbed` or `deployment-failed` | Same, with the physical row record | Yes |
| 12 | Accepted evidence | Row validation without teardown; an error is held until teardown has run | Same, with the physical validator | Yes |
| 13 | Teardown | `bash teardown.sh --delete-namespace --keep-reservations`; row status `torn-down` or `cleanup-failed` with `teardown_completed_at` | Same | Yes |
| 14 | Torn-down evidence | Validate the run, copy it to `rows/<run>`, validate the copy | Same | Yes |
| 15 | Row completion | Append the row, drop `current_run_id`, update both journals, export | Same | Yes |
| 16 | Campaign validation | Qualification: campaign validation into `software-validation.json`; debug: the one row into `software-validation.json` with the debug schema | Qualification: radio validation into `radio-validation.json`; debug: the one row into `debug-validation.json` with `radio_unit` | No |
| 17 | Promotion | Final export, `active.json` removed, validation printed | Same | Yes |

## Failure outcomes

The two campaigns handle a failed row differently. The physical campaign stops
at its first failure. The software campaign records a failed row and goes on
when the failure left a clean testbed, so one run reports every RFSIM row; it
stops only when the testbed cannot be trusted.

A stop records `failure` with the phase, the reason and the current row, sets
the campaign `failed` with `failed_at`, rewrites `active.json` as `failed` with
the same failure, exports the campaign (including `failure-row/<run>` when a
deployment had started) and exits with status 1. Other exceptions are
re-raised as the campaign error.

The software campaign runs as `--stage start`, one `--stage row --row-id <row>`
per planned row in matrix order, and `--stage finish`; `--stage all` (the
default) does the same in one process. A software row failure appends a
`row_results` entry with `status: failed`, the phase, the reason, its failure
detail, the run identity and the cleanup used, retains the run under
`failed-rows/<run>`, and lets the next row run:

| Software row failure | Cleanup | Outcome |
|---|---|---|
| `deployment` with no accepted endpoint (non-zero status or no single result directory) | Re-image `sopnode-f2` and `sopnode-f3` with the baseline's fresh preparation; failure there stops the campaign in phase `recovery` | Recorded, `recovery: fresh-reimage` |
| Accepted evidence invalid (raised after teardown succeeded, phase `teardown`) | None | Recorded, `recovery: torn-down` |
| `torn-down-evidence` | None | Recorded, `recovery: torn-down` |
| Teardown failed, row `cleanup-failed`, or an endpoint still owned | None possible | Stop |
| `row-preflight` (previous row not clean, source drift, coverage, reservation identity) | None | Stop |

A row step that ends without recording its result (a killed process) leaves
its row current in `active.json`; the next row step then stops the campaign in
phase `interrupted` before anything deploys. After a stop, each remaining row
step reports that it was not run and why.
`--stage finish` stops the campaign in `campaign-validation` when a planned
row never ran. When every row ran and one or more failed, the campaign ends
`rows-failed` with `completed_at`, removes `active.json` and exits with status
1, naming each failed row with its phase and reason; the workspace is idle
again. Only a campaign whose rows all passed reaches validation.

| Phase | Software | Physical | Teardown runs |
|---|---|---|---|
| Lock or idle check | No journal is written; the error is reported | Same | No |
| Authority before the journal | No journal is written; the error is reported | Not applicable | No |
| `unsupported-rejections` | Not applicable | Recorded | No |
| `resource-discovery`, `dual-authority` | Not applicable | Recorded | No |
| `source-clone` | Recorded | Recorded | No |
| `row-preflight` | Recorded | Recorded | No |
| `deployment` (non-zero status or no single result directory) | Row recorded; nodes re-imaged; next row runs | Recorded; `active.json` stays `failed` | No |
| Accepted evidence invalid | Row recorded with phase `teardown` and reason `accepted-testbed ... evidence validation failed: ...`; next row runs | Recorded with the same phase and reason, because it is raised only after teardown succeeded | Yes, before the failure is raised |
| `teardown` | Recorded; row `cleanup-failed`. When the accepted evidence was also invalid, the teardown failure is the one reported | Same | Ran and failed |
| `torn-down-evidence` | Row recorded; next row runs | Recorded | Already done |
| `campaign-validation` | Recorded without a row | Recorded with the last row | Already done |

## Recovery

A stopped campaign leaves `active.json`, so the idle check refuses the next
campaign on that workspace. A `rows-failed` software campaign is terminal and
clean: the idle check accepts it like a completed one, including when its last
row was re-imaged and so left no endpoint. The software baseline
(`synthran.qualification.baseline`) holds `campaign.lock` and reconciles a
software campaign that stopped in `deployment`, `recovery`, `row-preflight` or
`interrupted` with no accepted endpoint left (absent or `torn-down`), whatever rows it
completed: it re-images the reserved SOP nodes, archives the failed workspace
and records the completed row count. A stop after a failed teardown, and every
physical failure, needs explicit operator recovery.
