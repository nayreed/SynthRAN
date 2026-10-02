#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
fixture="$RUNNER_TEMP/core-ansible"
mkdir -p "$fixture/private" "$fixture/result"
cat >"$fixture/inventory.yml" <<'YAML'
all:
  children:
    core_node:
      hosts:
        core-ci:
          ansible_connection: local
          ansible_python_interpreter: /usr/bin/python3
    ran_node:
      hosts:
        ran-ci:
          ansible_connection: local
          ansible_python_interpreter: /usr/bin/python3
    broker_node:
      hosts:
        core-ci: {}
    sopnodes:
      children:
        core_node: {}
        ran_node: {}
    k8s_workers:
      children:
        ran_node: {}
YAML
cat >"$fixture/vars.yml" <<YAML
synthran_root: $GITHUB_WORKSPACE
synthran_private_dir: $fixture/private
run_dir: $fixture/result
core: open5gs
ran: srsRAN
platform: r2lab
rru: n320
core_node_name: core-ci
ran_node_name: ran-ci
broker_node_name: core-ci
bridge_enabled: true
synthran_host_preparation: fresh
network_profile: default
network_profile_file: $GITHUB_WORKSPACE/deployment/group_vars/all/network_profile_default.yaml
synthran_ue_map: []
ue_count: 0
synthran_topology:
  contract_version: 1
  namespace: open5gs
  network:
    n3:
      route_cidr: 192.168.3.0/24
  transport:
    bridges:
      core: [n2br, n3br, n4br]
    endpoints:
      amf_ngap_ip: 10.10.3.200
YAML
ansible-playbook \
  -i "$fixture/inventory.yml" \
  -e @deployment/group_vars/all/all.yml \
  -e @"$fixture/vars.yml" \
  deployment/playbooks/network.yml \
  --syntax-check
