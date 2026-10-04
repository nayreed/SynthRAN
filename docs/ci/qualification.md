# Deployment qualification policy

[`synthran/configs/deployment-matrix.yml`](../../synthran/configs/deployment-matrix.yml)
is the versioned candidate and qualification authority. Its bundled JSON Schema
and `synthran.qualification` validate shape, unique IDs, complete coordinates,
backend semantics, hardware distinction and evidence-reference requirements.

Use `synthran qualify matrix` to inspect it, or add `--github-matrix` to
obtain GitHub's `include` structure; the qualification workflow runs the same
command as `python -m synthran.qualification`. Workflow YAML must consume this output
rather than declaring another support cross-product.

The matrix records 27 coordinates: nine software-radio candidates, twelve
physical-capable candidates split across N300/N320, and six explicitly
unsupported UERANSIM/physical-radio coordinates. Controller qualification
qualified all 21 valid coordinates against exact source SHA `708b6a5c24ea40d5106ae1564910b4f66bbaa5f3`: hosted source
qualification passed in https://github.com/nayreed/SynthRAN/actions/runs/37002628867, and the real Duckburg controller run
https://github.com/nayreed/SynthRAN/actions/runs/37003093094 reproduced source qualification, passed pinned external-source
contracts, and accounted for the canonical matrix as 21 controller-qualified +
6 expected rejects with `remote_mutation_performed: false`. The six
UERANSIM/physical-radio coordinates remain unsupported and are exercised as
expected pre-mutation rejection cells.

`ue_contracts` names OAI NR UE, srsUE, UERANSIM UE and physical-modem backends.
Profiles reference the existing UE catalog; tests compare transport/interface
semantics against the production resolver. Listing a catalog profile means it
is eligible for selection, not that every modem has been physically qualified.
Physical evidence must identify the actual selected device, transport, radio,
source revision and cleanup result; evidence for N320 never qualifies N300.

| State | Meaning |
| --- | --- |
| declared | Candidate exists; complete per-row source proof is pending |
| source-qualified | Required source/render suites passed for the recorded source |
| controller-qualified | Real Duckburg controller passed non-mutating source, external-contract, and matrix qualification |
| software-qualified | Protected SOP software-radio deployment and cleanup passed |
| physical-qualified | Protected selected physical-radio/UE path and cleanup passed |
| unsupported | Rejected before mutation, with a reason |
| deferred | Deliberately unavailable pending a documented prerequisite |

The intended qualification is a target, not the current state. Evidence references
must name exact source SHAs and run URLs; schema validation alone does not verify
those run artifacts. Release/live validators must verify provenance, matrix
identity and required claims before accepting evidence. Controller
qualification therefore makes no live-deployment claim: SOP software-radio and
R2Lab physical qualification are separate protected layers.

Scenario validation consults the matrix before reservation-policy resolution,
profile loading or inventory generation. Unsupported and deferred rows fail
closed. In particular, UERANSIM cannot operate an N300/N320 radio. A
`controller-qualified` row has passed same-SHA hosted source qualification and
the non-mutating Duckburg controller boundary. It must not be presented as
software-qualified, physically qualified, or live-supported until the
corresponding protected live evidence is recorded.


## Controller qualification

Controller qualification is a separate, manual trust boundary between hosted
source qualification and live SOP/R2Lab qualification. It proves that the
canonical deployment contracts can be resolved on the real Duckburg controller
without acquiring, imaging, powering, deploying, attaching, tearing down, or
otherwise mutating remote testbed resources.

The durable implementation is split by ownership:

- `synthran/configs/controller-qualification.yml` owns only deterministic
  non-matrix fixture policy, native-controller capability requirements, and
  read-only observations. It does not duplicate the deployment support matrix.
- `synthran.qualification.controller` reuses the production
  `deployment-matrix.yml -> scenario -> deployment_state -> inventory` path,
  emits redacted evidence, and owns the exact read-only command allowlist.
