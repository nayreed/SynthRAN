#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
fixture="$RUNNER_TEMP/srsran-ansible"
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
core: oai
ran: srsRAN
platform: r2lab
rru: n320
core_node_name: core-ci
ran_node_name: ran-ci
broker_node_name: core-ci
bridge_enabled: true
network_profile: default
network_profile_file: $GITHUB_WORKSPACE/deployment/group_vars/all/network_profile_default.yaml
synthran_ue_map: []
ue_count: 0
synthran_topology:
  contract_version: 1
  n3network_name: oai-5g-basic-n3
  namespace: oai
  network:
    n2:
      amf_ip: 192.168.3.201
      amf_port: 38412
      gnb_bind_ip: 192.168.3.203
    n3:
      gnb_ip: 192.168.3.203
      ue_ips: [192.168.3.210]
  transport:
    workload_interfaces:
      ran:
        n2: n3br
        n3: n3br
YAML
ansible-playbook \
  -i "$fixture/inventory.yml" \
  -e @deployment/group_vars/all/all.yml \
  -e @"$fixture/vars.yml" \
  deployment/playbooks/network.yml \
  --syntax-check
