<div align="center">

# SynthRAN

**Ambient-IoT modelling and reproducible 5G operation across virtual and physical testbeds.**

<p>
  <a href="https://github.com/nayreed/SynthRAN/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?style=flat&logo=python&logoColor=white" alt="Python >=3.11"></a>
  <a href="https://github.com/nayreed/SynthRAN/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/version-0.1.0-7C3AED?style=flat" alt="Project version 0.1.0"></a>
  <a href="https://github.com/nayreed/SynthRAN/actions/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub_Actions-2088FF?style=flat&logo=githubactions&logoColor=white" alt="GitHub Actions CI"></a>
  <a href="https://github.com/nayreed/SynthRAN/commits/main"><img src="https://img.shields.io/badge/history-commits-555555?style=flat&logo=git&logoColor=white" alt="Commit history"></a>
  <a href="https://github.com/nayreed/SynthRAN/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-2F855A?style=flat" alt="Apache-2.0 license"></a>
</p>

</div>

SynthRAN is a research-software platform for studying how an **energy-constrained Ambient-IoT source process** becomes an **observable application-level outcome across a programmable 5G network**.

Infrastructure ownership remains explicit:

- **`deploy.sh` owns infrastructure** — reservation, provisioning, core/RAN/radio deployment, UE preparation, verification, attestation, and accepted deployment state.

> **Claim boundary:** Ambient-IoT harvesting, capacitor behavior, backscatter access, collision, and decoding are modeled. When a physical N300/N320 path is used, it carries the **5G gateway transport** for a frozen decoded workload; it does not turn the upstream Ambient-IoT radio link into a physical implementation.

---

## System model

```mermaid
flowchart LR
    subgraph SOURCE["Modeled Ambient-IoT source"]
        ENERGY["Harvested energy"] --> CAP["Capacitor"]
        CAP --> CTRL["Controller"]
        CTRL --> SENSE["Sensing"]
        SENSE --> MAC["Access protocol"]
        MAC --> TX["Backscatter attempts"]
        TX --> RX["Receiver / SINR / collision / SIC"]
        RX --> EVENTS["Decoded event trace"]
    end

    subgraph TESTBED["5G infrastructure layer"]
        DEP["./deploy.sh"] --> RES["Reserve / resolve"]
        RES --> PREP["Prepare"]
        PREP --> CORE["5G core"]
        CORE --> RAN["RAN + radio"]
        RAN --> UE["Gateway UE(s)"]
        UE --> VERIFY["Verify + attest"]
    end

    subgraph ATTACH["Read-only accepted-testbed attachment"]
        ACCEPTED["Accepted deployment identity"] --> COMPAT["Compatibility gate"]
        COMPAT --> REPLAY["Workload replay"]
    end

    EVENTS --> REPLAY
    VERIFY --> ACCEPTED
    REPLAY --> UE
    UE --> APP["N6-side application / collector"]
    APP --> RESULT["Reconciled evidence"]
```

---

## Public interfaces

### Deploy infrastructure

```bash
./deploy.sh
```

`deploy.sh` owns infrastructure state. It resolves and reserves resources, prepares hosts, deploys supported core/RAN/radio/UE combinations, verifies the live system, and publishes an accepted deployment identity.

```bash
./deploy.sh --help
```

A caller-supplied deployment file may be used with `--config <file>`. SynthRAN intentionally avoids maintaining a second duplicated catalog of generic deployment scenarios.

### The `synthran` command

Every package command runs through one command, `synthran` (or `python -m synthran`):

| Area | Commands |
|---|---|
| `synthran reader` | `run`, `qualify-wrong-route`, `cleanup`, `path` |
| `synthran model` | `run` |
| `synthran workload` | `replay`, `collect`, `import`, `validate` |
| `synthran results` | `reconcile`, `archive` |
| `synthran testbed` | `acceptance`, `image-digest`, `inventory`, `provenance`, `reference`, `reserve`, `result-safety`, `runtime`, `stages`, `state`, `teardown`, `timing` |
| `synthran qualify` | `baseline`, `controller`, `matrix`, `physical`, `software` |

