#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
cat > "$RUNNER_TEMP/physical-verifier-syntax.yml" <<EOF
---
- name: Parse the physical R2Lab UE verifier
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Import the physical R2Lab UE verifier tasks
      ansible.builtin.import_tasks: "$GITHUB_WORKSPACE/deployment/roles/synthran/r2lab_ue_verify/tasks/main.yml"
EOF
ansible-playbook -i localhost, --syntax-check "$RUNNER_TEMP/physical-verifier-syntax.yml"
