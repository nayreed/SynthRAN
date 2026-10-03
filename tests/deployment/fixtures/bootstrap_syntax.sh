#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
for playbook in provision_nodes.yml preflight_nodes.yml bootstrap_classify.yml bootstrap_nodes.yml; do
  ansible-playbook \
    -i "$SYNTHRAN_BOOTSTRAP_FIXTURE/inventory.yml" \
    -e @deployment/group_vars/all/all.yml \
    -e @"$SYNTHRAN_BOOTSTRAP_FIXTURE/vars.yml" \
    "deployment/playbooks/$playbook" \
    --syntax-check
done