`synthran <area> <command> --help` describes each one. [`docs/architecture/layout.md`](docs/architecture/layout.md) maps every command to the module that owns it.

## Ambient-IoT model

The scientific model lives primarily in [`synthran/model/`](synthran/model/) and [`synthran/ambient_iot/`](synthran/ambient_iot/).

It includes:

- deterministic and stochastic harvested-energy inputs;
- capacitor charging, leakage, voltage limits, and energy accounting;
- energy-aware controller state transitions;
- sensing opportunities and explicit timing/phase semantics;
- backscatter transmission timing and propagation abstractions;
- broadcast, unicast, contention-oriented, and SIC-assisted access behavior;
- airtime overlap, collision handling, SINR-based decoding, and SIC;
- stable sensor/sample/event lineage;
- canonical decoded `events.jsonl` traces;
- immutable workload bundles with source/dependency fingerprints.

The repository keeps one bundled low-level scientific reference configuration:

```text
synthran/configs/reference.yml
```


---

## 5G testbed layer

[`deployment/`](deployment/) and `deploy.sh` own infrastructure orchestration.

<div align="center">
<table>
  <thead>
    <tr>
      <th align="center">Capability</th>
      <th align="center">Repository support</th>
    </tr>
  </thead>
  <tbody>
    <tr><td align="center">Virtual radio path</td><td align="center">RFSIM-based software deployment</td></tr>
    <tr><td align="center">Physical radio path</td><td align="center">R2Lab with supported N300/N320 paths</td></tr>
    <tr><td align="center">5G core integrations</td><td align="center">Open5GS, OAI, free5GC</td></tr>
    <tr><td align="center">RAN integrations</td><td align="center">srsRAN, OAI, UERANSIM where supported by the selected platform</td></tr>
    <tr><td align="center">UE paths</td><td align="center">Software UEs and supported physical modem paths</td></tr>
    <tr><td align="center">Deployment evidence</td><td align="center">Resolved identity, runtime evidence, source revision, and accepted endpoint</td></tr>
  </tbody>
</table>
</div>

The existence of implementation code is not treated as proof that a combination has passed current physical acceptance. Physical capability claims remain tied to actual run evidence.

The [canonical qualification matrix](synthran/configs/deployment-matrix.yml) records each core/RAN/platform/radio candidate, its UE contract, current state, and required evidence. The 21 valid integration rows are controller-qualified on the real Duckburg controller after same-SHA hosted source qualification; the six UERANSIM + R2Lab physical-radio rows remain unsupported. Controller qualification proves native controller resolution and source contracts without remote infrastructure mutation—it does not claim protected SOP/software-radio or physical R2Lab qualification. See [qualification policy](docs/ci/qualification.md) for the distinction between controller checks and live support.

For SOP host-preparation choices and the current physical validation procedure, see [`docs/host-preparation.md`](docs/host-preparation.md) and [`docs/issue124-r2lab-validation.md`](docs/issue124-r2lab-validation.md).

### Upstream deployment foundation

Substantial portions of SynthRAN's deployment layer derive from [`sopnode/5g_ansible`](https://github.com/sopnode/5g_ansible), developed at **Inria Sophia Antipolis / SophiaNode / R2Lab / SLICES-RI**. SynthRAN preserves upstream provenance and modifications under [`third_party/sopnode-5g-ansible/`](third_party/sopnode-5g-ansible/). The upstream project is Apache-2.0 licensed.

If the derived deployment layer contributes to research, also cite:

