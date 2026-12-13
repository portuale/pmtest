#!/bin/bash
# Stub-level test of the VM_BACKEND=qemu seam (no guest is started):
#   bash differential-test-bed/vm/test-vm-qemu.sh
# Stubs for qemu-system-x86_64, virt-install, virsh, ssh and scp go first
# on PATH and log their argv; the assertions read those logs.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
T=$(mktemp -d "${TMPDIR:-/tmp}/vmqemu.XXXXXX")
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/work"
for p in qemu-system-x86_64 virt-install virsh ssh scp; do
  printf '#!/bin/sh\necho "%s $*" >> "$STUB_LOG"\nexit 0\n' "$p" > "$T/bin/$p"
  chmod +x "$T/bin/$p"
done
export STUB_LOG="$T/stub.log" PATH="$T/bin:$PATH" VM_WORK="$T/work"
export VM_SSH_PUBKEY="$T/key.pub" VM_OVMF_VARS="$T/vars.qcow2"
: > "$T/vars.qcow2"
: > "$STUB_LOG"
fails=0
check() {  # <description> <command...>
  local what=$1
  shift
  if "$@"; then echo "PASS: $what"; else echo "FAIL: $what"; fails=$((fails + 1)); fi
}
logged() { grep -qF -- "$1" "$STUB_LOG"; }

# --- default backend: libvirt, unchanged ---
(
  unset VM_BACKEND
  . "$HERE/vm-common.sh"
  vm_define d1 disk.qcow2 seed.iso
) > /dev/null 2>&1
check "libvirt default calls virt-install" logged "virt-install --connect qemu:///system --name d1"
check "libvirt default starts no qemu" bash -c '! grep -q "^qemu-system" "$STUB_LOG"'
(
  unset VM_BACKEND
  . "$HERE/vm-common.sh"
  ssh_opts
) > "$T/opts-libvirt.txt" 2>&1
check "libvirt default ssh_opts has no Port" bash -c '! grep -q Port "$1"' _ "$T/opts-libvirt.txt"
(
  unset VM_BACKEND
  export VM_EXTRA_DRIVES=x.qcow2
  . "$HERE/vm-common.sh"
  vm_define d2 disk.qcow2
) > /dev/null 2>&1
check "libvirt with VM_EXTRA_DRIVES fails loud" test $? -ne 0

# --- qemu backend ---
: > "$STUB_LOG"
export VM_BACKEND=qemu VM_EXTRA_DRIVES="$T/extra.qcow2"
# shellcheck source=vm-common.sh
. "$HERE/vm-common.sh" 2> /dev/null || { echo "FAIL: vm-common.sh does not load"; exit 1; }
type vm_qemu_define > /dev/null 2>&1 || { echo "FAIL: no qemu backend (vm_qemu_define missing)"; exit 1; }
vm_define t1 "$T/disk.qcow2" "$T/seed.iso" > /dev/null 2>&1
port=$(cat "$VM_WORK/t1.port" 2> /dev/null || true)
check "qemu: a port file was written" test -n "$port"
check "qemu: -enable-kvm" logged " -enable-kvm "
check "qemu: -daemonize" logged " -daemonize"
check "qemu: -pidfile in VM_WORK" logged "-pidfile $VM_WORK/t1.pid"
check "qemu: hostfwd to the port" logged "hostfwd=tcp:127.0.0.1:$port-:22"
check "qemu: OVMF code read-only" logged "if=pflash,format=qcow2,readonly=on,file=/usr/share/edk2/OvmfX64/OVMF_CODE_4M.qcow2"
check "qemu: per-guest copy of OVMF vars" bash -c 'grep -qF "if=pflash,format=qcow2,file=$VM_WORK/t1-vars.qcow2" "$STUB_LOG" && test -f "$VM_WORK/t1-vars.qcow2"'
check "qemu: the overlay" logged "file=$T/disk.qcow2,if=virtio,format=qcow2"
check "qemu: the seed cdrom" logged "file=$T/seed.iso,media=cdrom,readonly=on"
check "qemu: the extra drive" logged "file=$T/extra.qcow2,if=virtio,format=qcow2"
check "qemu: no virt-install" bash -c '! grep -q "^virt-install" "$STUB_LOG"'
check "qemu: vm_ip is loopback" test "$(vm_ip t1)" = 127.0.0.1
check "qemu: ssh_opts carries Port" grep -qx "Port=$port" <<< "$(ssh_opts)"

# ssh and scp helpers must honour the port (scp takes -o Port= too).
: > "$STUB_LOG"
. "$HERE/vm-lib.sh"
PM_EMERGE=$T/portuale-bed
: > "$PM_EMERGE"
TEST_DIR=$T
unset VM_SSH_PORT
vm_ssh 127.0.0.1 true
vm_push_pm 127.0.0.1
vm_push 127.0.0.1 "$T/disk.qcow2" /dst
vm_pull 127.0.0.1 /src "$T/pulled"
vm_pull_prefix 127.0.0.1 /src/x "$T/pulled"
nssh=$(grep -c '^ssh ' "$STUB_LOG")
nscp=$(grep -c '^scp ' "$STUB_LOG")
nport=$(grep -cE "^(ssh|scp) .*-o Port=$port( |$)" "$STUB_LOG")
check "qemu: every ssh/scp call has -o Port= ($nport of $((nssh + nscp)))" \
  test "$nport" -eq $((nssh + nscp)) -a "$nscp" -ge 4

# --- teardown: by pid file, not ps ---
sleep 300 &
spid=$!
echo "$spid" > "$VM_WORK/t1.pid"
: > "$T/disk.qcow2"
vm_down t1 "$T/disk.qcow2" > /dev/null 2>&1
wait "$spid" 2> /dev/null || true
check "qemu: vm_down stopped the pid-file process" test ! -d "/proc/$spid"
check "qemu: vm_down removed overlay, vars, pid, port" bash -c '! ls "$VM_WORK"/t1* "$1" "$VM_WORK"/qemu-current.port 2> /dev/null | grep -q .' _ "$T/disk.qcow2"

[ "$fails" = 0 ] && echo "ALL PASS" || echo "$fails FAILED"
exit $((fails > 0))
