# Issue #122 retirement evidence

This document records the replacement architecture and the closure boundary.
The implementation is reviewed in draft PR #152; this file does not claim that
unmerged work is already the integration baseline.

## History

The final pre-retirement snapshot is preserved at
`archive/pre-experiment-retirement-2026-09-29`, commit
`050382cb0ed9f69a97b284d01ea7777c9d8c3594`. The frozen Gate-0 inventory remains in
[the ownership table](experiment-retirement-gate0-inventory.yml). Earlier roadmap
refs and source SHAs remain documented in issue #122.

The active campaign product surface is removed: `Experiments/`, `experiment.sh`,
`synthran/experiments.py`, `synthran/experiment_runtime/`, campaign environment
inspection, campaign docs/template, timing-treatment transforms and campaign CI.
No campaign controller is carried forward under a new name.

## Gate mapping

| Gate | Replacement/evidence |
|---|---|
| 0–1 | Frozen archive/inventory and platform-owned scenario loader, already integrated |
| 2 | Transport-neutral decoded observations and explicit earliest-decode ownership |
| 3 | Reader → selected accepted UE/session composition, already integrated |
| 4 | `execution` owns resolved placement, narrow routing journals, publisher execution and receipt attestation; `services` owns isolated MQTT endpoints |
| 5 | Native unittest modules cover energy/capacitor/controller/receiver, deterministic event lineage, bundle integrity, identity mapping, negative delivery proof and cleanup ownership; existing semantic contracts remain |
| 6 | Campaign tree, runtime, launcher, configuration wrapper, package extra/data and campaign CI removed |
| 7 | `tools/check_retirement.py` rejects retired paths/imports in active source, CLI, docs, CI and package metadata |

See the [function-by-function decisions](experiment-retirement-function-audit.md).
Generic immutable archival remains under `synthran.archive`, with collection
identity instead of campaign semantics. Generic offline measurement helpers remain
separate from path authorization. Study-specific background load, calibration,
cohort selection, timing permutations, confirmation and statistical study analysis
remain available only in history.

## Limits before closure

Issue #122 should not be closed merely because source reachability is zero.
The PR needs completed CI and live qualification of the selected physical and
software UE service paths, including route failure and recovery. OAI/Open5GS/free5GC translated N6 paths are covered by an exact selected-UPF conntrack translation contract;
missing or ambiguous translation evidence fails closed.

The OAI/OAI/RFSIM software UE path is live-qualified on 2026-09-30. Explicit
wrong-route rejection and interrupted cleanup/recovery are also accepted from
retained live evidence. The selected physical modem/reader path is the remaining
Gate-4 live qualification item. Source-side retirement Gates 5 and 6 are complete;
Gate 7 remains the final zero-reachability audit before #122 can close.

## Live software-path qualification finding — 2026-09-30

The first OAI core + OAI RAN + RFSIM qualification attempt on a split
`sopnode-f2` control-plane/core host and `sopnode-f3` RAN worker reached the
permanent reader service and exposed two migration-contract details.

First, composed MQTT service configuration must name a concrete local endpoint.
The node hostname resolved to loopback on the broker host, so the service correctly
failed closed until the explicit local endpoint `172.28.2.77` was supplied. With
that address the operation-owned Mosquitto broker and receipt collector started,
bound successfully and reached subscription readiness.

Second, software-reader preparation then failed before creating its owned ephemeral
publisher because the reader playbooks forced
`KUBECONFIG=/etc/kubernetes/admin.conf` on the split RAN worker. Deployment does
not make that control-plane path authoritative on workers; the Kubernetes join
contract installs the fetched administrator client configuration at
`/root/.kube/config`. The live software-UE acceptance probe had already succeeded
on the same worker using the deployment-provided root context. Recovery hit the
same bad override and therefore retained the reader-service claim, while MQTT
cleanup successfully removed only the operation-owned service resources. Retaining
the claim was the intended fail-closed behavior because exact reader-runtime state
could not yet be proved.

PR #152 fixes this Gate-4 migration defect by removing the reader-level kubeconfig
override from prepare, publish and recovery. Those privileged plays now reuse the
same deployment-provided root Kubernetes context as the successful software-UE
probe. A regression test binds this assumption to the worker bootstrap contract.

This finding is **not** a successful software-path qualification. After the fix,
the retained failed operation must first be recovered through the normal
`synthran reader cleanup` path, then a new reader operation must complete route,
socket, remote receipt and delivery attestation before the software qualification
item can be marked complete.

### OAI N6 translation finding

After the split-worker Kubernetes-context fix, the next live OAI/OAI/RFSIM reader
operation completed the publisher runtime, route verification, MQTT replay, remote
receipt collection and owned cleanup. The selected path was
`uesim01` / `12.1.1.11` / `oaitun_ue1` to broker `172.28.2.77:1883`.
All 28 publisher attempts were accepted and the broker collector retained 28
non-retained receipts with 28 unique event IDs. The route lookup before and after
publication remained on `oaitun_ue1`.

