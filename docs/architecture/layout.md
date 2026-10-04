# Package layout and commands

The `synthran` package after the restructuring. `module-inventory.yml` lists
every module with its layer, `import-layers.yml` the allowed imports between
layers and `compatibility.yml` the former module paths;
`tests/test_command_line.py` checks the command map below.

## Packages

| Package | Layer | Owns |
|---|---|---|
| `synthran.core` | core | Standard-library primitives: paths, hashing, JSON, time, processes, redaction, SSH options, locks and failure reporting |
| `synthran.model`, `synthran.ambient_iot` | frozen | The Ambient-IoT model and its protocol integration, byte-identical to the frozen snapshot |
| `synthran.composition` | composition | Cellular Ambient-IoT reader composition contracts |
| `synthran.workload` | workload | Trace generation, bundles, replay and collection |
| `synthran.services` | services | The MQTT data-network service and its credentials |
| `synthran.execution` | execution | Reader operations on an accepted testbed and their transport paths |
| `synthran.agents` | agents | Standard-library scripts copied to and run on testbed hosts |
| `synthran.results` | results | Reconciliation, validation and archival of results |
| `synthran.testbed` | testbed | Scenarios, deployment state and identity, inventory, reservation, acceptance, teardown and deployment support commands |
| `synthran.qualification` | qualification | The deployment matrix and the controller, software and physical qualifications |
| `synthran.cli`, `synthran.commands`, `synthran.__main__` | package | The `synthran` command and the owners it delegates to |

Modules directly under `synthran/` other than `cli.py`, `commands.py`,
`__main__.py` and `__init__.py` are former paths kept by `compatibility.yml`.

## Commands

`synthran` (or `python -m synthran`) runs every supported command. The commands
marked "through `synthran.cli`" are parsed there; every other command is owned
by one module whose `main(argv)` parses its arguments and reports failures
under the same spelling (`cli.DELEGATED`). `synthran.commands` imports an owner
only when its command runs, and the staged reader runtime never imports
`synthran.commands`, so it never loads deployment code.

| Command | Owner |
|---|---|
| `synthran reader run`, `qualify-wrong-route`, `cleanup` | `synthran.execution.runner` (through `synthran.cli`) |
| `synthran reader path` | `synthran.execution.path` |
| `synthran model run` | `synthran.workload.trace` (through `synthran.cli`) |
| `synthran workload replay`, `collect` | `synthran.workload.replay` (through `synthran.cli`) |
| `synthran workload import`, `validate` | `synthran.workload.bundle` (through `synthran.cli`) |
| `synthran results reconcile` | `synthran.results.reconcile` (through `synthran.cli`) |
| `synthran results archive` | `synthran.results.archive_cli` |
| `synthran testbed acceptance` | `synthran.testbed.acceptance` |
| `synthran testbed image-digest` | `synthran.testbed.support.image_digest` |
| `synthran testbed inventory` | `synthran.testbed.inventory` |
| `synthran testbed provenance` | `synthran.testbed.support.provenance` |
| `synthran testbed reference` | `synthran.testbed.support.reference_checkout` |
| `synthran testbed reserve` | `synthran.testbed.reservation.pos` |
| `synthran testbed result-safety` | `synthran.testbed.support.result_safety` |
| `synthran testbed runtime` | `synthran.testbed.support.runtime` |
| `synthran testbed stages` | `synthran.testbed.support.stages` |
| `synthran testbed state` | `synthran.testbed.state` |
| `synthran testbed teardown` | `synthran.testbed.teardown.controller` (also `./teardown.sh`) |
| `synthran testbed timing` | `synthran.testbed.support.phase_timing` |
| `synthran qualify baseline` | `synthran.qualification.baseline` |
| `synthran qualify controller` | `synthran.qualification.controller` |
| `synthran qualify matrix` | `synthran.qualification.matrix` |
| `synthran qualify physical` | `synthran.qualification.campaign.physical` |
| `synthran qualify software` | `synthran.qualification.campaign.software` |

The deployment scripts, Ansible tasks, nox sessions and documentation use these
spellings. The host agents keep their own `python -m` invocations because they
run outside the package runtime.

## Former module paths

The protected qualification workflow runs `python -m synthran.qualification`,
`synthran.controller_qualification`, `synthran.software_baseline`,
`synthran.software_campaign` and `synthran.physical_campaign` from its control
revision against a target checkout that may predate the move, so those paths
stay without a warning. `synthran.scenario` is permanent for the frozen code.
Every other former path warns with a `DeprecationWarning` on import and prints
a notice naming its replacement when run; `compatibility.yml` records when it
may be removed.
