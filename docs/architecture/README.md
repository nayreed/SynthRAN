# Package architecture records

These files describe the `synthran` package as it is, so that moving or
deduplicating code cannot silently change a caller, a sealed identity or the
frozen model. Each record is checked by a test; a failing test names the record
that has to change together with the code.

| Record | Checked by | What it holds |
|---|---|---|
| `frozen-snapshot.json` | `tests/test_frozen_snapshot.py` | The 26 files under `synthran/model/` and `synthran/ambient_iot/` with their SHA-256 digests, and the `synthran.scenario` import path they rely on. The test also pins the digest of the record itself, so accepting a different snapshot is a visible change to two files. `third_party/amber/SOURCE.json` remains the separate origin record. |
| `module-inventory.yml` | `tests/test_module_inventory.py` | Every other module with its owner layer and destination, external callers (shell, workflows, Ansible, deployment scripts, tools, packaging, documentation), remote execution, state paths, stdout consumers and private names used by tests. Package-data globs are recorded with the one glob that currently matches no file. |
| `import-layers.yml` | `tests/test_import_layers.py` | The allowed import direction between layers, the frozen modules' package imports, the current exceptions with the owner and planned resolution of each, and the literal dynamic imports. A new crossing fails, and so does an exception that no longer exists. |
| `campaign-lifecycle.md` | `tests/test_campaign_lifecycle.py` | The software and physical live qualification campaigns compared step by step, with every failure outcome and the recovery boundary. The test runs both campaigns' real clone, deploy, teardown, journal and export code against fake processes and checks the documented order and outcomes. |
| `failures.md` | `tests/test_failure_reporting.py` | The package exception classes and their ancestry, failure metadata, every failure record and its `detail`, the command-line exit and output policy, the frozen-model boundary and diagnostics. |
| `layout.md` | `tests/test_command_line.py` | The packages and their layers, the `synthran` command map and its owners, and the frozen import paths. |
| `paths.md` | `tests/test_installation_boundaries.py` | Which root each kind of path resolves against, the source checkout lookup, the working-directory rules and the installed-wheel boundary. |

Related goldens live in `tests/fixtures/goldens/`:

- `hash-contracts.json` (`tests/test_hash_contracts.py`): canonical bytes and
  digests for deployment, composition, path-plan, MQTT service, workload bundle
  and archive identities, including the exceptions raised for non-finite or
  unserializable input.
- `interfaces.json` (`tests/test_interface_contracts.py`): exports and
  signatures, argparse trees, characterized command outcomes (exit code, last
  output lines, JSON shape of successful output, working-directory writes),
  the field names written by every failure and recovery record producer, SSH
  option profiles and the 27 canonical matrix decisions.

## Updating a record

Change a record only when the behavior change is intended and reviewed. The
computed fields of `module-inventory.yml` must equal what the test derives from
the source; the test output shows the expected value. Goldens are regenerated
from the test module's `observe()` function and the diff is reviewed like code.