Final delivery attestation correctly failed closed because the broker observed the
publisher as `10.244.0.11:<source-port>` rather than
`12.1.1.11:<source-port>`, while PR #152 only captured active-socket UPF
translation evidence for Open5GS/free5GC. Read-only inspection then proved that
`10.244.0.11` is the live OAI UPF `eth0` address and that the UPF owns explicit
SNAT rules from `12.1.1.0/24`, `14.1.1.0/24` and `16.1.1.0/24` to
`10.244.0.11`; its `tun0` address is `12.1.1.1/24`. This makes the observed
source translation an OAI UPF behavior, not a management/CNI bypass.

PR #152 therefore extends the existing independently pinned conntrack translation
authority to OAI. OAI UPF selection is exact
(`app.kubernetes.io/name=oai-upf`), the authority is pinned before publication,
and the conntrack row is captured while the exact publisher socket is active.
The verifier still requires the original tuple to equal the publisher socket and
the translated reply destination to equal the broker-observed client tuple.
Post-run conntrack inspection is not accepted because the flow may already have
expired.

This still is not a final software qualification pass until a new exact-head live
run retains and validates the OAI translation artifacts and produces
`delivery-evidence.json`.

The next live run successfully pinned the exact OAI UPF authority, activated the
selected UE route, started the MQTT publisher, and recorded the active socket.
Capture then failed because the OAI UPF image did not expose either conntrack
procfs file through `kubectl exec`. The deployment runtime is containerd and the
authority already pins the exact `containerd://...` ID. The capture helper now
falls back only for that pinned container to its unique live containerd task PID
and reads `/proc/<pid>/net/*conntrack` from the core node. That proc path belongs
to the process network namespace, preserving UPF-scoped evidence rather than
substituting the node's generic conntrack table. Missing/ambiguous task identity or
an unreadable namespace still fails closed.

A read-only live capability probe then confirmed the exact pinned OAI UPF runtime
resolves deterministically to containerd task PID 24523, and entering that PID's
network namespace exposes the expected OAI interfaces and routes. The kernel does
not expose either conntrack procfs file in that namespace, while `nsenter` is
available and the `conntrack` userspace tool was not installed. The capture
helper therefore adds a final netlink path:
`nsenter -t <pinned-task-pid> -n conntrack -L -p tcp -o extended`.
Host bootstrap now declares the Ubuntu `conntrack` package so this evidence
interface is reproducible. This preserves the existing exact tuple parser and
does not replace conntrack evidence with packet-correlation heuristics.

A subsequent live run reached the OAI UPF authority check with a complete
identity-bound context, but the translation helper compared only a literal
`configuration_hash` field in the live ConfigMap manifest. The established cluster
snapshot verifier already treats `deployment_hash` as the configuration identity
fallback for accepted manifests that predate the explicit field. Because the live
cluster had just passed that canonical verifier, the translation helper's stricter
duplicate rule was inconsistent. PR #152 now uses the same
`configuration_hash`-or-`deployment_hash` rule and retains mismatch rejection.

A first run of the OAI-enabled translation path then exposed a context-wiring
defect before publication: the translation helper requires the selected Kubernetes
namespace, but the reader runner attempted to obtain it from the intentionally
reduced attachment deployment view, which omits `topology`. The sealed accepted
deployment identity already owns `deployment.topology.namespace` and is the
authority used by cluster verification. The reader translation context now reads
and validates that namespace from the attached identity file and cross-checks the
selected core against the same identity rather than accepting a duplicated
service variable.

### Successful OAI software-path qualification

A fresh exact-head reader operation on 2026-09-30,
`results/gate4-live-oai-uesim01-20260930T141552Z`, completed with `RC=0`
after the current host was brought to the declared `conntrack` dependency
contract. The operation:

- re-proved the accepted `uesim01` software UE and selected OAI cluster before
  service startup, after service startup, after publisher preparation and after
  publication;
- prepared the operation-owned publisher in the selected software UE runtime;
- pinned and retained the exact OAI UPF pod/container authority before
  publication;
- activated and retained the selected UE route;
- started replay and recorded the actual publisher socket;
- successfully attested the active OAI UPF translation and retained
  `translation-*.json`;
- waited for replay completion and rechecked the selected route afterwards;
- stopped the collector and retained broker receipts/connections;
- completed reader runtime, routing and MQTT service cleanup.

The runner returns success only after `attest_delivery()` has correlated every
decoded event with its selected reader/UE path, publisher session, before/after
route evidence, direct or independently attested translated N6 source and matching
remote MQTT receipt. The report returned by that verifier has
`status: verified-delivery`; therefore this `RC=0` operation constitutes the
live OAI software-path qualification required by Gate 4.