> Y. Amami, Z. Mabrouk, C. Barakat, T. Turletti, “Toward Real-Time RAN Observability in Open-Source 5G Systems,” 29th Conference on Innovation in Clouds, Internet and Networks (ICIN 2026), Athens, Greece, Mar. 2026. DOI: [10.1109/ICIN69025.2026.11481836](https://doi.org/10.1109/ICIN69025.2026.11481836).

---

## Read-only accepted-testbed attachment

Workloads consume accepted infrastructure without inheriting authority to mutate it.

The attachment layer validates:

- accepted endpoint and deployment identity;
- saved acceptance evidence;
- core/RAN/platform/radio compatibility;
- required node roles and UE bindings;
- selected slice/profile requirements;
- private execution context required to invoke the existing deployment.

Each attached workload pins the accepted deployment identity. If infrastructure identity changes, the workload must requalify rather than silently mixing evidence.

Attachment proves compatibility with a **previously accepted** deployment. Fresh RF state, UE attachment, PDU-session state, and user-plane liveness still require run-time evidence.

---

## Evidence and reproducibility

Deployment evidence is written beneath:

```text
results/<deployment-run-id>/
```

A defensible result should remain traceable to its source revision, resolved configuration,
accepted deployment identity when live infrastructure is used, workload evidence, runtime
delivery evidence, and retained artifacts.

SynthRAN distinguishes between:

1. **implemented capability** — code exists and contract checks pass;
2. **accepted runtime behavior** — a specific deployment/run passed its acceptance gates.

Those categories are never interchangeable.

---

## Repository map

```text
SynthRAN/
├── deploy.sh                  # infrastructure controller
├── deployment/                # provisioning, networking, core/RAN/UE integration
├── synthran/
│   ├── cli.py                 # the synthran command
│   ├── core/                  # shared standard-library primitives
│   ├── model/                 # Ambient-IoT scientific primitives (frozen)
│   ├── ambient_iot/           # protocol/model integration and evidence (frozen)
│   ├── composition/           # cellular reader composition contracts
│   ├── workload/              # immutable workload and replay logic
│   ├── services/              # MQTT data-network service
│   ├── execution/             # reader operations on an accepted testbed
│   ├── agents/                # scripts run on testbed hosts
│   ├── results/               # reconciliation, validation and archival
│   ├── testbed/               # deployment state, identity, reservation, teardown
│   ├── qualification/         # deployment matrix and qualification runs
│   └── configs/
│       └── reference.yml
├── docs/                      # focused technical documentation
├── third_party/               # upstream provenance records
├── CITATION.cff               # machine-readable citation metadata
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

---

## Validation philosophy

CI verifies software contracts that are meaningful without privileged hardware,
including syntax, package metadata, model/workload invariants, immutable evidence
behavior, and accepted-testbed attachment logic.

CI deliberately does **not** pretend to replace:

- authorized physical N300/N320 acceptance;
- live RF measurements;
- current UE/PDU-session/user-plane verification.

Those remain runtime evidence.

---

## Project status

SynthRAN is pre-1.0 research software under active development. The package is currently versioned as `0.1.0`.

Forward architecture belongs to [#111](https://github.com/nayreed/SynthRAN/issues/111), [#112](https://github.com/nayreed/SynthRAN/issues/112), [#113](https://github.com/nayreed/SynthRAN/issues/113), and [#123](https://github.com/nayreed/SynthRAN/issues/123).

<div align="center">
<table>
  <thead>
    <tr>
      <th align="center">Area</th>
      <th align="center">Status</th>
    </tr>
  </thead>
  <tbody>
    <tr><td align="center">Ambient-IoT scientific model</td><td align="center">Implemented; retained qualification/contract checks cover declared semantics</td></tr>
    <tr><td align="center">Immutable source/workload evidence</td><td align="center">Implemented</td></tr>
    <tr><td align="center">5G deployment controller</td><td align="center">Public through <code>./deploy.sh</code></td></tr>
  </tbody>
</table>
</div>

---

## Citation

If SynthRAN contributes to published work, cite the exact software version or Git commit used. Machine-readable citation metadata is provided in [`CITATION.cff`](CITATION.cff).

A DOI will be added only when an actual archival release exists; the repository does not use placeholder citation identifiers.

---

## Contributing

Contribution and validation expectations are documented in [`CONTRIBUTING.md`](CONTRIBUTING.md). Bug reports use structured GitHub issue forms so implementation defects and testbed evidence are not mixed together.

---

## License

**Copyright © 2026 Rezwan Ahmad Nayreed.**

SynthRAN-original material is licensed under the **Apache License 2.0**. See [`LICENSE`](LICENSE) for the full license text. Upstream-derived components retain their own provenance and licensing records under [`third_party/`](third_party/).
