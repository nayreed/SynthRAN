# Cellular Ambient-IoT Reader service execution

The supported platform entrypoint is `synthran reader run --config FILE --output NEW_DIR`
(or `python -m synthran.cli` with the same arguments). Install the `model` and
`deployment` extras first. This adapter performs a single workload replay against
an already accepted deployment. It does not manage provider reservations, repair
infrastructure, or choose a scientific design.

## Preconditions and resolution

The complete configuration contains deployment settings, the Ambient-IoT model,
devices, MQTT settings and explicit `composition.cellular_readers.bindings`. Every
modeled reader must have one explicit selected UE. Sharing a UE requires
`allow_shared_ue: true`. Sensors in composition mode must not declare `gateway`.
`mqtt.broker_address` is required and must resolve to exactly one local address on
the declared broker host. An occupied endpoint causes service startup to fail;
SynthRAN does not stop another broker to claim its port.

The accepted deployment must retain its private Ansible inventory, configuration,
subscriber/session identity and prerequisite evidence. A fresh live check is
performed after service installation, after each publisher's preparation, and
after each publication. Software UE bindings include their pod UID
as well as namespace, pod, container, interface and PDU address; replacement of a
pod under the same name is rejected. Physical bindings require verified modem and
session identity. Generic offline bundle replay remains available but does not
claim verified cellular delivery.

Software-reader orchestration reuses the Kubernetes client context provisioned by
the accepted deployment on the selected execution host. Split RAN workers receive
the administrator client configuration at `/root/.kube/config`; the privileged
reader prepare, publish and recovery plays therefore use that root context rather
than imposing the control-plane-only `/etc/kubernetes/admin.conf` path. This is
part of the deployment/reader execution contract, not a second reader-owned
Kubernetes credential.

## Execution and evidence

1. Create a new local output directory and take the deployment's reader-service
   claim. An unresolved earlier claim prevents a second service operation.
2. Generate and validate the immutable workload; persist reader composition bound
   to the accepted deployment hash.
3. Create an operation-owned MQTT broker and collector, including independent
   systemd units, credentials, listener configuration and connection/receipt logs.
4. Refresh the accepted UE/session observation and resolve exact reader placement.
5. Produce an integrity-checked path plan and stage each publisher in its selected
   physical host or an operation-owned container in the software UE pod namespace.
   Re-prove the selected binding after installation; a changed binding rejects
   publication. Paths execute sequentially, each with its own fresh observation.
6. Verify the PDU address and route. If necessary, acquire an unused policy table
   and priority, add one source+destination-specific rule and one destination route,
   then verify the resulting route lookup. Existing routes are never replaced.
7. Publish the selected readers' events with the selected PDU source, record the
   actual socket tuple and unique MQTT client ID, and recheck the route afterwards.
   For OAI/Open5GS/free5GC translated paths, retain the exact selected-UPF conntrack
   original/reply tuple while the MQTT socket is still active.
8. Correlate each event's reader, UE/session, publisher, direct or independently
   attested translated broker source, MQTT topic, payload hash and remote receipt.
9. Stop exact publishers, retain partial output, remove only acquired rules/routes,
   remove private credentials and stop only operation-owned service units.

| Artifact | Meaning |
|---|---|
| `model/ambient_iot/decoded-observations.jsonl` | Transport-neutral reader observations |
| `resolved-cellular-readers.json` | Accepted reader/UE/session identity |
| `resolved-reader-executions.json` | Fresh physical/software placement and PDU binding |
| `execution-before-*.json`, `execution-after-*.json` | Per-path live identity rechecks around publication |
| `mqtt-service.json` | Sealed declared endpoint |
| `reader-path-plan.json` | Planned routes; never a delivery assertion |
| `route-*.json`, `route-after-*.json` | Selected-interface lookup, rules, addresses and counters |
| `publisher-*.jsonl` | Actual publisher socket and per-event attempts |
| `translation-*.json` | Exact active-socket UPF conntrack original/reply tuple for translated OAI/Open5GS/free5GC paths |
| `translation-authority-*.json` | Operation/deployment authority and UPF pod/container identities pinned before publication |
| `mqtt-connections.log`, `broker.jsonl` | Endpoint-observed connections and payload receipts |
| `delivery-evidence.json` | Correlated application delivery; idle paths identified separately |
| `route-cleanup-*.json`, `operation.json` | Compensating cleanup and final operation status |
| `failure.json`, `reader-cleanup-failure.json`, `cleanup-failure.json` | Retained failure details |

Output directories are private operational evidence and can contain subscriber
identity and infrastructure details. Review/sanitize selected artifacts before
sharing or archiving them. Cleanup retains remote logs and staging for diagnosis;
Kubernetes also retains the terminated ephemeral-container specification until
that UE pod is independently recreated by its backend lifecycle.