This software run does not qualify a physical modem backend. Explicit wrong-route
rejection was separately live-qualified later on 2026-09-30, and interrupted
cleanup/recovery was accepted from retained live failure/recovery evidence.

The forward architectural authorities remain #111, #112, #113 and #123. The current
composition schema is deliberately narrow and does not freeze the full #113 schema.


## Gate 6 retirement closure

Gate 6 was completed on 2026-10-01 after Gate 5 moved retained semantics into
permanent platform tests.

The active campaign product surface is absent:

- `experiment.sh`;
- `Experiments/`;
- `synthran/experiments.py`;
- `synthran/experiment_runtime/`;
- `synthran/experiment_environment.py`;
- experiment-specific package extras/data;
- experiment-specific CI execution;
- README/CONTRIBUTING product claims for a built-in campaign subsystem.

Remaining active templates were rewritten so they no longer present an
"Experiment layer" or campaign runner as a SynthRAN product. Ordinary scientific
language such as "prior experiments" in the research-roadmap template is retained
because Gate 6 retires a software subsystem, not the scientific concept of an
experiment.

The accepted-deployment handoff now uses service-readiness terminology end to end:
`readiness_evidence_file`, `readiness_cluster_snapshot_file`, and
`readiness_observed_at`. Result reconciliation likewise reports
`readiness_status` and `readiness_observed_at`; the active platform no longer
emits experiment-eligibility field names.

Function-by-function retained helpers were classified as follows:

- `synthran/archive.py` / `archive_cli.py`: keep — generic immutable platform
  evidence archival;
- `synthran/results/metrics.py`: keep — generic offline measurement helpers;
- `synthran/results/reconcile.py`: keep — generic workload/publisher/receipt and
  accepted-deployment reconciliation;
- `synthran/testbed_attachment.py`: keep — accepted-deployment attachment and
  fresh service-readiness proof.

R2Lab/POS provider commands and fields such as `slices experiment show`,
`slices experiment create`, and provider reservation `experiment` identifiers
are intentionally retained. "experiment" is vocabulary of the external provider
API in those locations; it is not reachability to SynthRAN's retired campaign
framework.

The four `docs/roadmap/experiment-retirement*` records are also intentionally
retained as migration/history evidence. They are excluded from active-product
reachability by `tools/check_retirement.py`.


## Gate 7 zero-reachability closure

Gate 7 source-side retirement was completed on 2026-10-01. The zero-reachability
proof is intentionally broader than a filename grep.

`tools/check_retirement.py` now proves all of the following on the active tree:

- retired launcher/runtime/environment paths do not exist;
- Python ASTs contain no import of `synthran.experiments`,
  `synthran.experiment_runtime`, `synthran.experiment_environment`, or
  `Experiments`;
- the supported CLI exposes permanent `reader`, `model`, `workload`, and
  `results` areas and no campaign/calibration/fixed-Ex command surface;
- `pyproject.toml` contains no campaign entrypoint, optional dependency, or
  package-data path;
- GitHub workflows contain no retired campaign dependency;
- active README/CONTRIBUTING/docs do not expose fixed Ex1–Ex7 campaigns as a
  product interface;
- reader composition requires explicit reader→UE authority and rejects
  sensor-gateway authority in composition mode;
- permanent execution code does not derive cellular state from a sensor
  `gateway`;
- the Ambient-IoT bridge keeps a selected cellular UE explicitly as
  `ue_device` / `cellular.ue`, rather than aliasing it as `gateway`;
- README forward-architecture authority is exactly #111, #112, #113 and #123.

Positive replacement tests prove reachability through the permanent architecture,
not merely absence of old imports:

- `synthran model run` produces an immutable schema-v2 workload with
  reader-attributed decoded observations/events and explicit `cellular.ue`
  authority, with no gateway field in composed events;
- a reader whose identifier happens to equal a UE device name still resolves only
  through its explicit reader→UE binding;
- permanent composition tests resolve both physical `qhat01/primary` +
  `wwan0` and software `uesim01/primary` + `oaitun_ue1` contracts without
  campaign code.

The final reader→UE/session→N6 requirement reuses the already accepted live
OAI/OAI/RFSIM Gate-4 evidence rather than manufacturing an offline substitute:
`results/gate4-live-oai-uesim01-20260930T141552Z` correlated
`reader-0` → `uesim01/primary` → `12.1.1.11/oaitun_ue1` → the independently
pinned OAI UPF translation → the declared MQTT endpoint and matching remote
receipts, yielding `delivery-evidence.json` with `status: verified-delivery`.

Gate 7 does not replace the remaining physical Gate-4 acceptance item. The source
migration/retirement baseline is complete, while #122 must remain open until one
selected physical modem/reader path is live-qualified.

Intentional occurrences of `experiment` remain only where they are not retired
product reachability: historical retirement records, ordinary scientific prose,
and R2Lab/POS provider API vocabulary.
