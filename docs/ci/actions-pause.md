# Temporary controller-only Actions policy

Owner decision: 4 October 2026, tracked in issue #112.

Only the manual Controller qualification launcher remains directly runnable from
the updated main branch. Both jobs in that path require the self-hosted Linux x64
runner labelled `duckburg-controller`. The shared qualification workflow admits
only the controller layer while this pause is in effect.

CI, CodeQL, Security, Release, RFSIM integration and R2Lab physical qualification
have no push, pull-request, schedule or manual-dispatch triggers in this revision.
They retain a workflow-call entry point for valid workflow syntax, but every job
is guarded false. No new successful CI run is created merely by skipping tests.
Their existing definitions and all historical results remain in Git history.

## Evidence and limits

The controller still requires successful full CI for its exact target source SHA.
The pause does not waive this requirement. Source
`54555e921756b6460cfad7384ebfedc788afd318` has full CI run `37212540677` and
controller run `37214635874`. The pause commit itself is not full-CI qualified.
Do not treat it or another new source as qualified without the required evidence.
The controller can continue to target an already eligible SHA.

This is a source-level pause on the updated main branch, not GitHub's repository
workflow-disable setting. Already queued/in-progress runs, old workflow revisions,
old branch dispatches and workflows restored by a later commit are not retroactively
changed. Inspect and cancel old unwanted runs through GitHub's Actions controls.
Do not launch live campaigns during the owner's hold.

Controller qualification is manual and does not reserve or deploy a testbed.
Its existing source checks, private-main guard, exact-SHA checks and evidence
requirements are retained.

## Resume

Revert the commit titled `ci: pause non-controller Actions temporarily`, preserving
any unrelated later edits, after the owner settles the execution policy. This
restores the original triggers, job conditions and runner-selection policy.
Do not enable ordinary CI or live qualification simply to work around a pending
gate. Decide the future source-authority policy explicitly in #163.