## Failure and recovery

Reader cleanup runs even if publication fails. It uses exact output arguments and
Linux process descriptors to stop only the owned publisher. Each network mutation
is journaled before and after acquisition. Cleanup compares current rules/routes
with its acquired snapshot and deletes in reverse order. A changed rule, replaced
pod, interrupted ambiguous command, unavailable host or unproved shutdown leaves
the operation in recovery-required state.

Preparation is recoverable even if dependency installation or credential staging
is interrupted. A pending software container retains the claim until its state
can be determined; a running owned container is stopped and its termination is
checked. Route activation rejects binding evidence older than 120 seconds or a
remote clock inconsistent with its timestamp. Hosts therefore need synchronized
clocks; this freshness guard does not establish one-way-delay accuracy.

Retry exact cleanup against the same accepted deployment:

```bash
python -m synthran.cli reader cleanup --output results/reader-service-001
```

This command verifies the retained operation claim and path plan, recovers only
those publishers/routes, and cleans up the declared MQTT service. It does not
replay events or claim successful delivery. If it refuses an ambiguous ownership
journal, inspect that journal and current backend state; do not clear claims or
flush routing tables to bypass the check. Backend replacement or lost journals
require operator investigation before another service operation.

## Qualification boundary

Local contract tests and Ansible parsing are not live testbed qualification.
The OAI/OAI/RFSIM software UE path was live-qualified on 2026-09-30 using
`uesim01`: the selected UE route, publisher socket, independently pinned OAI UPF
translation, broker-observed source and remote MQTT receipts were correlated by
`attest_delivery()`, producing `delivery-evidence.json` with
`status: verified-delivery`. The successful reader operation also completed
owned route/runtime/service cleanup.

This software result does not by itself qualify a physical modem backend.
Explicit wrong-route rejection was separately live-qualified on 2026-09-30, and
the retained interrupted cleanup/recovery evidence has been accepted for that
criterion. The selected physical modem/reader path is therefore the only remaining
Gate-4 live qualification item.

Direct paths require the N6 endpoint to observe the selected PDU source address
and port. Translated OAI/Open5GS/free5GC paths require an exact selected-UPF
netfilter conntrack entry whose original tuple equals the publisher socket and
whose reply destination equals the broker-observed client tuple.
Before publication, the adapter checks the accepted cluster configuration and
pins the selected UPF pod UIDs and container IDs in an independent authority
artifact. Capture checks these identities again before and after reading the
conntrack table. Schema-v2 translation evidence binds the authority hash, operation,
deployment, path plan and publisher run/client IDs; the verifier checks the raw
conntrack row, its hash, and capture time within the publisher session and within
120 seconds of authority acquisition. Older unbound translation records are rejected.
Conntrack capture remains bound to the pinned UPF container identity. The helper
first reads the UPF container's own procfs view. If the image does not expose
`/proc/net/nf_conntrack` or `/proc/net/ip_conntrack`, a containerd-backed
runtime may be resolved from the already-pinned `containerd://...` ID to its
single live task PID. The helper first tries that process's
`/proc/<pid>/net/*conntrack` view. On kernels that do not expose those procfs
entries, it enters the exact pinned task's network namespace with `nsenter` and
queries netfilter through `conntrack -L -p tcp -o extended`. The `conntrack`
package is a declared SynthRAN host dependency. Both paths remain scoped to the
same pinned UPF network namespace, not the core host's generic conntrack table;
failure to resolve exactly one live task or obtain that namespace's netfilter view
still fails closed.

For the reviewed OAI deployment, the selected UPF is identified by the exact
`app.kubernetes.io/name=oai-upf` label. Live qualification on 2026-09-30 observed
the OAI UPF owning `tun0=12.1.1.1/24`, `eth0=10.244.0.11/24`, and explicit
SNAT from the `12.1.1.0/24` UE pool to `10.244.0.11` on `eth0`. The broker
therefore legitimately observes the translated UPF address rather than the UE PDU
address, and OAI must use the same independently pinned active-socket conntrack
attestation boundary as the other translated cores.

These hashes detect artifact corruption; they are not cryptographic signatures.
Missing, ambiguous or inaccessible conntrack evidence fails closed; an arbitrary
UPF, pod or management address is never accepted as a translation claim. This
source-side contract still requires live qualification on the supported core
images to prove the conntrack view is available and stable enough at collection
time. A path with no decoded events is reported idle; an entirely empty
workload cannot establish delivery. This adapter makes no RF performance,
one-way-delay, synchronization, statistical or cross-host clock accuracy claim.
