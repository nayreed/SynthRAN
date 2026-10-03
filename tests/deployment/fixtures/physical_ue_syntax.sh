#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
set -euo pipefail
fixture="$RUNNER_TEMP/r2lab-ue-contract"
mkdir -p "$fixture"
cat >"$fixture/inventory.yml" <<'YAML'
all:
  children:
    faraday:
      hosts:
        faraday-ci:
          ansible_connection: local
    qhats:
      hosts:
        qhat01:
          ansible_connection: local
          mode: mbim
          interface: wwan0
          mbim_session: 0
    qfits:
      hosts: {}
    physical_ues:
      children:
        qhats: {}
        qfits: {}
YAML
ansible-playbook -i "$fixture/inventory.yml" deployment/playbooks/provision_r2lab.yml --syntax-check
ansible-playbook -i "$fixture/inventory.yml" deployment/playbooks/connect_ues.yml --syntax-check
