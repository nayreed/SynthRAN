#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
set -euo pipefail
fixture="$SYNTHRAN_BOOTSTRAP_FIXTURE"
fakebin="$RUNNER_TEMP/synthran-preserve-fakebin"
backup="$RUNNER_TEMP/synthran-preserve-backup"
mkdir -p "$fakebin" "$backup"

cleanup() {
  sudo rm -f /opt/cni/bin/dhcp
  sudo rm -f /usr/local/bin/systemctl /usr/local/bin/kubectl /usr/local/bin/findmnt
  for command in systemctl kubectl findmnt; do
    if [ -e "$backup/$command" ]; then
      sudo cp -a "$backup/$command" "/usr/local/bin/$command"
    fi
  done
}
trap cleanup EXIT

for command in systemctl kubectl findmnt; do
  if [ -e "/usr/local/bin/$command" ]; then
    sudo cp -a "/usr/local/bin/$command" "$backup/$command"
  fi
done

cat >"$fakebin/systemctl" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
if [ "${1:-}" = "is-active" ]; then
  case "${2:-}" in
    containerd|kubelet|cni-dhcp.service)
      echo active
      exit 0
      ;;
  esac
fi
echo "unexpected systemctl invocation: $*" >&2
exit 64
SH

cat >"$fakebin/findmnt" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
case "$*" in
  *"/var/lib/containerd"*)
    echo "/dev/loop0 ext4 /var/lib/containerd"
    exit 0
    ;;
esac
echo "unexpected findmnt invocation: $*" >&2
exit 64
SH

cat >"$fakebin/kubectl" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
case "$*" in
  *"get --raw=/readyz"*)
    echo ok
    ;;
  *"get node ran-ci -o name"*)
    echo node/ran-ci
    ;;
  *"get crd network-attachment-definitions.k8s.cni.cncf.io -o name"*)
    echo customresourcedefinition.apiextensions.k8s.io/network-attachment-definitions.k8s.cni.cncf.io
    ;;
  *"get nodes -o json"*)
    printf '%s\n' '{"apiVersion":"v1","items":[{"metadata":{"name":"core-ci"}},{"metadata":{"name":"ran-ci"}}]}'
    ;;
  *)
    echo "unexpected kubectl invocation: $*" >&2
    exit 64
    ;;
esac
SH

chmod 0755 "$fakebin/systemctl" "$fakebin/findmnt" "$fakebin/kubectl"
sudo install -m 0755 "$fakebin/systemctl" /usr/local/bin/systemctl
sudo install -m 0755 "$fakebin/findmnt" /usr/local/bin/findmnt
sudo install -m 0755 "$fakebin/kubectl" /usr/local/bin/kubectl
sudo install -d -m 0755 /opt/cni/bin
printf '#!/bin/sh\nexit 0\n' | sudo tee /opt/cni/bin/dhcp >/dev/null
sudo chmod 0755 /opt/cni/bin/dhcp

sudo rm -f /usr/local/bin/yq
test ! -e /usr/local/bin/yq

ansible-playbook \
  -i "$fixture/inventory.yml" \
  -e @deployment/group_vars/all/all.yml \
  -e @"$fixture/vars.yml" \
  -e "scenario_file=$fixture/scenario-preserve.yml" \
  deployment/playbooks/bootstrap_nodes.yml \
  | tee "$RUNNER_TEMP/bootstrap-preserve.log"

test ! -e /usr/local/bin/yq
grep -F "Verify preserved containerd is active" "$RUNNER_TEMP/bootstrap-preserve.log"
grep -F "Verify preserved kubelet is active" "$RUNNER_TEMP/bootstrap-preserve.log"
grep -F "Verify preserved CNI DHCP daemon is active" "$RUNNER_TEMP/bootstrap-preserve.log"
grep -F "Verify preserved Kubernetes control plane is reachable" "$RUNNER_TEMP/bootstrap-preserve.log"
grep -F "Verify preserved NetworkAttachmentDefinition API" "$RUNNER_TEMP/bootstrap-preserve.log"
grep -F '"host_preparation": "preserve"' "$fixture/result/bootstrap-evidence.json"