- `.github/workflows/controller-qualification.yml` owns orchestration only. It
  has `workflow_dispatch` as its sole trigger and is intended to be reviewed on
  `main` before any self-hosted run.

### One protected qualification pipeline

Controller, SOP/RFSIM and R2Lab qualification share one reusable pipeline,
`.github/workflows/_qualification.yml` (`workflow_call` only). The three
launchers are thin `workflow_dispatch` callers that differ only in their
dispatch inputs, their concurrency group and the literal `layer` they pass:

| Launcher | `layer` | Layer-specific steps |
| --- | --- | --- |
| `controller-qualification.yml` | `controller` | native preflight, Duckburg source CI, pinned external sources, `synthran.qualification.controller qualify` |
| `integration-rfsim.yml` | `software` | `synthran.qualification.baseline`, then `synthran.qualification.campaign.software` |
| `hil-r2lab.yml` | `physical` | `synthran.qualification.baseline --layer physical`, then `synthran.qualification.campaign.physical` |

The pipeline installs the target checkout and runs these modules from it with
`python -m`; the authorized target must therefore be a revision that has them.

Every layer runs the same sequence: hosted `Authorize exact source`, exact
clean target checkout on Duckburg, native Python 3.11 bootstrap, the
layer-specific steps, evidence retention under the existing artifact names,
and removal of the disposable bootstrap. Authorization also validates the
layer's inputs before Duckburg is scheduled: the controller layer accepts no
live campaign inputs, live layers require a positive
`minimum_remaining_minutes`, debug mode requires one row, and the physical
layer requires `radio_unit=n300|n320` with a same-radio debug row.

Every layer-specific step carries an exact `inputs.layer == '<layer>'` guard.
Permanent tests require those guards, forbid a controller step from invoking a
live campaign entrypoint, and allow only the three reviewed launchers to call
the pipeline. Because the launchers call the pipeline by local path, the
pipeline is resolved from the same reviewed `main` commit as the launcher.

### Trusted launch boundary

The `Authorize exact source` job runs before a Duckburg job can be
scheduled. It runs on a GitHub-hosted runner, or on Duckburg itself while the
`SYNTHRAN_CI_RUNNER` fallback described in [local-ci.md](local-ci.md) is on;
it checks out no source in either case. It requires all of the following:

1. the dispatch is from `main`;
2. the repository reports itself as private;
3. `target_sha` is an exact lowercase 40-character commit SHA that resolves in
   this repository;
4. the normal `CI` workflow has a successful run whose `head_sha` equals that
   exact target SHA.

The authorization job records the reviewed workflow-control SHA separately from
the target-source SHA. The Duckburg job checks out only the target SHA with Git
credentials disabled after checkout and verifies `git rev-parse HEAD` before
executing source qualification.

Only the shared pipeline's `qualify` job names
`[self-hosted, linux, x64, duckburg-controller]` directly, and only the three
reviewed `workflow_dispatch` launchers may call that pipeline. Source CI and the
authorize job reach that runner only through the `SYNTHRAN_CI_RUNNER` fallback,
which never applies to a pull request from a fork. No schedule or workflow-run
trigger selects it.

### Native controller evidence

The Duckburg job deliberately does not use `actions/setup-python`. A disposable
virtual environment bootstrapped from the controller's native Python 3.11 is
used only to run the versioned qualification tooling. The preflight records,
without secret values:

- controller hostname, OS/release, kernel and architecture;
- native Python, Git, SSH, Ansible, ansible-playbook, Helm, kubectl and POS
  availability;
- required repository-local controller inputs;
- DNS observations for the canonical controller endpoints;
- TCP observations for SOP nodes and Faraday;
- configured R2Lab username/identity-file presence and identity-file readability.

SOP-node TCP availability is observational rather than a qualification failure:
an inactive or unavailable allocation must not be confused with controller
capability. Faraday reachability and configured R2Lab controller credentials are
part of the controller-capability preflight.

The external-command boundary is an exact allowlist of local/version/client-only
commands. Resource acquisition, `deploy.sh`, deployment/site playbooks,
testbed teardown, mutating POS/R2Lab operations, mutating Helm operations, and
mutating kubectl operations are not allowlisted.

