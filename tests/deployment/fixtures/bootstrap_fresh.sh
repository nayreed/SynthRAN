#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
set -euo pipefail
sudo rm -f /usr/local/bin/yq
ansible-playbook \
  -i "$SYNTHRAN_BOOTSTRAP_FIXTURE/inventory.yml" \
  -e @deployment/group_vars/all/all.yml \
  -e @"$SYNTHRAN_BOOTSTRAP_FIXTURE/vars.yml" \
  deployment/playbooks/bootstrap_nodes.yml \
  --tags fresh_yq \
  | tee "$RUNNER_TEMP/bootstrap-fresh-yq.log"
test -x /usr/local/bin/yq
/usr/local/bin/yq --version
grep -F "Install the checksum-verified shared yq binary" "$RUNNER_TEMP/bootstrap-fresh-yq.log"
grep -F "Require the installed yq binary to match the pinned release" "$RUNNER_TEMP/bootstrap-fresh-yq.log"
