# Issue #122 — Gate 0 retirement audit

Frozen baseline: `050382cb0ed9f69a97b284d01ea7777c9d8c3594` on `main`.

Preserved archive: `archive/pre-experiment-retirement-2026-09-29`.

Working branch: `roadmap/122-gates-0-1`.

This audit is the deletion/migration authority for the first retirement slice. The companion `experiment-retirement-gate0-inventory.yml` enumerates every file in the current retirement scope with its frozen blob SHA.

## Reachability findings

The reusable Ambient-IoT model is already mostly outside the campaign controller. No current file under `synthran/model/` or `synthran/ambient_iot/` imports `synthran.experiments`.

The active platform coupling that blocks retirement is narrow:

| Caller | Current dependency | Gate 1 action |
| --- | --- | --- |
| `synthran/workload/trace.py` | imports `synthran.experiments.load_scenario` | move to permanent Ambient-IoT scenario loader |
| `synthran/workload/bundle.py` | imports `synthran.experiments.load_scenario` | move to permanent Ambient-IoT scenario loader |
| `synthran/experiment_runtime/runner.py` | imports scenario helpers from `synthran.experiments` | legacy adapter may consume new loader while runtime remains |
| Ex1 campaign/qualification | imports `parallel_map` from `synthran.experiments` | historical only; no reason to move into platform |
| CI/docs/shell launcher | call campaign controller directly | retained until Gate 6, then removed/migrated |

`synthran.experiment_environment` is reached by `synthran.experiments` and Ex2 campaign code, not by the Ambient-IoT model/workload path. It remains a function-by-function Gate 4/6 review item.

## Ownership decisions

### Keep as platform primitives

- `synthran/model/` — Amber-derived/native scientific primitives; #111.
- `synthran/ambient_iot/` — Ambient-IoT orchestration, protocols and evidence; #111.
- `synthran/workload/` — reusable immutable event bundles/replay; remove campaign-controller imports now; #113.
- deployment identity/state/accepted-testbed primitives — keep independently of campaign terminology; #112/#113/#123.

### Extract or reimplement, not copy wholesale

- Ex2 `runtime.py`, `traffic.py`, `telemetry.py`, `udp_sender.py`, `udp_receiver.py`: inspect function-by-function for route/path proof, UE binding, runtime snapshots and remote delivery evidence.
- experiment-runtime broker role: candidate reusable N6 service endpoint.
- physical publisher role: candidate reader service + physical UE session binding.
- software UE publisher role: candidate reader service placement + software UE tunnel/session binding.

Any extracted code must lose study-specific treatment/campaign semantics and receive a permanent owner under #112/#113.

### Rewrite as tests, then delete source

Ex1 `qualification.py` contains potentially useful invariant checks, but Ex1 itself is not retained. Any invariant still authoritative is rewritten as a clean #123 platform test. The Ex1 file is later deleted with the study tree.

### Delete after replacement gates

- `experiment.sh`
- `Experiments/`
- `synthran/experiments.py`
- `synthran/experiment_runtime/`
- campaign-specific docs/templates/CI/package-data

## Gate 1 boundary

Gate 1 is intentionally narrow. It does **not** solve reader identity or the current `gateway == selected deployment UE` compatibility model; those are Gates 2–3. Gate 1 only makes reusable Ambient-IoT/workload execution independent of the campaign controller while preserving current behavior.

The permanent loader therefore lives under `synthran.ambient_iot` and preserves the existing scenario semantics until the decoded-observation and Cellular Ambient-IoT Reader seams replace them.