### Canonical 27-row result

The controller fixture policy uses canonical split placement
`sopnode-f2 -> core`, `sopnode-f3 -> RAN`, the default network profile, and
UEs selected from the existing UE catalog. Reservation fields are represented as
`require-existing` intent so the resolved deployment describes the future live
authority, but controller qualification never invokes the acquisition
implementation.

Every supported matrix row is routed through the production scenario and
inventory authorities and receives a redacted controller result. The six
UERANSIM + physical-radio rows must instead fail in the canonical scenario
authority with:

`UERANSIM cannot drive an R2Lab physical radio`

The aggregate is accepted only at exactly **21 controller-qualified + 6 expected
rejects = 27/27**, with `remote_mutation_performed: false`.

The retained artifact tree is:

```text
artifacts/controller/
├── controller-preflight.json
├── source-ci.json
├── external-source-results.xml
├── matrix-results.json
└── rows/<matrix-id>/
    ├── resolved-scenario.yml
    ├── resolved-deployment.json
    ├── inventory.yml
    ├── network-profile.yml
    ├── deployment-vars.yml
    ├── deployment-fingerprint.json
    ├── execution-manifest.json
    ├── execution-plan.json
    └── result.json | rejection.json
```

The same Duckburg run also reproduces
`python -m nox -s quality tests contracts deployment package` and the pinned
external-source contract session. Source/render success alone still does not
promote a row: `controller-qualified` may be recorded in the canonical matrix
only after the hosted source evidence and retained Duckburg evidence identify
the same target-source SHA.

### Operator procedure

Keep the repository-level Duckburg runner offline except for an intentional
qualification window or while the `SYNTHRAN_CI_RUNNER` fallback is on. On the runner host, provide the required native tools and
configure `R2LAB_USERNAME` plus a readable `R2LAB_IDENTITY_FILE`. Bring the
runner online, open the **Controller qualification** workflow on `main`, and
dispatch it with the exact commit SHA whose full hosted CI on `main` is
already green.

The workflow does not create a POS allocation or R2Lab lease. Existing
reservation availability may be observed, but it is not controller
qualification evidence. Live allocation, Kubernetes/5G deployment and RF/UE
mutation belong to the subsequent protected software and physical qualification
layers.


## Protected SOP/RFSIM software qualification

Software qualification is a separate protected live boundary after controller
qualification. The reviewed `.github/workflows/integration-rfsim.yml` launcher
is `workflow_dispatch` only and must live on `main` before use. It calls the
shared qualification pipeline with `layer: software`, whose hosted
authorization job requires a private repository, an exact 40-character
`target_sha` that resolves in the repository, and a successful normal hosted
CI run for that exact source SHA. Qualification mode needs the full CI that
runs on `main` (a `push` or `workflow_dispatch` run); a pull-request CI run,
which runs Python 3.11 only, authorizes debug runs. The reviewed
workflow-control SHA is retained separately from the source revision under
test.

Qualification mode has no arbitrary scenario input. It always selects the nine
canonical RFSIM rows in matrix order. Debug mode may select exactly one
canonical RFSIM row, but its result is explicitly non-promoting. Both modes use
the persistent Duckburg live workspace
`~/.synthran/live-rfsim-qualification`; running, failed, unreconciled, or
non-terminal retained state blocks a new campaign before infrastructure
mutation.

The operator owns the POS reservation. Before dispatch, acquire one existing
reservation covering exactly `sopnode-f2` and `sopnode-f3`. The campaign
forces canonical split placement (core on f2, RAN on f3), POS
`require-existing`, host preparation `bootstrap`, disabled provider
acquisition, and disabled R2Lab reservation. The production deployment command
is invoked without `--no-reservation`, so the existing-reservation authority
is checked by the normal deployment path. Teardown always uses
`--keep-reservations`; the workflow does not create, extend, or release the
operator's reservation.

