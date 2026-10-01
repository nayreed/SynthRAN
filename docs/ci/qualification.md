# Deployment qualification policy

[`synthran/configs/deployment-matrix.yml`](../../synthran/configs/deployment-matrix.yml)
is the versioned candidate and qualification authority. Its bundled JSON Schema
and `synthran.qualification` validate shape, unique IDs, complete coordinates,
backend semantics, hardware distinction and evidence-reference requirements.

Use `python -m synthran.qualification` to inspect it, or add `--github-matrix`
to obtain GitHub's `include` structure. Workflow YAML must consume this output
rather than declaring another support cross-product.

The matrix records 27 coordinates: nine software-radio candidates, twelve
physical-capable candidates split across N300/N320, and six explicitly
unsupported UERANSIM/physical-radio coordinates. Gate 9 source-qualified all
21 valid coordinates against exact source SHA `e95673ddb42c0650081d64fa9f5770e36cfafcba` in GitHub Actions
run https://github.com/nayreed/SynthRAN/actions/runs/36941478056. The six UERANSIM/physical-radio coordinates remain unsupported
and are exercised as expected pre-mutation rejection cells.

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
identity and required claims before accepting evidence. The Gate 9 promotion
therefore makes no new live-support claim: controller, SOP software-radio, and
R2Lab physical qualification remain later protected gates.

Scenario validation consults the matrix before reservation-policy resolution,
profile loading or inventory generation. Unsupported and deferred rows fail
closed. In particular, UERANSIM cannot operate an N300/N320 radio. A
`source-qualified` row has passed the deterministic GitHub source/render
boundary only. It must not be presented as controller-qualified,
software-qualified, physically qualified, or live-supported until the
corresponding protected evidence is recorded.
