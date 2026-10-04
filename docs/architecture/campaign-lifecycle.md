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

Every failure after the campaign journal exists records `failure` with the
phase, the reason and the current row, sets the campaign `failed` with
`failed_at`, rewrites `active.json` as `failed` with the same failure, exports
the campaign (including `failure-row/<run>` when a deployment had started) and
exits with status 1. Other exceptions are re-raised as the campaign error.

| Phase | Software | Physical | Teardown runs |
|---|---|---|---|
| Lock or idle check | No journal is written; the error is reported | Same | No |
| Authority before the journal | No journal is written; the error is reported | Not applicable | No |
| `unsupported-rejections` | Not applicable | Recorded | No |
| `resource-discovery`, `dual-authority` | Not applicable | Recorded | No |
| `source-clone` | Recorded | Recorded | No |
| `row-preflight` | Recorded | Recorded | No |
| `deployment` (non-zero status or no single result directory) | Recorded; `active.json` stays `failed` | Same | No |
| Accepted evidence invalid | Recorded with phase `teardown` and reason `accepted-testbed ... evidence validation failed: ...`, because it is raised only after teardown succeeded | Same | Yes, before the failure is raised |
| `teardown` | Recorded; row `cleanup-failed`. When the accepted evidence was also invalid, the teardown failure is the one reported | Same | Ran and failed |
| `torn-down-evidence` | Recorded | Same | Already done |
| `campaign-validation` | Recorded | Same | Already done |

## Recovery

A failed campaign leaves `active.json`, so the idle check refuses the next
campaign on that workspace. The software baseline
(`synthran.qualification.baseline`) holds `campaign.lock` and reconciles only a
software campaign that failed in `deployment` before any completed row and
without a published deployment endpoint: it re-images the reserved SOP nodes
and archives the failed workspace. Every other software failure, and every
physical failure, needs explicit operator recovery.