The dispatch requires an explicit positive `minimum_remaining_minutes`.
Coverage is checked before the campaign and rechecked against the same
caller-owned reservation identity before every row. The identity is the
operator and the selected nodes. The operator may move or extend the POS
event while a campaign runs: each row rechecks that an owned event exactly
covering the nodes is active and covers the minimum, logs "POS reservation
moved" with the changed id, start and end, and records the event it used. An
event owned by someone else or covering other nodes stops the campaign, and
the stop message names the fields that changed. This is a
minimum-coverage policy, not a fixed two-hour requirement. The workflow timeout is only an
execution bound and does not define reservation guidance. After a real
campaign, measured phase and cleanup timings can be used to version practical
reservation guidance with a documented safety margin.

The versioned `synthran.qualification.campaign.software` controller clones one isolated
campaign source at the exact target SHA and revalidates a clean source before
every row. Each row materializes only its canonical scenario and executes the
real `deploy.sh --config ... --no-input` production controller through
`accepted-testbed`. The retained artifact validator then checks the exact
resolved configuration, selected software UE bindings, source-bound user-plane
evidence, cluster identity, provenance, prerequisite evidence, and required
phase timings.

An accepted row is not allowed to bleed into the next row. The campaign invokes
the real `teardown.sh --delete-namespace --keep-reservations`, requires the
RFSIM resource phase to be skipped, requires exact selected-namespace deletion,
requires operator reservations to remain preserved, and validates both terminal
`torn-down` state and retained namespace-absence proof before advancing.

The workflow runs the campaign as separate steps: `--stage start` opens the
journal and clones the source, one step per canonical row runs
`--stage row --row-id <row>` in matrix order, and `--stage finish` validates
the result. Each row step runs even when an earlier row failed, so one run
reports every row. A failed row is recorded in `row_results` with its phase,
reason, failure detail and retained run under `failed-rows/`, and the testbed
is returned to a clean state before the next row:

| Failed row | Cleanup before the next row |
|---|---|
| Deployment failed before acceptance (no accepted endpoint was published) | `sopnode-f2` and `sopnode-f3` are re-imaged with the same `require-existing + fresh` preparation the baseline uses; allocation ownership and Jammy SSH are rechecked |
| Accepted evidence or torn-down evidence invalid, teardown completed | None; the deployment is already torn down |
| Teardown failed, or an accepted deployment is still owned | None possible; the campaign stops |

The campaign also stops, fencing the workspace with a failed journal, when the
re-image fails, a row's preflight refuses (source drift, coverage below the
minimum, reservation identity change), or a row step ended without recording
its result (phase `interrupted`). Every later row step then reports that
it was not run and why. A campaign whose rows all ran but at least one failed
ends as `rows-failed`: the testbed is clean, the workspace is released for the
next campaign, and the run fails. The step summary lists every row with its
result, duration, phase timings and run.

Before the counted campaign, `synthran.qualification.baseline` proves that the selected
SOP nodes are actually allocated to the calendar owner and provide root SSH on
Ubuntu Jammy. A calendar reservation alone is insufficient. Healthy allocations
are reused; otherwise the existing `require-existing + fresh` preparation path
establishes the baseline outside the counted campaign, without booking or
extending a reservation. Allocation ownership and SSH are independently rechecked
after fresh preparation. Remaining coverage and unchanged calendar identity are
rechecked before a successful baseline result or recovery archive is published.

Baseline preparation holds the same workspace lock as the counted campaign
through inspection, preparation and archival. Missing `active.json` does not
bypass inspection of retained campaign journals. Automatic recovery is restricted
to matching failed active/campaign journals that stopped in deployment, in the
re-image between rows, in a row preflight or after an interrupted row, with no
accepted deployment
endpoint left (absent or `torn-down`). Rows that completed before the stop do
not block it; the archive records how many there were. A stop after a failed
teardown needs explicit operator reconciliation. Failed-campaign evidence is archived intact
under the adjacent `recovered-live-rfsim` directory; the lock file stays at its
original path so archival cannot open a competing lock on a replacement inode.

