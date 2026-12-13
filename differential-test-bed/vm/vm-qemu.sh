#!/bin/bash
# Direct-QEMU backend for the VM test bed (VM_BACKEND=qemu).
# Source after vm-common.sh, which dispatches to these functions; don't
# execute. It exists for hosts where libvirt's QEMU cannot open /dev/kvm
# but the normal user can (plain `qemu-system-x86_64 -enable-kvm`).
#
# One guest per cell at a time: ssh reaches it through a user-mode NAT
# forward on 127.0.0.1:<port>, the port being in $VM_WORK/<name>.port
# (and copied to $VM_WORK/qemu-current.port, which ssh_opts reads when
# VM_SSH_PORT is not set, because vm_define usually runs inside a
# command substitution and cannot export anything to its caller).
# Liveness is the pid file written by `-pidfile`, never ps or pgrep.
#
# VM_EXTRA_DRIVES: space-separated qcow2 paths, each attached as one
# more virtio disk (vm_define fails loud under libvirt when it is set).

VM_OVMF_CODE=${VM_OVMF_CODE:-/usr/share/edk2/OvmfX64/OVMF_CODE_4M.qcow2}
VM_OVMF_VARS=${VM_OVMF_VARS:-/usr/share/edk2/OvmfX64/OVMF_VARS_4M.qcow2}

vm_qemu_free_port() {  # -> prints a free TCP port on 127.0.0.1
  python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])'
}

vm_qemu_define() {  # <name> <disk.qcow2> [seed.iso] -- start a daemonized guest
  local name=$1 disk=$2 seed=${3:-} port d
  local vars="$VM_WORK/$name-vars.qcow2"
  port=$(vm_qemu_free_port)
  cp -f "$VM_OVMF_VARS" "$vars"
  printf '%s\n' "$port" > "$VM_WORK/$name.port"
  printf '%s\n' "$port" > "$VM_WORK/qemu-current.port"
  export VM_SSH_PORT=$port
  local args=(-enable-kvm -machine q35 -cpu host -smp "$VM_VCPUS" -m "$VM_MEMORY_MB"
    -drive "if=pflash,format=qcow2,readonly=on,file=$VM_OVMF_CODE"
    -drive "if=pflash,format=qcow2,file=$vars"
    -drive "file=$disk,if=virtio,format=qcow2")
  [ -n "$seed" ] && args+=(-drive "file=$seed,media=cdrom,readonly=on")
  for d in ${VM_EXTRA_DRIVES:-}; do
    args+=(-drive "file=$d,if=virtio,format=qcow2")
  done
  args+=(-netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$port-:22"
    -device virtio-net-pci,netdev=n0
    -display none -serial "file:$VM_WORK/$name-console.log"
    -daemonize -pidfile "$VM_WORK/$name.pid")
  rm -f "$VM_WORK/$name.pid"
  qemu-system-x86_64 "${args[@]}"
}

vm_qemu_ip() {  # <name> -> 127.0.0.1 while the guest may be alive
  local name=$1 pid
  [ -f "$VM_WORK/$name.port" ] || { echo "!!! no port file for $name" >&2; return 0; }
  if [ -f "$VM_WORK/$name.pid" ]; then
    pid=$(cat "$VM_WORK/$name.pid")
    [ -d "/proc/$pid" ] || { echo "!!! qemu of $name is gone (see $VM_WORK/$name-console.log)" >&2; return 0; }
  fi
  echo 127.0.0.1
}

vm_qemu_down() {  # <name> [disk-to-delete] -- stop by pid file, drop the files
  local name=$1 disk=${2:-} pid i
  if [ -f "$VM_WORK/$name.pid" ]; then
    pid=$(cat "$VM_WORK/$name.pid")
    if [ -d "/proc/$pid" ]; then
      kill "$pid" 2>/dev/null || true
      for ((i = 0; i < 30; i++)); do
        [ -d "/proc/$pid" ] || break
        sleep 1
      done
      [ -d "/proc/$pid" ] && { kill -KILL "$pid" 2>/dev/null || true; sleep 1; }
    fi
  fi
  [ -n "$disk" ] && rm -f "$disk"
  if [ -f "$VM_WORK/qemu-current.port" ] \
    && [ "$(cat "$VM_WORK/qemu-current.port")" = "$(cat "$VM_WORK/$name.port" 2>/dev/null)" ]; then
    rm -f "$VM_WORK/qemu-current.port"
  fi
  rm -f "$VM_WORK/$name-vars.qcow2" "$VM_WORK/$name-seed.iso" \
    "$VM_WORK/$name.pid" "$VM_WORK/$name.port"
}
