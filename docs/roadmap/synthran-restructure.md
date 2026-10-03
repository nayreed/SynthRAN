# Restructure the `synthran/` package

Scope: **`synthran/` only.** `deployment/`, `deploy.sh`, workflows and `tests/` change only where they call a moved module.
Rule for every PR: **move and deduplicate only, no behaviour change.** Sealed hashes, evidence file names and CLI flags stay byte-identical unless a step below says otherwise.

---

## 0. Frozen: the Amber-derived Ambient-IoT code

The Ambient-IoT model comes directly from [Amber](https://github.com/nayreed/Amber). Its provenance is recorded in `third_party/amber/SOURCE.json`: pinned commit `08dd6bd`, one recorded local patch to `synthran/model/propagation.py`.

**Frozen paths:** `synthran/model/**` and `synthran/ambient_iot/**` (20 modules, ~4,900 lines).

* No content edits, deletions, renames or moves. These files keep their exact bytes and paths.
* No changes to their imports. They import `synthran.model`, `synthran.scenario` and `synthran.composition.readers`, so **those three import paths must stay valid**. If `synthran/scenario.py` moves, a permanent re-export module stays at `synthran/scenario.py`.
* Code outside the frozen paths may change how it *calls* the model, but not the model itself.
* Problems found inside the frozen paths are fixed upstream in Amber and re-imported, with `SOURCE.json` updated. They are not handled in this issue.
* Phase 0 adds a fidelity test (see §7) so the freeze is checked by CI, not only by convention.

Everything below applies to the remaining **60 modules (~17,800 lines)**.

---

## 1. Current state (outside the frozen paths)

| Metric | Value |
|---|---|
| Lines in scope | ~17,800 |
| Modules flat at the `synthran/` top level | 47 (the path does not show which layer a file belongs to) |
| `ROOT = Path(__file__).resolve().parents[N]` definitions | 11 |
| Private exception classes, all `RuntimeError` subclasses | 12 |
| `raise ValueError(...)` sites (no stage or origin information) | 542 |
| Coverage floor (`pyproject.toml`) | 36.73 % |

The in-scope code has three subsystems, but they are mixed together at the top level:

1. **Testbed lifecycle**: `scenario`, `inventory`, `reservation*`, `deployment_*`, `acceptance`, `teardown*`, `host_preparation`, `pos_images`, `r2lab`, `image_digest`, `cluster_identity`, `provenance`, `phase_timing`, `runtime`, `reference_checkout`, `result_safety`, `profile_validation`
2. **Workload execution on an accepted testbed**: `composition/`, `workload/`, `execution/`, `services/`, `mqtt_auth`, `testbed_attachment`, `results/`
3. **CI qualification**: `qualification`, `controller_qualification`, `live_policy`, `live_evidence`, `physical_policy`, `physical_evidence`, `physical_campaign`, `software_campaign`, `software_baseline`

There is also no shared base layer. Every module writes its own JSON, hash, timestamp, lock and subprocess helpers (see §4).

---

## 2. Target layout

```
synthran/
├── model/                   # FROZEN (Amber) — unchanged path and content
├── ambient_iot/             # FROZEN (Amber integration) — unchanged path and content
│
├── core/                    # stdlib only; imports nothing from synthran
│   ├── errors.py            # SynthRANError(stage, code) + one subclass per layer
│   ├── jsonio.py            # read_object, read_jsonl, write_json_atomic, JsonlLog
│   ├── hashing.py           # canonical_json, content_hash, file_sha256 (one format)
│   ├── timeutil.py          # utc_now, parse_utc, require_fresh
│   ├── validate.py          # require, mapping, safe_name, integer_in_range …
│   ├── paths.py             # repo_root(), state_dir(), repo_path("deployment/…")
│   ├── process.py           # run(argv, stage=…, evidence=…), run_playbook(...)
│   ├── ssh.py               # one SSH option builder (known_hosts, -F /dev/null, BatchMode)
│   └── locks.py             # exclusive_lock(path), guarded workspace root
│
├── scenario.py              # stays: imported by frozen ambient_iot/scenario.py
│                            # (implementation may move to testbed/; this re-exports it)
├── testbed/                 # everything deploy.sh / teardown.sh drives
│   ├── scenario.py  profile_validation.py  inventory.py
│   ├── state.py             # ← deployment_state.py
│   ├── identity.py          # ← deployment_identity.py + cluster_identity.py
│   ├── acceptance.py        # + deployment_evidence CLI folded in
│   ├── attachment.py        # ← testbed_attachment.py (read-only API used by execution/)
│   ├── reservation/  { pos.py, r2lab.py, release.py, host_preparation.py, images.py }
│   ├── teardown/     { state.py, controller.py }
│   └── support/      { image_digest.py, provenance.py, phase_timing.py,
│                       runtime.py, reference_checkout.py, result_safety.py }
│
├── composition/readers.py   # stays at this path (imported by frozen code)
├── workload/                # trace, bundle, replay, collect (collect split out of replay.py)
├── services/                # mqtt.py + mqtt_auth.py
├── execution/               # controller-side orchestration on an accepted testbed
│   ├── runner.py  path.py  readers.py  evidence.py  translation.py
│   └── ansible/
├── agents/                  # single-file, stdlib-only scripts copied to remote hosts
│   └── route.py  wrong_route.py  publisher_cleanup.py
├── results/                 # reconcile.py  metrics.py  archive.py
├── qualification/
│   ├── matrix.py            # ← qualification.py
│   ├── controller.py        # ← controller_qualification.py
│   ├── policy/   { common.py, software.py, physical.py }
│   ├── evidence/ { common.py, software.py, physical.py }
│   ├── campaign/ { base.py, software.py, physical.py }
│   └── baseline.py          # ← software_baseline.py
├── configs/  data/
└── cli.py                   # one entry: synthran <area> <command>
```

### Dependency direction (enforced by a test)

```
core  ←  testbed        ←  qualification
core  ←  composition    ←  workload  ←  execution  →  testbed.attachment
core  ←  services, results
model, ambient_iot (frozen)  →  synthran.scenario, composition.readers   (existing edges, allow-listed)
agents → (nothing; stdlib only)
```

* `composition/readers.py:12` imports `deployment_state.content_hash`. After the move it imports `core.hashing`, and its public names stay unchanged because frozen code uses them.
* `execution/` reads the testbed only through `testbed.attachment`.
* Enforce these rules with an AST test modelled on the existing `tests/test_retirement_surface.py`, which already walks imports. The frozen code's existing edges are recorded as an explicit allow-list.

**Finding where a problem came from:** the package path *is* the stage. An error from `synthran.testbed.reservation.pos` came from POS reservation. An error from `synthran.execution.path` came from reader path planning. An error from `synthran.model` or `synthran.ambient_iot` came from the Amber model.

---

## 3. Making failures traceable

1. **`core/errors.py`**
   ```python
   class SynthRANError(Exception):
       def __init__(self, message, *, stage=None, code=None, evidence=None): ...
   class TestbedError(SynthRANError): ...
   class ExecutionError(SynthRANError): ...
   class QualificationError(SynthRANError): ...
   ```
   * `stage` defaults to the raising module's `__name__`.
   * The 12 existing classes (`ReservationError`, `TeardownError`, `PhysicalCampaignError`, `SoftwareCampaignError`, …) become subclasses, so existing `except` clauses keep working.
   * Replace `ValueError` gradually, one layer per PR. Start with `testbed/` and `execution/`.
   * Errors raised by frozen model code are not changed. Callers outside the frozen paths wrap them at the boundary, for example `workload/trace.generate` → `ExecutionError(stage="ambient_iot")`, so the origin is still recorded.
2. **One failure record.** Each CLI entry point catches `SynthRANError` in one place. It writes `failure.json = {stage, code, message, evidence_dir, at}` and exits with a per-layer exit code: 3 for testbed, 4 for execution, 5 for qualification, 6 for model. Today `execution/runner.py`, `software_campaign.py`, `physical_campaign.py`, `teardown.py` and `reservation_release.py` each write their own failure shape.
3. **`core/process.run(argv, *, stage, evidence_dir)`** records `{stage, argv (redacted), rc, duration_s, stderr_tail}` for every external command. In-scope code has 33 direct `subprocess.run` calls across 18 modules, each with its own wrapper: `reservation.run`/`run_visible`, `controller_qualification._run_read_only_command`, `reservation_release._remote`, `teardown_controller._run_ansible_phase`, `execution/runner.playbook`, and others.
4. **Logging instead of `print`.** Use logger name = module path. Today `reservation.py`, for example, prints progress to stdout.

---

## 4. Generic helpers: remove the duplicates

| Generic function (`core/`) | Duplicates today |
|---|---|
| `jsonio.write_json_atomic` | `acceptance._atomic_json`, `teardown._atomic_json`, `reservation._write_json`, `archive._write_json`, `controller_qualification._write_json` (not atomic), `execution/path._write_object`, `execution/runner.write_json` (not atomic), `execution/route.write_json`, `execution/wrong_route.write_json`, `live_policy.write_record` (the only one that fsyncs), `phase_timing._write`, `deployment_state._atomic_text` |
| `jsonio.read_object` | `testbed_attachment._read_object`, `execution/path._read_object`, `teardown._read_object`, `reservation_release._read_object`, `deployment_state.read_json`, `execution/runner.read_json`, `live_policy.read_record`, `phase_timing._read`, `reservation._read_managed_state` |
| `jsonio.read_jsonl` / `JsonlLog` | `execution/runner.read_jsonl`, `results/reconcile._read`, `workload/bundle.read_events`, `workload/replay.JsonlLog` |
| `hashing.canonical_json` / `content_hash` | `deployment_state._canonical`, `archive._canonical`, `workload/bundle.canonical`, plus inline `json.dumps(sort_keys=True)` hashing in `execution/route.py`, `execution/runner.py` and others |
| `hashing.file_sha256` | `archive._sha256`, `provenance._sha256`, `physical_evidence._sha256`, `deployment_identity._sha256_file`, `acceptance._file_sha256`, `workload/bundle.digest` |
| `timeutil.utc_now` | `physical_campaign._now`, `software_campaign._now`, `teardown._now`, `phase_timing._utc_now`, `workload/replay._utc` |
| `timeutil.parse_utc` / `require_fresh` | `execution/authority.require_fresh`, `execution/route.require_fresh_binding`, `live_evidence.timestamp`, `physical_evidence.timestamp`, `physical_policy._parse_timestamp`, `acceptance._parse_observed_at` |
| `validate.require` / `mapping` | `live_evidence.require`, `physical_evidence.require`, `physical_policy._require`; `_mapping` in `scenario`, `profile_validation`, `execution/readers`, `services/mqtt`; `reservation._safe_mapping` |
| `paths.repo_root()` | 11 separate `ROOT = …parents[1|2]` definitions |
| `ssh.options()` | `r2lab.ssh_options`, `inventory._ssh_common_args`, `reservation.py:653`, `software_baseline.py:91` |
| `locks.exclusive_lock` / guarded root | `live_policy.workspace_lock`/`campaign_lock`/`assert_idle`, `physical_campaign._campaign_lock`/`_assert_idle`, `teardown_controller._acquire_lock`, `execution/runner.deployment_lock` and the lock inside `_execute` |
| `process.run_playbook` | `execution/runner.playbook`, `teardown_controller._ansible_playbook` + `_run_ansible_phase` |
| shared constants | `reservation.ACQUISITION_MODES/PROVIDER_MODES` (`reservation.py:28-29`) duplicate `scenario._RESERVATION_MODES/_PROVIDER_MODES` (`scenario.py:23-24`); `_slice_assignments` is duplicated in `physical_policy.py:42` and `controller_qualification.py:227` |

### Large copy-paste blocks

* **`software_campaign.py` vs `physical_campaign.py`.** Lines 39–240 vs 46–368 are about 80 % identical. The only differences are the exception class name, the message text and one extra `radio_unit` field. The shared parts are `_now`, `_campaign_id`, `_result_directories`, `_clone_source`, `_invoke_deploy`, `_invoke_teardown`, `_require_previous_torn_down`, `_write_scenario`, `_row_record`, `_copy_row_evidence`, `_export_campaign`, `_fail_campaign` and `_active_record`. These move to `qualification/campaign/base.py` as a `Campaign` class with `kind`, `rows()`, `scenario_for(row)` and `extra_checks()` hooks.
* **`physical_campaign._assert_idle` / `_campaign_lock` copy `live_policy.assert_idle` / `workspace_lock`.** Only the lock file name and messages differ. Merge them into one function that takes `(root, lock_name, label)`.
* **`live_evidence.py` vs `physical_evidence.py`.** Both have `require`, `timestamp` and `canonical_deployment` (each `chdir`s to `ROOT`). Merge into `qualification/evidence/common.py`.
* **`execution/runner.publish_paths` vs `qualify_wrong_route_paths`.** Both run prepare → refresh → re-prove the binding → playbook → refresh → re-prove. Extract `_run_bound(path, playbook, label)`.

**Remote-execution constraint.** `agents/route.py`, `agents/wrong_route.py` and `workload/cleanup.py` are copied one by one to hosts by `execution/ansible/roles/reader_service/tasks/prepare.yml:19-32`. They cannot import `synthran.core`. The duplication in those files stays, but it is contained: `agents/` gets a test that fails on any `synthran` import. The same applies to the runtime staging list (bug B6).

---

## 5. Code that is not needed (outside the frozen paths)

Each item was checked with a repo-wide grep over `synthran/`, `tests/`, `tools/`, `deployment/`, `deploy.sh`, `teardown.sh`, `noxfile.py` and `.github/`.

| Item | Evidence | Action |
|---|---|---|
| `deployment_evidence.py` (CLI wrapper, 31 lines) | Not called by any script or workflow | Fold into `testbed/acceptance.py` as a subcommand, or delete |
| `archive.py` + `archive_cli.py` (~320 lines) | Only tests use them. `software_baseline._archive_failed_campaign` does its own archiving. | Decide: wire into `results/` or delete both |
| `image_digest.resolve_docker_hub` | 0 callers | Delete |
| `reservation._allocate_for_fresh` | 0 callers ("compatibility helper") | Delete |
| Inline `__import__("datetime")` / `__import__("pathlib")` | `deployment_state.py:402`, `reservation_release.py:250`, `cli.py:110` | Replace with normal imports |

Estimated size reduction for the in-scope ~17.8k lines: about 450 lines of dead code (if the archive modules go), about 350 from merging the campaigns, and about 400 from deduplicating helpers. That is roughly −7 %. The bigger gain is that each class of bug has one place to fix.

---

## 6. Bugs and illogical actions (outside the frozen paths)

| # | Severity | Location | Problem |
|---|---|---|---|
| B1 | **High** | 11× `ROOT = Path(__file__).resolve().parents[1]`; CWD-relative paths at `scenario.py:35-49`, `inventory.py:34-37,71,214,268-272`, `reservation.py:21` (`.synthran/pos-reservation.json`) | Works only from a **source checkout run from the repo root**. `pyproject.toml` builds an installable wheel and excludes `deployment*`, so in a pip install `ROOT` points into `site-packages` and every `deployment/...` lookup fails. The code works around this with process-global `contextlib.chdir(ROOT)` in `controller_qualification`, `live_evidence`, `physical_evidence` and `physical_campaign`, which is not thread-safe and hides the dependency. Fix: `core.paths.repo_root()` raises a clear error when it is not running in a checkout, and all paths resolve against it. `synthran/scenario.py` keeps its public `load_scenario` signature because frozen code calls it. |
| B2 | **High** | `deployment_state._canonical` vs `archive._canonical` vs `workload/bundle.canonical`; the `_sha256` variants | **The same object gets different digests in different modules.** `content_hash` adds a `sha256:` prefix and accepts `NaN`. `bundle.canonical` uses `allow_nan=False` and no prefix. `archive._canonical` appends `"\n"`. `physical_evidence._sha256` is prefixed, while `archive`, `provenance` and `deployment_identity` return bare hex. Unify in `core.hashing`, but **freeze `content_hash` bytes with golden tests first**: sealed identities on disk depend on it. Changing the format requires a schema-version bump. |
| B3 | Medium | `execution/runner.py:52`, `controller_qualification.py:51`, `execution/route.py:21` | Evidence writes are not atomic or not durable. `runner.write_json` is a plain `write_text`, so a crash leaves truncated `delivery-evidence.json` or `operation.json`. `route.write_json` is called a "durable acquisition journal" in its docstring, but it never fsyncs. It also uses `with_suffix(".tmp")`, which replaces the extension, unlike every other variant. Only `live_policy.write_record` fsyncs. |
| B4 | Medium | `r2lab.py:39` vs `inventory._ssh_common_args`, `reservation.py:653`, `software_baseline.py:91` | `r2lab.ssh_options`' own docstring says the controller's `~/.ssh/config` must never be inherited. `-F /dev/null` is applied only there, and only when `host == "faraday.inria.fr"`. The other three SSH builders inherit the user's SSH config, so Ansible, reservation and baseline can connect differently from the verified path. |
| B5 | Medium | `deployment_state.py:366-368` | `radio_unit` compares the raw `deployment["platform"] == "rfsim"`, while every sibling field lowercases it first. Input such as `RFSIM` seals the wrong `radio_unit` into `deployment_hash`. |
| B6 | Medium | `execution/runner.py:340-349` | The remote runtime is staged by copying a **hard-coded file list** (`cli.py`, `workload/*.py`). Any new import in `replay.py` or `cli.py` (for example `synthran.core`) breaks only on the remote host at run time. Generate the list from the import closure and test that it imports in a clean venv. **This must be done before Phase 1 touches `workload/`.** |
| B7 | Low | `execution/runner.py:300-305` | The first `resolve_live_reader_executions` result, before service install, is written to evidence without `require_fresh`. Later refreshes do check it, but the file name suggests it is authoritative. |
| B8 | Low | `execution/runner.refresh` | Each path runs the full `verify_live_testbed.yml` twice, plus twice globally, so a run makes 2N+2 full verifications for N paths. Re-proving the binding is intentional, but a lighter binding-only playbook would cut run time. This is a design question for the issue. |
| B9 | Low | `reservation_release.py:250` | Uses local-tz `datetime.now().astimezone()`, while the rest of the code uses UTC. |
| B10 | Low | `reservation.py:28-29` vs `scenario.py:23-24` | Validation and execution keep separate copies of the allowed mode sets, so they can drift apart. |
| B11 | Low | `execution/runner.py:42-49`, `results/reconcile.py` | `read_text()` without an `encoding=`, so the result depends on the platform default. Elsewhere the code uses explicit UTF-8. |

---

## 7. Migration plan (one sub-issue / PR per phase)

Every phase must keep the full suite green (`nox -s tests`, lint, ansible-lint). It must keep the `python -m synthran.<old>` entry points working through a 3-line shim module until Phase 7, must not change any sealed hash, and **must leave `synthran/model/**` and `synthran/ambient_iot/**` byte-identical**.

### Phase 0: Guardrails (no code moves)
- [ ] **Amber fidelity test.** Record a sha256 manifest of every file under `synthran/model/` and `synthran/ambient_iot/` in `third_party/amber/SOURCE.json`. A test fails if any file changes without a matching `SOURCE.json` update. Optionally, a CI job compares `synthran/model/` against Amber `08dd6bd` plus the recorded `local_patches`.
- [ ] Add golden tests that freeze `content_hash`, `deployment_hash`, `path_plan_hash` and workload-bundle digests for fixed fixtures.
- [ ] Add an AST import-layer test with the §2 rules, starting in "report" mode (allow-list of current violations and the frozen code's edges).
- [ ] Add a test that `agents/*` (today `execution/route.py`, `execution/wrong_route.py`, `workload/cleanup.py`) import nothing from `synthran`.
- [ ] Fix B6: derive the runtime staging list from the import closure and test it.

### Phase 1: `core/`
- [ ] Create `core/{jsonio,hashing,timeutil,validate,paths,process,ssh,locks,errors}.py` with unit tests.
- [ ] Replace the duplicates in §4, one module family per commit. Golden tests from Phase 0 must stay green.
- [ ] Fix B3 (atomic and durable writes everywhere), B4 (one SSH policy), B9, B10 and B11 as part of the replacement.

### Phase 2: Delete dead code
- [ ] Remove the items in §5.

### Phase 3: Package layout
- [ ] `git mv` the in-scope modules into the §2 tree: testbed modules → `testbed/`, qualification modules → `qualification/`, remote scripts → `agents/`. `model/` and `ambient_iot/` do not move.
- [ ] Keep `synthran/scenario.py` and `synthran/composition/readers.py` as import paths, because frozen code imports them.
- [ ] Update `pyproject.toml` package-data, the Ansible `src:` paths in `reader_service/tasks/*.yml`, `noxfile.py` and `tests/`.
- [ ] Add a shim at each old `python -m` path used by `deploy.sh`, `teardown.sh`, `run_deployment.sh` and `.github/workflows/_qualification.yml` / `_deployment.yml`: `acceptance`, `controller_qualification`, `deployment_state`, `inventory`, `phase_timing`, `physical_campaign`, `provenance`, `qualification`, `result_safety`, `runtime`, `software_baseline`, `software_campaign`, `teardown_controller`, `reference_checkout`, `image_digest`, `reservation`.
- [ ] Switch the import-layer test to "enforce".

### Phase 4: Merge copy-paste blocks
- [ ] `qualification/campaign/base.py`, with `software.py` and `physical.py` as thin subclasses.
- [ ] One idle/lock guard. One `evidence/common.py`.
- [ ] `execution/runner._run_bound(...)` shared by publish and wrong-route.

### Phase 5: Traceable errors
- [ ] Introduce the `SynthRANError` hierarchy and make the 12 existing classes subclasses.
- [ ] Wrap model errors at the call boundary (`workload/trace`) instead of editing frozen code.
- [ ] Add one `failure.json` writer and per-layer exit codes in `cli.py` and the shims.
- [ ] Convert `ValueError` in `testbed/` and `execution/` first.
- [ ] Use `logging` instead of `print`.

### Phase 6: Paths
- [ ] Fix B1: replace every `ROOT`/CWD-relative path and `contextlib.chdir` with `core.paths`.
- [ ] Add a test that runs `synthran model run` from a temporary directory outside the repo.

### Phase 7: Single CLI, remove shims
- [ ] Move all `python -m synthran.X` callers to `synthran <area> <command>`, for example `synthran testbed state resolve` and `synthran qualify campaign --kind physical`.
- [ ] Delete the shims, except `synthran/scenario.py`, which stays while frozen code imports it.
- [ ] Raise the coverage floor from 36.73 % to the level reached after the Phase 1–6 tests.

### Out of scope for this issue
- Any change inside `synthran/model/` or `synthran/ambient_iot/`. Those changes go upstream to Amber.
- B2 and B5 format changes: these alter sealed hashes, so they need a schema-version decision. File them separately.
- B8 (lighter binding re-proof).