The final qualifying campaign uses `bootstrap` for every counted row and never
silently escalates to `fresh`. A re-image after a failed row happens between
rows and never changes how the next row deploys; because that campaign already
has a failed row it cannot qualify, and the final nine-row campaign starts
again on the exact source SHA using `bootstrap`. A code change after any
counted row likewise requires a new nine-row qualification campaign. Previously
retained hosted/controller evidence for an older SHA cannot qualify the new one.

Only the artifact-only campaign validator may emit `software-qualified`, and
only when all nine canonical rows are retained in order on one exact target
source SHA, each row reached `accepted-testbed`, each row passed its evidence
checks, every row was terminally torn down before the next began, and one
unchanged operator reservation identity covered the campaign. Source tests,
debug runs, or a partial live campaign are not promotion evidence.


## Protected R2Lab N300/N320 physical qualification

Physical qualification is a separate HIL boundary. The reviewed
`.github/workflows/hil-r2lab.yml` launcher is `workflow_dispatch` only and
lives on `main`; it never runs from push, pull-request, schedule, or
workflow-run events. It calls the shared qualification pipeline with
`layer: physical`, whose hosted authorization job requires a private repository,
dispatch from `main`, an exact lowercase 40-character `target_sha`, and a
successful normal hosted `CI` run for that exact source revision before the
Duckburg live job can become eligible. As for the software layer, qualification
mode needs the full `main` CI run, and a pull-request CI run authorizes debug
mode only.

The physical support cross-product is not duplicated in the workflow.
`synthran.qualification.policy.physical` derives the six supported rows and three
UERANSIM rejection cells for each selected radio directly from
`deployment-matrix.yml`. Qualification mode accepts only
`radio_unit=n300|n320` and runs all six same-radio supported rows in canonical
order. Debug mode accepts exactly one canonical supported row for the selected
radio and can emit only `debug-validated`, never `physical-qualified`.

### Current placement and two-authority preflight

The versioned physical policy currently selects split SOP placement
`sopnode-f2 -> core/broker` and `sopnode-f3 -> RAN`. This is a versioned
claim, not an assumption about permanent SLICES naming. Before any physical
campaign mutation, the controller executes only the read-only
`pos nodes list` discovery command and refuses the campaign if the configured
resources are not present. A placement change therefore requires a reviewed
source change and a new target SHA; live qualification must not silently
substitute nodes.

The operator owns both scarce-resource authorities before dispatch:

1. one POS calendar event covering exactly the versioned selected SOP resource
   set;
2. one R2Lab lease owned by the configured slice and covering the requested live
   window.

The qualification policy forces provider acquisition disabled, POS
`require-existing` with `bootstrap` host preparation, and R2Lab
`require-existing`. The preflight reuses the production R2Lab reservation
helper explicitly in `require-existing` mode, verifies Faraday authentication,
requires exactly one owned covering lease, and records the immutable POS and
R2Lab identities. Before every row the campaign rechecks the same two
authorities and their remaining overlap. Any identity drift, ambiguity, expiry,
missing placement, or insufficient overlap stops before deployment.

Production `deploy.sh` performs the same policy again. Its R2Lab helper reads
the run's resolved `reservation-authority.json`, so a Gate-14 scenario remains
`require-existing`; the campaign cannot fall through to the helper's separate
booking/extension policy. Selected teardown uses `--keep-reservations`, so the
qualification workflow neither creates, extends, deletes, nor releases the
operator-owned POS event or R2Lab lease.

### Sequential physical execution

The persistent live workspace is
`~/.synthran/live-r2lab-qualification`. Before the campaign,
`synthran.qualification.baseline --layer physical` runs the same SOP baseline
as the software layer against that workspace and its `physical.lock`: a prior
physical campaign that failed before acceptance is re-imaged and archived under
`~/.synthran/recovered-live-r2lab`, and `sopnode-f2` and `sopnode-f3` are
re-imaged fresh whenever they are not caller-owned, SSH-ready Ubuntu Jammy
hosts. The counted campaign then prepares them with `bootstrap`. Any other
active, unfinished or non-terminal prior physical campaign still blocks a new
one and requires explicit recovery. Rows execute serially under a host lock.

