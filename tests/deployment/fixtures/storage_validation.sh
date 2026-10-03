#!/usr/bin/env bash
# Local fixture execution owned by the deployment pytest suite.
set -euo pipefail
set -euo pipefail
image="$RUNNER_TEMP/synthran-storage.img"
mount_dir="$RUNNER_TEMP/synthran-storage-mounted"
truncate -s 96M "$image"
loop_dev="$(sudo losetup --find --show "$image")"
mkdir -p "$mount_dir"
cleanup() {
  mountpoint -q "$mount_dir" && sudo umount "$mount_dir" || true
  sudo losetup -d "$loop_dev" 2>/dev/null || true
}
trap cleanup EXIT
sudo mkfs.ext4 -q -F "$loop_dev"
storage="$(basename "$loop_dev")"
python_bin="$(command -v python)"
cat >"$RUNNER_TEMP/storage-inventory.yml" <<YAML
all:
  children:
    sopnodes:
      hosts:
        storage-ci:
          ansible_connection: local
          ansible_python_interpreter: $python_bin
          storage: $storage
YAML

ansible-playbook \
  -i "$RUNNER_TEMP/storage-inventory.yml" \
  -e synthran_host_preparation=fresh \
  deployment/playbooks/provision_nodes.yml \
  | tee "$RUNNER_TEMP/storage-unmounted.log"
grep -F "source=inventory" "$RUNNER_TEMP/storage-unmounted.log"
grep -F "state=unmounted:ext4" "$RUNNER_TEMP/storage-unmounted.log"

sudo mount "$loop_dev" "$mount_dir"
ansible-playbook \
  -i "$RUNNER_TEMP/storage-inventory.yml" \
  -e synthran_host_preparation=fresh \
  deployment/playbooks/provision_nodes.yml \
  | tee "$RUNNER_TEMP/storage-mounted.log"
grep -F "source=inventory" "$RUNNER_TEMP/storage-mounted.log"
grep -F "state=mounted:ext4:" "$RUNNER_TEMP/storage-mounted.log"
