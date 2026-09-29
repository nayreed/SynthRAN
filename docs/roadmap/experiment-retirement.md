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
software UE service paths, including route failure and recovery. Open5GS/free5GC
masquerade is now covered by an exact selected-UPF conntrack translation contract;
missing or ambiguous translation evidence fails closed. The contract itself still
requires live qualification on the deployed core images. No live physical/software
testbed result is asserted here.

The forward architectural authorities remain #111, #112, #113 and #123. The current
composition schema is deliberately narrow and does not freeze the full #113 schema.
