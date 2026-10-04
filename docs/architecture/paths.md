# Path resolution

Where SynthRAN code looks for its files. `tests/test_installation_boundaries.py`
checks these rules; the `package` nox session checks the installed wheel.

## Roots

| Kind | Resolved against | Examples |
|---|---|---|
| Package resources | `PACKAGE_ROOT`, the installed `synthran` package | `configs/`, `data/`, the reader and MQTT Ansible roles |
| Deployment assets and local state | `checkout_root(purpose)` | `deployment/`, `third_party/`, `.synthran/` |
| Scenario files named in a scenario | the scenario's directory | `network_profile_file`, `ue_catalog_file`, `topology_file` |
| Inputs and outputs named on a command line | the caller's working directory | `--config`, `--run-dir`, `--output` |

`checkout_root(purpose)` in `synthran.core.paths` returns the checkout the
package runs from when it holds `deployment/ansible.cfg`, otherwise the
working directory when that is a checkout, as the deployment scripts expect.
Without either it raises `FileNotFoundError` naming the operation, for example
`the default topology requires a SynthRAN source checkout`. It is called when
an operation needs the checkout, never at import, so an installed wheel imports
and runs its portable commands from any directory.

The scenario defaults (the network profile, UE catalog and topology), the
inventory renderer's staged copies, private execution directory and
`synthran_root`, the POS reservation state and the default Faraday known-hosts
file all resolve through `checkout_root`.

## Rules

- Production code never changes the process working directory (no `chdir`).
- An explicit relative scenario file stays relative to the scenario's
  directory; the loader records that directory as `_source_directory`, which
  redaction and the sealed scenario drop. Sealed deployment records hold no
  checkout or working-directory location.
- `deploy.sh` keeps a relative `--config` relative to the caller, so it never
  changes directory: it refuses to run from anywhere but its checkout root.
  `teardown.sh` changes to its checkout root; its only path option is the
  hidden `--endpoint`, which defaults to the checkout's active endpoint.
- Built archives hold the `synthran` package, its resources and the licenses,
  never `deployment/`, `results/`, `third_party/` or local state.
  `tests/fixtures/installed_package_smoke.py` imports every module from the
  installed wheel outside the checkout, reads the packaged resources, runs the
  portable commands (the deployment matrix, a model run of the packaged
  reference configuration, its workload validation and the results
  reconciliation of that workload) and checks that
  checkout-only operations fail with the message above. A model scenario with
  a `deployment` section reads the checkout's deployment defaults, so it needs
  a checkout or explicit profile, UE catalog and topology files.
