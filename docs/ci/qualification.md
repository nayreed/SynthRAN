# Deployment qualification policy

[`synthran/configs/deployment-matrix.yml`](../../synthran/configs/deployment-matrix.yml)
is the versioned candidate and qualification authority. Its bundled JSON Schema
and `synthran.qualification` validate shape, unique IDs, complete coordinates,
backend semantics, hardware distinction and evidence-reference requirements.

Use `python -m synthran.qualification` to inspect it, or add `--github-matrix`
to obtain GitHub's `include` structure. Workflow YAML must consume this output
rather than declaring another support cross-product.

The initial matrix records 27 coordinates: nine software-radio candidates,
twelve physical-capable candidates split across N300/N320, and six explicitly
unsupported UERANSIM/physical-radio coordinates. Valid candidates start as
`declared`. Existing broad contract jobs and historical manual runs are useful
but do not yet satisfy the per-row qualification introduced by #123.

`ue_contracts` names OAI NR UE, srsUE, UERANSIM UE and physical-modem backends.
Profiles reference the existing UE catalog; tests compare transport/interface
semantics against the production resolver. Listing a catalog profile means it
is eligible for selection, not that every modem has been physically qualified.
Physical evidence must identify the actual selected device, transport, radio,
source revision and cleanup result; evidence for N320 never qualifies N300.

| State | Meaning |
| --- | --- |
| declared | Candidate exists; complete per-row source proof is pending |
| source-qualified | Required source/render suites passed for the recorded source |
| controller-qualified | Actual controller passed non-mutating preflight |
| software-qualified | Protected SOP software-radio deployment and cleanup passed |
| physical-qualified | Protected selected physical-radio/UE path and cleanup passed |
| unsupported | Rejected before mutation, with a reason |
| deferred | Deliberately unavailable pending a documented prerequisite |

The intended qualification is a target, not the current state. Evidence references
must name exact source SHAs and run URLs; schema validation alone does not verify
those run artifacts. Release/live validators must verify provenance, matrix
identity and required claims before accepting evidence. Until those gates exist,
this initial matrix makes no new live-support claims.

Scenario validation consults the matrix before reservation-policy resolution,
profile loading or inventory generation. Unsupported and deferred rows fail
closed. In particular, UERANSIM cannot operate an N300/N320 radio. Declared valid
candidates retain their existing deployment behavior while qualification work
proceeds; `declared` must never be presented as proven success.
