# Maximizing GitHub-hosted validation

Research date: 2026-10-01. Execution plan for issue #123; recommendations below
are design decisions, not results from deployments that have not run.

## Conclusion and qualification boundary

GitHub-hosted CI should own all deterministic platform behavior, every declared
matrix row's source/render contract, package installation, and disposable local
integration where its actual prerequisites can be demonstrated. It can run real
processes and Kubernetes APIs. Therefore “GitHub cannot run live Kubernetes” is
too broad: it cannot prove the state of **our SOP Kubernetes or R2Lab hardware**.
A successful local cluster run must be recorded as hosted-integration evidence,
not promoted to SOP software-qualified or physical-qualified status.

The first measurable improvement is recovering existing coverage: the baseline
has 147 workflow steps, and two workflows are absent from ordinary main-targeted
PR execution due to trigger filters. More runners cannot compensate for missing
triggers or source contracts embedded in untracked orchestration.

## Runner choice and scheduling

GitHub documents standard public Linux VM runners with 4 CPUs, 16 GB RAM and
14 GB SSD, with passwordless sudo. Standard public-repository usage is free;
artifact storage and account concurrency still need budgeting. Use an explicit
Ubuntu image label, not `ubuntu-latest`, and retain the actual runner image and
kernel identity in diagnostics. An image label alone is not an immutable OS pin.
Avoid `ubuntu-slim` for deployment contracts: it is an unprivileged container and
is unsuitable for mount, Docker-in-Docker or kernel-dependent fixtures. [1]

Use Quality as the cheap prerequisite, then run Python, platform, deployment and
package blocks in parallel. Apply cancellation only to superseded source CI,
not blindly to live deployment jobs that own cleanup. Select all deployment
cells from one validated canonical matrix. Set `fail-fast: false` to report each
cell's defect and cap matrix parallelism to avoid starving ordinary checks.
Do not multiply Helm/render work across Python versions. Prefer one authoritative
minimum-Python suite plus cheaper compatibility jobs for versions proven usable.

GitHub's documented matrix ceiling is 256 jobs; standard hosted jobs have a
six-hour ceiling and account concurrency varies by plan. Our intended matrix
fits comfortably, but jobs should have much shorter explicit timeouts. Keep
artifacts small and retain failing renders, logs and manifests rather than entire
working trees or images. [2]

## Work allocation

| Work | GitHub-hosted implementation | Evidence limit |
| --- | --- | --- |
| Python/model/platform behavior | Seeded tests, tamper/failure injection, CLI subprocesses, coverage | Source behavior only |
| Scenario and UE selection | Enumerate core/RAN/platform/radio rows; vary DNN, slice, session, host layout; reject invalid input before adapters execute | Resolution, not attach |
| Deployment rendering | Run production adapters against pinned reference/chart sources; inspect generated identities, endpoints, resources and ownership | Rendered objects, not cluster state |
| Ansible | Syntax, task plans, localhost execution with deterministic external-command fixtures | Actual task execution with simulated external responses |
| Package | Build wheel/sdist, metadata check, clean non-editable install outside repository, CLI and bundled-data checks | Installability |
| Kubernetes contracts | Disposable kind cluster, API validation, selected labels/UID ownership, readiness transitions and cleanup fixtures | Local Kubernetes only |
| Networking contracts | Disposable namespaces, real sockets, routes and source-bound MQTT; capture exact acquired-resource cleanup | Linux transport behavior, not a 5G session |
| Open5GS + UERANSIM | Candidate bounded integration job after SCTP/TUN/resources/images/subscriber configuration are pinned and tested | Exact local stack only |
| OAI/srsRAN software radio | Evaluate each pinned stack separately for CPU, memory, radio backend and image accessibility; no blanket support claim | Tested local row only |
| free5GC user plane | Source/render now; hosted integration only after runner-kernel/gtp5g compatibility is demonstrated | Kernel-dependent local row only |
| Duckburg | Runtime, credentials, provider access and non-mutating execution plan | Controller-specific facts |
| SOP and R2Lab | Protected exact-SHA jobs with real acceptance and selected cleanup | Required site/hardware qualification |

