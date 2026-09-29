# Contributing to SynthRAN

Develop against current `main`. Preserve modeled Ambient-IoT behavior and keep
reader identity, cellular UE identity, execution host and session identity distinct.
The forward architecture is owned by issues #111, #112, #113 and #123.

Deployments own resource reservation, host preparation, network lifecycle and
accepted-testbed authority. Reader services consume that authority, re-observe
current runtime state and configure only exact selected application paths. A
planned path or local socket bind is never sufficient delivery proof.

Changes to routing or cleanup must reject foreign/ambiguous ownership. Preserve
partial evidence and acquisition journals on failure. Never flush an unowned
routing table, replace somebody else's route, or delete resources by a guessed
name. No private credentials, kubeconfigs, subscriber secrets or live captures
belong in Git.

Run applicable validation from the repository root:

```bash
python -m pip install -e '.[model,deployment]'
python -m unittest discover -s tests -v
python tools/check_retirement.py
python -m compileall -q synthran tools tests
bash -n deploy.sh
bash -n teardown.sh
git diff --check
```

Deployment contract workflows remain authoritative for their selected backend.
Use real test modules for model and reader-service semantics. Keep source/render
contracts where they cover Ansible execution boundaries, and perform protected
live qualification for changes that require real UE/core hardware or namespaces.
Offline tests must not be described as live RF or user-plane acceptance.

See [reader service execution](docs/reader-services.md) for the current service
adapter's qualification and recovery boundaries.
