# SynthRAN

SynthRAN is a composable Ambient-IoT and cellular testbed platform. It joins
modeled Ambient-IoT observations to an explicitly selected 5G UE/session and a
declared N6 application endpoint, with inspectable identity and delivery evidence.

A **Cellular Ambient-IoT Reader** is the user-facing device. Internally its
Ambient-IoT receiver, service application, cellular UE, PDU session and execution
placement remain separate so physical and software UE backends can be substituted.

```mermaid
flowchart TD
  Tags["Ambient-IoT tags"] --> Receiver["Modeled reader and decoded observations"]
  Receiver --> Composition["Reader → UE/session composition"]
  Composition --> Physical["Physical modem host"]
  Composition --> Software["Software UE network namespace"]
  Physical --> Network["5G RAN and core"]
  Software --> Network
  Network --> Endpoint["Declared N6 MQTT endpoint"]
  Endpoint --> Evidence["Correlated remote receipts"]
```

The Ambient-IoT model ends at a reader-attributed decoded observation. It does not
claim native 3GPP Ambient-IoT RF support. The composition and service layers decide
which cellular session and service endpoint carry that observation.

## Use

Python 3.11 or newer is required. From a checkout:

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[model,deployment]'
```

Prepare and verify infrastructure using the deployment interface:

```bash
./deploy.sh --help
./deploy.sh
```

Deployment owns provider resources, host preparation, core/RAN/UE lifecycle,
transport validation and the accepted-testbed endpoint. Reader services attach to
that endpoint; they do not reserve resources or repair the network.

Generate a local model workload independently of live infrastructure:

```bash
python -m synthran.cli model run \
  --config synthran/ambient_iot/examples/broadcast.yml \
  --output results/model-example
python -m synthran.cli workload validate --source results/model-example
```

For live reader service execution, use a complete deployment/model configuration
with explicit reader composition and an N6 broker address:

```yaml
composition:
  schema_version: 1
  cellular_readers:
    allow_shared_ue: false
    bindings:
      reader-0: {ue: uesim01}
mqtt:
  broker_address: 192.0.2.10 # replace with the actual declared service host address
  port: 1883
  qos: 1
  topic_prefix: synthran
```

```bash
python -m synthran.cli reader run \
  --config /absolute/path/to/reader.yml \
  --output results/reader-service-001
```

The output directory must be new. Reader identity selects the UE; sensor names,
UE list order and a Linux hostname are never substitutes for that binding.
See [reader service execution](docs/reader-services.md) for prerequisites, artifacts,
cleanup, supported path boundaries and recovery.

## Evidence and capability boundaries

- `decoded-observations.jsonl` preserves all successful reader observations and
  native generation/transmission/decode chronology. `earliest_decode` explicitly
  preserves the existing ownership and RSSI tie policy.
- `resolved-cellular-readers.json` binds the reader to accepted deployment UE,
  slice, DNN and logical session identity. It does not invent a 3GPP PDU Session ID.
- `resolved-reader-executions.json` adds freshly observed interface, PDU address
  and physical host or software pod/container identity.
- `reader-path-plan.json` is an integrity-checked plan, not proof of traversal.
- `delivery-evidence.json` is emitted only after route verification, publisher
  socket identity, broker-observed connection identity and remote payload receipts
  agree. Cleanup status remains separately visible in `operation.json`.

The new reader-service adapter has local semantic and Ansible validation. Physical
modem and software-UE end-to-end qualification must be performed on the selected
live testbed before treating this migration as a live-accepted baseline. It
currently requires the MQTT endpoint to observe the UE's PDU source address and
port; it fails closed on NAT rather than claiming an unproven translation.

## Architecture and development

Permanent ownership is organized as:

| Area | Responsibility |
|---|---|
| `synthran/ambient_iot`, `synthran/model` | Energy, controller, protocol, receiver and decoded observations |
| `synthran/composition` | Explicit reader → UE/session identity |
| `synthran/execution` | Reader placement, selected routing, publishing and delivery evidence |
| `synthran/services` | Declared MQTT endpoint and service lifecycle |
| `synthran/workload` | Immutable event bundles and generic replay |
| `deployment`, deployment modules | Provider and accepted testbed lifecycle |
| `synthran/results`, `synthran/archive` | Offline measurements and opt-in immutable evidence archival |

Forward architecture belongs to [#111](https://github.com/nayreed/SynthRAN/issues/111),
[#112](https://github.com/nayreed/SynthRAN/issues/112),
[#113](https://github.com/nayreed/SynthRAN/issues/113) and
[#123](https://github.com/nayreed/SynthRAN/issues/123). The narrow composition schema
above is a migration seam, not the final complete scenario language.

Historical studies are preserved in explicit archive refs and Git history; see
[retirement evidence](docs/roadmap/experiment-retirement.md).

Further documentation:

- [Ambient-IoT model](docs/ambient-iot.md)
- [Host preparation](docs/host-preparation.md)
- [Reservation authority](docs/reservation-authority.md)
- [Transport contract](docs/transport-contract.md)
- [Pinned upstream execution contract](docs/5g-ansible-execution-contract.md)
- [Contributing](CONTRIBUTING.md)

SynthRAN integrates upstream stacks rather than reimplementing them. See
[third-party provenance](third_party/NOTICE.md) and the Apache-2.0 [license](LICENSE).