## Disposable integration feasibility

kind provides disposable Kubernetes nodes as containers, pinned node images,
explicit kubeconfigs, cluster readiness waits, image loading, log export and
cluster deletion. Use a unique per-run name and kubeconfig. Export logs before
cleanup and execute cleanup even on failure. This can exercise API admission and
resource ownership realistically without provisioning SOP nodes. It does not
supply Multus, OVS, host kernel modules or our physical topology automatically.
Those capabilities need explicit bounded fixtures. [3]

Open5GS documents its own build/test path, MongoDB dependency and TUN/network
configuration. Reuse tests and version-pinned deployment inputs where applicable;
do not introduce an unrelated demonstration deployment and call it SynthRAN
qualification. [4] UERANSIM documents distinct gNB/UE configuration, SCTP N2 and
UDP N3/radio-link communication. A useful integration acceptance must check
registration/PDU, the assigned UE TUN address, and a source-bound application
receipt; process startup or a successful ping over the runner's default route
is insufficient. [5]

free5GC's UPF uses the gtp5g kernel module. Its project explicitly warns that
kernel versions matter. Installing a container image does not install a compatible
host module. The Ubuntu runner kernel is not fixed by pinning a Docker image;
record kernel/header/module versions and fail prerequisites clearly. Do not
silently replace the UPF to make a row green, because that changes the row being
qualified. [6]

Add disposable integration only after deterministic source gates are stable.
Measure peak memory, disk, setup duration, execution duration and repeated-run
failure rate before making it required. Use short timeouts and retain failures.
An unavailable registry should be identified as dependency-resolution failure,
not mistaken for a semantic defect or hidden by unconditional retries.

## Orchestration and trust

The stable Required job must execute with `if: always()` and explicitly reject
any required predecessor result other than success. Merely running an aggregate
job does not make it fail when a dependency is skipped or cancelled. Avoid path
filters on the required workflow itself. Reusable workflows should own setup,
matrix and artifact handling; tests and versioned fixtures own assertions. [7]

PR jobs use read-only permissions and no infrastructure credentials. Cache only
reproducible dependencies with keys including OS, Python and lock/config hashes;
never cache private contexts, tokens or acquired-resource claims. Pin actions to
full commit SHAs and retain version comments. Protected live jobs accept only
reviewed exact source and isolated runner contexts. Environment approval alone
does not make arbitrary public-PR code safe on a persistent self-hosted runner;
GitHub specifically warns about that boundary. [8]

## Sequential implementation decisions

1. Gate 0 records actual failures and all coverage before any migration.
2. Gates 1–2 give every candidate a state and every check a destination.
3. Gates 3–4 establish the same pinned local commands and clean quality policy.
4. Gates 5–10 make source checks, per-row rendering and packaging observable.
5. Gate 11 removes a legacy workflow only after same-SHA replacement equivalence.
6. Gate 12 verifies real controller readiness without mutation; gates 13–14 retain
   mandatory SOP/R2Lab proof. Disposable hosted integration can reduce defects
   reaching those layers but cannot substitute for their site-specific evidence.
7. Security, OCI where justified, release provenance and branch protection follow
   their declared gates. No container is introduced merely to fill a checklist.

## Primary sources

[1] GitHub, [GitHub-hosted runners reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).

[2] GitHub, [Actions limits](https://docs.github.com/en/actions/reference/limits).

[3] Kubernetes SIG Testing, [kind quick start](https://kind.sigs.k8s.io/docs/user/quick-start/).

[4] Open5GS, [Building Open5GS from sources](https://open5gs.org/open5gs/docs/guide/02-building-open5gs-from-sources/).

[5] UERANSIM, [Configuration](https://github.com/aligungr/UERANSIM/wiki/Configuration) and [Usage](https://github.com/aligungr/UERANSIM/wiki/Usage).

[6] free5GC, [gtp5g source and supported kernels](https://github.com/free5gc/gtp5g) and [installation guide](https://free5gc.org/guide/3-install-free5gc/).

[7] GitHub, [Workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax).

[8] GitHub, [Secure use reference](https://docs.github.com/en/actions/reference/security/secure-use).
