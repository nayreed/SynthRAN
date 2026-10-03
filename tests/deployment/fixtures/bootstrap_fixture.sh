#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
fixture="$RUNNER_TEMP/synthran-bootstrap"
private="$fixture/private"
mkdir -p "$private"
cat >"$fixture/scenario.yml" <<'YAML'
deployment:
  reservation:
    host_preparation: fresh
YAML
cat >"$fixture/scenario-preserve.yml" <<'YAML'
deployment:
  reservation:
    host_preparation: preserve
YAML
cat >"$fixture/inventory.yml" <<'YAML'
all:
  children:
    core_node:
      hosts:
        core-ci:
          ansible_connection: local
          ip: 127.0.0.1
          storage: loop0
    ran_node:
      hosts:
        ran-ci:
          ansible_connection: local
          ip: 127.0.0.1
          storage: loop0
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
scenario_file: $fixture/scenario.yml
synthran_private_dir: $private
run_dir: $fixture/result
core: open5gs
ran: srsRAN
platform: rfsim
rru: rfsim
core_node_name: core-ci
ran_node_name: ran-ci
broker_node_name: core-ci
bridge_enabled: true
cpu_low_latency: false
YAML
mkdir -p "$fixture/result"