For every supported row the controller:

1. proves the three same-radio UERANSIM cells reject locally with
   `UERANSIM cannot drive an R2Lab physical radio` before resource discovery
   or mutation;
2. revalidates the exact clean source SHA, current placement, unchanged POS
   event, unchanged R2Lab lease, and remaining authority overlap;
3. materializes the canonical production scenario using catalog-backed physical
   UE selections;
4. invokes the real `deploy.sh --config ... --no-input` path, never
   `--no-reservation`;
5. validates retained `accepted-testbed` evidence before cleanup;
6. invokes the real
   `teardown.sh --delete-namespace --keep-reservations`;
7. requires selected UE stop evidence, selected N300/N320 power-off evidence,
   exact namespace absence, preserved POS/R2Lab authorities, and terminal
   `torn-down` before another row can start.

A pre-acceptance deployment failure stops immediately and leaves durable recovery
state. If deployment reached accepted-testbed but artifact validation fails, the
controller still attempts the bounded selected-resource teardown before
surfacing the failure. The physical campaign itself fails closed and keeps its
recovery state; the next run's baseline reconciles it only when the failure
stopped before or between deployments with no accepted endpoint left owned.

### Physical evidence contract

`synthran.qualification.evidence.physical` is artifact-only: it does not contact POS, SOP,
Faraday, R2Lab, Kubernetes, or the radio. The operator-facing
`tools/validate_physical_qualification.py` validates either one completed
radio campaign or the final pair.

Each accepted row must bind the canonical matrix identity and clean target SHA
to current placement discovery, exact POS/R2Lab authority identities, bootstrap
and timing evidence, accepted cluster/runtime identity, physical UE binding and
source-bound user plane, radio-specific health evidence, selected-resource
teardown, namespace absence, and terminal teardown.

Physical UE acceptance inherits the production binding contract:
`modem_verified=true`, exact device/IMSI/slice/DNN/interface/transport/session
identity, and ICMP evidence sourced from `wwan0` to the sealed user-plane
target. MBIM qualification retains session 0 and the selected DNN/slice
contract. QMI attachment verifies that an existing or newly started
`quectel-CM` belongs to the selected DNN; a stale manager for another DNN is
not accepted.

OAI N300/N320 rows retain machine-readable N3xx RF-ready evidence. OAI N320 adds
the stronger dual-SFP readiness and runtime/source attestation. Physical srsRAN
rows require the retained stable-pod/image identity, NG Setup, live N2 SCTP
before and after the RF observation window, and absence of persistent RF/PHY
failure families.

### Final physical promotion

A non-promoting debug HIL is recommended first to discover current
infrastructure drift and measure timing. Final Gate-14 evidence is stricter:

- one completed six-row N300 qualification campaign;
- one completed six-row N320 qualification campaign;
- both campaigns on the same exact target source SHA;
- all six UERANSIM/physical coordinates retained as same-SHA pre-mutation
  rejections;
- all twelve supported rows accepted, artifact-validated, and torn down;
- no row/run/configuration/evidence identity reused across cells;
- at least one real accepted MBIM witness and one real accepted QMI witness.

Validate the two retained campaign bundles together with:

```bash
python tools/validate_physical_qualification.py \
  /path/to/n300-campaign \
  /path/to/n320-campaign
```

Only that aggregate validator may emit `physical-qualified`. Hosted tests,
source/render success, the existence of the manual workflow, debug HIL, or one
radio campaign alone are not physical qualification evidence.

The dispatch input `minimum_remaining_minutes` is an explicit minimum overlap,
not a fixed campaign-duration estimate. The controller checks it before the
campaign and before every row. Practical operator reservation guidance must be
derived from retained real HIL `phase-timings.json` plus selected-resource
teardown measurements and a documented safety margin; until those measurements
exist, the repository intentionally does not encode a universal “two hours per
row” rule.
