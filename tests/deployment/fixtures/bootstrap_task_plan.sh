#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
ansible-playbook \
  -i "$SYNTHRAN_BOOTSTRAP_FIXTURE/inventory.yml" \
  -e @deployment/group_vars/all/all.yml \
  -e @"$SYNTHRAN_BOOTSTRAP_FIXTURE/vars.yml" \
  deployment/playbooks/bootstrap_nodes.yml \
  --list-tasks >"$RUNNER_TEMP/bootstrap-tasks.txt"
grep -F "setup/k8s/cluster_create" deployment/playbooks/bootstrap_nodes.yml
grep -F "Verify preserved Kubernetes control plane is reachable" "$RUNNER_TEMP/bootstrap-tasks.txt"
grep -F "Verify preserved CNI DHCP binary exists" "$RUNNER_TEMP/bootstrap-tasks.txt"
grep -F "Write shareable bootstrap evidence" "$RUNNER_TEMP/bootstrap-tasks.txt"
