#!/bin/bash
# L6 -- sestante `catalyst` with a real seed, in one throwaway VM.
#
# Boots ONE guest on the golden image (VM_BACKEND=qemu by default: direct
# QEMU as the normal user), gives it an 80 GiB scratch disk as catalyst's
# storedir, a stage3 amd64 openrc seed (fetched on the host, gpg-verified,
# cached), catalyst 4.2.0's arch/*.toml (test input only), a repository
# snapshot and frozen copies of `portuale` and `sestante`; then for
# stage1 and stage3 in turn (releng's path; stage2 on request) runs
#     sestante catalyst -f stageN.spec --run --builder-dir <dir>
#     sestante catalyst -f stageN.spec --finish
# (each stage is the next one's seed), pulls tarballs, CONTENTS.gz, DIGESTS
# and logs, and grades. A failing stage is the cell's result, not a script
# error. Hours long and tens of GB: start it through
# LLM/tools/scope/scoperun.sh and check `LLM/tools/check-work-space.sh` first.
#
#   differential-test-bed/run/l6-catalyst-stages-vm.sh            the cell
#   differential-test-bed/run/l6-catalyst-stages-vm.sh --selftest grading half only, no VM
#   differential-test-bed/run/l6-catalyst-stages-vm.sh --fetch-seed  host half of the seed only
#
# Env (every path comes from here):
#   VM_WORK            host dir with golden.qcow2 (default vm/work of this tree)
#   VM_BACKEND         qemu (default here) | libvirt
#   CELL_BIN_SRC       dir holding `portuale` and `sestante` (default ../portuale/target/release)
#   CELL_FROZEN        where they are copied to first (default /var/tmp/bedbin-l6)
#   CELL_CACHE         host cache: seed, key check, arch files (default $LOGS_DIR/_l6-cache)
#   CELL_SEED_BASE     default https://distfiles.gentoo.org/releases/amd64/autobuilds
#   CELL_GPG_KEY       default /usr/share/openpgp-keys/gentoo-release.asc
#   CELL_EXTRA_DISTFILES   a directory whose files are copied to the guest's distfiles (none by default)
#   CELL_CATALYST_TARBALL  default /.gentoo/cache/distfiles/catalyst-4.2.0.tar.bz2
#   CELL_PORTAGE_CONFDIR  releng's releases/portage/stages (default 3rdparty/gentoo/proj/releng/... of the portuale checkout)
#   CELL_SCRATCH_GB    scratch disk size (default 80)
#   CELL_STAGES        stages to run (default "1 3"; "1 2 3" also runs stage2 and its bootstrap.sh)
#   CELL_PRESEED_BUILDS  a directory of earlier stageN-amd64-cell.tar.xz copied to the guest's builds/default (use with CELL_STAGES=3)
#   CELL_SKIP_RUN      1: do not build; grade the stage tarballs that CELL_PRESEED_BUILDS holds
#   CELL_STEP_TIMEOUT  seconds per guest step (default 28800)
#
# Output: $LOGS_DIR/l6-cat-<ts>/ (results.txt, step logs, builds/), link l6-cat-latest.
# Exit: 0 every item PASS, 1 any FAIL, 2 setup error.

set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SELF=$HERE/$(basename "${BASH_SOURCE[0]}")

# ---------------------------------------------------------------------------
# Grading half: pure, takes a directory; also runs inside the guest.
# ---------------------------------------------------------------------------

# builders `install_builder` puts into /usr/local/bin of the chroot
BUILDER_NAMES=(portuale sestante emerge portageq etc-update env-update)

grade_tree() {  # <unpacked stage3 dir> -- one PASS:/FAIL: line per item; rc 1 on any FAIL
  local d=$1 bad=0 n found=()
  if [ -e "$d/bin/bash" ] || [ -L "$d/bin/bash" ]; then
    echo "PASS: stage3 has /bin/bash"
  else
    echo "FAIL: stage3 has no /bin/bash"
    bad=1
  fi
  if [ -d "$d/var/db/pkg" ] && [ -n "$(ls -A "$d/var/db/pkg" 2> /dev/null)" ]; then
    echo "PASS: stage3 has a VDB (/var/db/pkg)"
  else
    echo "FAIL: stage3 has no VDB (/var/db/pkg empty or missing)"
    bad=1
  fi
  for n in "${BUILDER_NAMES[@]}"; do
    if [ -e "$d/usr/local/bin/$n" ] || [ -L "$d/usr/local/bin/$n" ]; then
      found+=("$n")
    fi
  done
  if [ "${#found[@]}" = 0 ]; then
    echo "PASS: no builder left in stage3 /usr/local/bin"
  else
    echo "FAIL: builder left in stage3 /usr/local/bin: ${found[*]}"
    bad=1
  fi
  # Execution checks need root and a real chroot: the guest passes GRADE_EXEC=1.
  if [ "${GRADE_EXEC:-0}" = 1 ]; then
    # Portage refuses to start without a sane /dev and /proc. The binds are
    # slaves, so unmounting them cannot reach the guest's own /dev.
    mkdir -p "$d/dev" "$d/proc"
    mount --rbind /dev "$d/dev" && mount --make-rslave "$d/dev"
    mount -t proc proc "$d/proc"
    if chroot "$d" /usr/bin/emerge --version > /dev/null 2>&1; then
      echo "PASS: stage3 /usr/bin/emerge starts"
    else
      echo "FAIL: stage3 /usr/bin/emerge does not start"
      bad=1
    fi
    umount -l "$d/proc" 2> /dev/null
    umount -R -l "$d/dev" 2> /dev/null
    if [ -x "${GRADE_BUILDER_DIR:-/nonexistent}/portuale" ]; then
      mkdir -p "$d/tmp/cell-bin"
      cp "$GRADE_BUILDER_DIR/portuale" "$d/tmp/cell-bin/portuale"
      ln -sf portuale "$d/tmp/cell-bin/emerge"
      if chroot "$d" /tmp/cell-bin/emerge --version > /dev/null 2>&1; then
        echo "PASS: our emerge starts against the stage3's glibc"
      else
        echo "FAIL: our emerge does not start against the stage3's glibc"
        bad=1
      fi
      rm -rf "${d:?}/tmp/cell-bin"
    fi
  fi
  return $bad
}

selftest() {
  local t good bad out rc=0
  t=$(mktemp -d)
  trap 'rm -rf "$t"' RETURN
  good=$t/good bad=$t/bad
  mkdir -p "$good/bin" "$good/var/db/pkg/sys-apps/x-1" "$good/usr/local/bin"
  : > "$good/bin/bash"
  mkdir -p "$bad/var/db/pkg/sys-apps/x-1" "$bad/usr/local/bin"
  out=$(grade_tree "$good") || rc=1
  printf '%s\n' "$out"
  if printf '%s\n' "$out" | grep -q '^FAIL'; then
    echo "SELFTEST-ERROR: the good tree has a FAIL"
    rc=1
  fi
  out=$(grade_tree "$bad" || true)
  printf '%s\n' "$out"
  printf '%s\n' "$out" | grep -qx 'FAIL: stage3 has no /bin/bash' \
    || { echo "SELFTEST-ERROR: the bad tree was not failed for /bin/bash"; rc=1; }
  # a builder left behind must fail too
  : > "$good/usr/local/bin/emerge"
  out=$(grade_tree "$good" || true)
  printf '%s\n' "$out" | grep -qx 'FAIL: builder left in stage3 /usr/local/bin: emerge' \
    || { echo "SELFTEST-ERROR: a left-behind builder was not failed"; rc=1; }
  [ "$rc" = 0 ] && echo "SELFTEST OK (good tree PASS, bad tree FAIL, as expected)"
  return $rc
}

case ${1:-} in
  --selftest) selftest; exit $? ;;
  --grade-tree)
    grade_tree "${2:?directory}"
    exit $?
    ;;
esac

# ---------------------------------------------------------------------------
# Host half
# ---------------------------------------------------------------------------
. "$HERE/lib.sh"
export VM_BACKEND=${VM_BACKEND:-qemu}
. "$HERE/../vm/vm-common.sh"
. "$HERE/../vm/vm-lib.sh"

CELL_BIN_SRC=${CELL_BIN_SRC:-$REPO_ROOT/../portuale/target/release}
CELL_PORTAGE_CONFDIR=${CELL_PORTAGE_CONFDIR:-$REPO_ROOT/../portuale/3rdparty/gentoo/proj/releng/releases/portage/stages}
CELL_FROZEN=${CELL_FROZEN:-/var/tmp/bedbin-l6}
CELL_CACHE=${CELL_CACHE:-$LOGS_DIR/_l6-cache}
CELL_SEED_BASE=${CELL_SEED_BASE:-https://distfiles.gentoo.org/releases/amd64/autobuilds}
CELL_GPG_KEY=${CELL_GPG_KEY:-/usr/share/openpgp-keys/gentoo-release.asc}
CELL_CATALYST_TARBALL=${CELL_CATALYST_TARBALL:-/.gentoo/cache/distfiles/catalyst-4.2.0.tar.bz2}
CELL_SCRATCH_GB=${CELL_SCRATCH_GB:-80}
CELL_STAGES=${CELL_STAGES:-1 3}
CELL_STEP_TIMEOUT=${CELL_STEP_TIMEOUT:-28800}
STORE=/mnt/store          # catalyst storedir inside the guest
GUEST_BIN=/opt/cell-bin   # frozen builder copies inside the guest
SEED_NAME=stage3-amd64-openrc

die() { echo "!!! $*" >&2; exit 2; }

# --- seed: fetch on the host, verify with the Gentoo releng key, cache ----
fetch_seed() {  # -> sets SEED_FILE (cached, sha256 checked)
  local home txt rel line want have
  command -v gpg > /dev/null || die "gpg is needed on the host"
  [ -r "$CELL_GPG_KEY" ] || die "no releng key at $CELL_GPG_KEY"
  mkdir -p "$CELL_CACHE"
  home=$(mktemp -d "$CELL_CACHE/gnupg.XXXXXX")
  chmod 700 "$home"
  gpg --homedir "$home" --batch --quiet --import "$CELL_GPG_KEY" 2> /dev/null \
    || { rm -rf "$home"; die "cannot import $CELL_GPG_KEY"; }
  txt=$CELL_CACHE/latest-stage3-amd64-openrc.txt
  curl -fsSL --retry 3 -o "$txt" "$CELL_SEED_BASE/latest-stage3-amd64-openrc.txt" \
    || { rm -rf "$home"; die "cannot fetch latest-stage3-amd64-openrc.txt"; }
  gpg --homedir "$home" --batch --verify "$txt" 2> /dev/null \
    || { rm -rf "$home"; die "bad signature on latest-stage3-amd64-openrc.txt"; }
  # the signature is good, so the text can be read: first non-comment line is "path size"
  rel=$(gpg --homedir "$home" --batch --decrypt "$txt" 2> /dev/null \
    | awk '/^[0-9]{8}T[0-9]{6}Z\/stage3-amd64-openrc-[^ ]*\.tar\.xz /{print $1; exit}')
  [ -n "$rel" ] || { rm -rf "$home"; die "no stage3 amd64 openrc line in $txt"; }
  SEED_FILE=$CELL_CACHE/$(basename "$rel")
  if [ ! -f "$SEED_FILE.sha256" ]; then
    curl -fsSL --retry 3 -o "$SEED_FILE.sha256.raw" "$CELL_SEED_BASE/$rel.sha256" \
      || { rm -rf "$home"; die "cannot fetch $rel.sha256"; }
    gpg --homedir "$home" --batch --verify "$SEED_FILE.sha256.raw" 2> /dev/null \
      || { rm -rf "$home"; die "bad signature on $rel.sha256"; }
    gpg --homedir "$home" --batch --decrypt "$SEED_FILE.sha256.raw" 2> /dev/null \
      | grep -E '^[0-9a-f]{64}  ' | head -n 1 > "$SEED_FILE.sha256"
    rm -f "$SEED_FILE.sha256.raw"
  fi
  rm -rf "$home"
  want=$(cut -d' ' -f1 "$SEED_FILE.sha256")
  [ -n "$want" ] || die "empty sha256 for $rel"
  have=""
  [ -f "$SEED_FILE" ] && have=$(sha256sum "$SEED_FILE" | cut -d' ' -f1)
  if [ "$have" != "$want" ]; then
    echo ">>> downloading $rel"
    curl -fSL --retry 3 -C - -o "$SEED_FILE" "$CELL_SEED_BASE/$rel" || die "cannot fetch $rel"
    have=$(sha256sum "$SEED_FILE" | cut -d' ' -f1)
    [ "$have" = "$want" ] || die "sha256 of $SEED_FILE is $have, signed list says $want"
  fi
  echo ">>> seed ok: $SEED_FILE ($want)"
}

catalyst_arch() {  # -> sets ARCH_DIR (arch/*.toml of catalyst 4.2.0, test input only)
  ARCH_DIR=$CELL_CACHE/catalyst-share/arch
  [ -f "$ARCH_DIR/amd64.toml" ] && return 0
  [ -f "$CELL_CATALYST_TARBALL" ] || die "no $CELL_CATALYST_TARBALL"
  mkdir -p "$CELL_CACHE/catalyst-share"
  tar -xjf "$CELL_CATALYST_TARBALL" -C "$CELL_CACHE/catalyst-share" --strip-components=1 \
    --wildcards 'catalyst-*/arch' || die "cannot unpack arch/ from $CELL_CATALYST_TARBALL"
  [ -f "$ARCH_DIR/amd64.toml" ] || die "no arch/amd64.toml in $CELL_CATALYST_TARBALL"
}

if [ "${1:-}" = --fetch-seed ]; then
  fetch_seed
  catalyst_arch
  echo ">>> arch files: $ARCH_DIR"
  exit 0
fi

# --- spec files -------------------------------------------------------------
uses_stage2() {
  case " $CELL_STAGES " in
    *" 2 "*) return 0 ;;
    *" 1 "*) return 1 ;;
    *) [ -f "${CELL_PRESEED_BUILDS:-}/stage2-amd64-cell.tar.xz" ] ;;
  esac
}

write_specs() {  # <dir> <treeish>
  local dir=$1 treeish=$2 prev
  mkdir -p "$dir"
  prev=seed/$SEED_NAME
  local n
  for n in 1 2 3; do
    cat > "$dir/stage$n.spec" <<EOF
target: stage$n
subarch: amd64
rel_type: default
profile: default/linux/amd64/23.0
snapshot_treeish: $treeish
source_subpath: $prev
version_stamp: cell
portage_confdir: /root/confdir
EOF
    prev=default/stage$n-amd64-cell
    # stage3 takes stage1, as in releng, unless this run builds stage2 or
    # reuses one an earlier run built
    if [ "$n" = 2 ] && ! uses_stage2; then prev=default/stage1-amd64-cell; fi
  done
}

write_conf() {  # <file>
  cat > "$1" <<EOF
storedir = "$STORE"
compression_mode = "xz"
options = []
digests = ["sha512", "sha256"]
repo_openpgp_key_path = ""
jobs = 4
EOF
}

# --- run ----------------------------------------------------------------
RUN=l6-cat-$(timestamp)
OUT=$LOGS_DIR/$RUN
RESULTS=$OUT/results.txt
mkdir -p "$OUT"
ln -sfn "$RUN" "$LOGS_DIR/l6-cat-latest"
: > "$RESULTS"
LABEL=porttest-l6-cat-$$
GUEST_IP=""
FAILS=0

record() {  # PASS|FAIL <text>
  echo "$1: $2" | tee -a "$RESULTS"
  [ "$1" = PASS ] || FAILS=$((FAILS + 1))
}

cleanup() {
  [ -n "$GUEST_IP" ] || return 0
  vm_down "$LABEL" "$VM_WORK/$LABEL.qcow2" > /dev/null 2>&1 || true
  rm -f "$VM_WORK/$LABEL-seed.iso" "$VM_WORK/$LABEL-scratch.qcow2"
}
trap cleanup EXIT

# One guest step: runs detached in the guest (a stage takes hours; an ssh
# session would not survive), polled with short ssh calls. Log and rc are
# pulled to $OUT/<name>.log. Returns the step's exit code.
guest_step() {  # <name> <script text> [timeout seconds]
  local name=$1 text=$2 waited=0 rc fails=0 tmo=${3:-$CELL_STEP_TIMEOUT}
  vm_ssh "$GUEST_IP" "mkdir -p /root/cell && cat > /root/cell/$name.sh && rm -f /root/cell/$name.rc" <<< "$text"
  vm_ssh "$GUEST_IP" "setsid nohup bash -c 'timeout $tmo bash /root/cell/$name.sh > /root/cell/$name.log 2>&1; echo \$? > /root/cell/$name.rc' > /dev/null 2>&1 < /dev/null &"
  echo ">>> step $name started"
  while :; do
    if rc=$(vm_ssh "$GUEST_IP" "cat /root/cell/$name.rc 2> /dev/null" 2> /dev/null) && [ -n "$rc" ]; then
      break
    fi
    if vm_ssh "$GUEST_IP" true 2> /dev/null; then fails=0; else fails=$((fails + 1)); fi
    if [ "$fails" -ge 20 ]; then
      echo "!!! guest unreachable during step $name (console: $VM_WORK/$LABEL-console.log)" >&2
      rc=255
      break
    fi
    sleep 30
    waited=$((waited + 30))
    [ $((waited % 600)) = 0 ] && echo ">>> step $name running, ${waited}s"
  done
  vm_ssh "$GUEST_IP" "cat /root/cell/$name.log" > "$OUT/$name.log" 2> /dev/null || true
  echo ">>> step $name rc=$rc"
  return "$rc"
}

# After a failed stage run: what the chroot's configuration says, and what the
# seed's own Portage and the installed builder each plan for one package that
# needs a USE default. Diagnostic only; its rc is not graded.
diag_chroot() {  # <stage number> <treeish>
  local n=$1 treeish=$2 text
  # the template is single-quoted: only the three @words are filled in here
  read -r -d '' text << 'EOF' || true
set -ux
c=@STORE@/tmp/default/stage@N@-amd64-cell
cat $c/etc/portage/make.conf
ls -lR $c/etc/portage | head -80
readlink $c/etc/portage/make.profile
modprobe squashfs loop || true
mkdir -p $c/var/db/repos/gentoo
mount -t squashfs -o loop,ro @STORE@/snapshots/gentoo-@TREEISH@.sqfs $c/var/db/repos/gentoo
mount --rbind /dev $c/dev
mount --make-rslave $c/dev
mount -t proc proc $c/proc
cp @GUEST_BIN@/portuale $c/tmp/portuale
for pm in "/usr/bin/emerge" "/tmp/portuale emerge"; do
  echo "== $pm"
  chroot $c env LC_ALL=C.UTF-8 $pm --info | grep -E '^(USE|ACCEPT_KEYWORDS|FEATURES)=' || true
  chroot $c env LC_ALL=C.UTF-8 $pm -pv --nodeps app-alternatives/bzip2 || true
  chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root $pm -pv --nodeps app-alternatives/bzip2 || true
done
# the package list of the failed emerge, planned by each side (cycles, USE)
args=$(sed -n 's#^catalyst: /usr/local/bin/emerge --quiet --jobs [0-9]* ##; s# failed: .*##p' /root/cell/stage@N@-run.log | tail -1)
# a stage1 run cut short by the step timeout: the second `emerge: step:` line is the package list
[ -n "$args" ] || args=$(sed -n 's#^emerge: step: ROOT=/tmp/stage1root --quiet --jobs [0-9]* ##p' /root/cell/stage@N@-run.log | tail -1)
[ -n "$args" ] || args='--implicit-system-deps=n --oneshot app-admin/eselect app-alternatives/awk app-arch/bzip2 app-arch/gzip app-arch/xz-utils app-arch/tar app-shells/bash:0 dev-build/autoconf dev-build/automake dev-build/libtool dev-build/make net-misc/rsync net-misc/wget >=sys-apps/baselayout-2 sys-apps/coreutils sys-apps/diffutils sys-apps/file >=sys-apps/findutils-4.4 sys-apps/gawk sys-apps/grep sys-apps/less sys-apps/net-tools sys-apps/portage sys-apps/sed sys-apps/shadow sys-devel/binutils sys-devel/bison sys-devel/flex sys-devel/gcc sys-devel/gettext sys-devel/gnuconfig >=sys-devel/patch-2.7 virtual/editor virtual/libc virtual/os-headers virtual/pkgconfig'
ls $c/var/db/pkg/dev-libs | head -40
echo "== package list: $args"
for pm in "/usr/bin/emerge" "/tmp/portuale emerge"; do
  echo "== list with $pm"
  chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root PORTUALE_STAGE_BUILD=1 $pm -pv $args > /root/cell/plan.out 2>&1 || true
  tail -60 /root/cell/plan.out
  grep -E 'mpc|mpfr|gmp' /root/cell/plan.out || echo "no gmp/mpfr/mpc in the plan"
done
# gcc alone: does each side plan gmp/mpfr/mpc into ROOT, and where does portuale drop them
mkdir -p /tmp/emptyroot
for r in /tmp/stage1root /tmp/emptyroot; do
  for pm in "/usr/bin/emerge" "/tmp/portuale emerge"; do
    echo "== gcc alone, ROOT=$r, $pm"
    chroot $c env LC_ALL=C.UTF-8 ROOT=$r $pm -pv --oneshot --implicit-system-deps=n sys-devel/gcc 2>&1 | grep -E 'mpc|mpfr|gmp|gcc-' | cut -c1-110 || true
  done
done
# the pair that loses them (found by the leave-one-out below): virtual/libc with gcc
for pair in "virtual/libc sys-devel/gcc" "sys-devel/gcc virtual/libc"; do
  for pm in "/usr/bin/emerge" "/tmp/portuale emerge"; do
    echo "== pair [$pair] with $pm"
    chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root $pm -pv --oneshot --implicit-system-deps=n $pair 2>&1 | grep -E 'mpc|glibc|gcc-' | cut -c1-110 || true
  done
done
echo "== pair --tree (portuale), gcc first"
chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root /tmp/portuale emerge -pt --oneshot --implicit-system-deps=n sys-devel/gcc virtual/libc 2>&1 | cut -c1-140 | head -60 || true
echo "== pair --debug (portuale), gcc first"
chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root /tmp/portuale emerge -p --debug --oneshot --implicit-system-deps=n sys-devel/gcc virtual/libc 2>&1 | grep -E '^(Parent|Child|Depstring|Candidates|Exiting)|already|skip|satisf' | head -120 | cut -c1-200 || true
LOO=@LOO@; [ -n "$LOO" ] || args=""
# leave-one-out: which atom of the list makes portuale lose gmp/mpfr/mpc
echo "== leave-one-out over the stage1 list (portuale)"
for a in $args; do
  case $a in --*) continue;; esac
  rest=$(for b in $args; do [ "$b" = "$a" ] || printf '%s ' "$b"; done)
  n=$(chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root /tmp/portuale emerge -p --oneshot $rest 2>/dev/null | grep -c 'dev-libs/mpc')
  echo "without $a: mpc lines=$n"
done
echo "== gcc alone, portuale --debug"
chroot $c env LC_ALL=C.UTF-8 ROOT=/tmp/stage1root PORTUALE_BT_TRACE=1 /tmp/portuale emerge -p --debug --oneshot --implicit-system-deps=n sys-devel/gcc 2>&1 | grep -i -E 'mpc' | head -40 | cut -c1-200 || true
echo "== installed at / : gcc gmp mpc"
ls -d $c/var/db/pkg/sys-devel/gcc-* $c/var/db/pkg/dev-libs/mpc-* $c/var/db/pkg/dev-libs/gmp-*
# the logs of builds that failed, kept by Portage in the build directories
for f in $c/var/tmp/portage/*/*/temp/build.log*; do
  [ -f "$f" ] || continue
  echo "== build log $f"
  case $f in *.gz) zcat "$f" | tail -80;; *) tail -80 "$f";; esac
done
# build.log is a symlink to an absolute path: read the real logs, newest first
for f in $(ls -t $c/var/log/portuale/*.log 2>/dev/null | head -6); do
  echo "== portuale log $f"; tail -60 "$f"
done
# the failing package of a stage-3 style run: its build directory and the plan order around it
for d in $c/var/tmp/portage/*/*; do
  [ -d "$d/temp" ] || continue
  echo "== builddir $d"; ls -la "$d" "$d/temp" | head -30
done
if [ @N@ -ge 3 ]; then
  echo "== stage plan, ROOT=/ , portuale"
  chroot $c env LC_ALL=C.UTF-8 PORTUALE_STAGE_BUILD=1 /tmp/portuale emerge -pe --with-bdeps=y @system > /root/cell/plan3.out 2>&1 || true
  grep -nE 'cmake|json-c|elfutils|binutils|libarchive|curl' /root/cell/plan3.out | cut -c1-120
  # the graph the scheduler waits from: every edge into or out of cmake and json-c
  chroot $c env LC_ALL=C.UTF-8 PORTUALE_STAGE_BUILD=1 PORTUALE_DEBUG_MERGE_GRAPH=1 /tmp/portuale emerge -pe --with-bdeps=y @system > /root/cell/plan3.graph 2>&1 || true
  grep -nE 'json-c|dev-build/cmake' /root/cell/plan3.graph | cut -c1-200 | head -60
fi
# a build that failed in configure: the end of its config.log, and whether the compiler works at all
for f in $c/var/tmp/portage/*/*/work/*/config.log; do
  [ -f "$f" ] || continue
  echo "== config.log $f"
  tail -60 "$f"
done
echo "== compiler in the chroot"
ls -l $c/etc/env.d/gcc $c/etc/env.d/binutils 2>&1 | head -20
chroot $c env LC_ALL=C.UTF-8 sh -c 'gcc-config -l; gcc -v 2>&1 | tail -5; echo "int main(void){return 0;}" > /tmp/t.c; gcc /tmp/t.c -o /tmp/t; echo "gcc rc=$?"; ld -v' 2>&1 | tail -30 || true
umount -R $c/dev $c/proc $c/var/db/repos/gentoo || true
EOF
  text=${text//@STORE@/$STORE}
  text=${text//@LOO@/${CELL_LOO:-}}
  text=${text//@N@/$n}
  text=${text//@TREEISH@/$treeish}
  text=${text//@GUEST_BIN@/$GUEST_BIN}
  guest_step "stage$n-diag" "$text" "${CELL_DIAG_TIMEOUT:-$CELL_STEP_TIMEOUT}" || true
}

step_ok() {  # <name> <script text> -- records one PASS/FAIL item; returns the rc
  local rc=0
  guest_step "$1" "$2" || rc=$?
  if [ "$rc" = 0 ]; then record PASS "step $1 exits 0"; else record FAIL "step $1 exits $rc (log: $OUT/$1.log)"; fi
  return "$rc"
}

host_checks() {
  [ -f "$CELL_BIN_SRC/portuale" ] && [ -f "$CELL_BIN_SRC/sestante" ] \
    || die "need portuale and sestante in CELL_BIN_SRC=$CELL_BIN_SRC (cargo build --release)"
  [ -d "$CELL_PORTAGE_CONFDIR/profile" ] || die "no releng stage config at CELL_PORTAGE_CONFDIR=$CELL_PORTAGE_CONFDIR"
  [ -f "$(vm_golden)" ] || die "no golden image $(vm_golden) (VM_WORK=$VM_WORK)"
  [ -r "${VM_SSH_PUBKEY:-}" ] || die "no ssh public key $VM_SSH_PUBKEY"
  [ "$VM_BACKEND" != qemu ] || [ -w /dev/kvm ] || die "/dev/kvm is not usable by $(id -un)"
  mkdir -p "$CELL_FROZEN"
  # frozen copies: other sessions may rebuild target/release during the run
  cp -p "$CELL_BIN_SRC/portuale" "$CELL_BIN_SRC/sestante" "$CELL_FROZEN/"
}

main() {
  local n ok=1 treeish scratch
  host_checks
  fetch_seed
  catalyst_arch
  scratch=$VM_WORK/$LABEL-scratch.qcow2
  qemu-img create -f qcow2 "$scratch" "${CELL_SCRATCH_GB}G" > /dev/null
  if [ "$VM_BACKEND" = qemu ]; then
    export VM_EXTRA_DRIVES=$scratch
  else
    die "the 80G scratch disk is wired through VM_EXTRA_DRIVES, which needs VM_BACKEND=qemu"
  fi
  echo ">>> booting $LABEL"
  GUEST_IP=pending   # so that cleanup stops a half-booted guest too
  GUEST_IP=$(vm_run_boot "$LABEL")
  record PASS "guest booted ($GUEST_IP)"

  vm_push "$GUEST_IP" "$CELL_FROZEN/portuale" "$GUEST_BIN"
  vm_push "$GUEST_IP" "$CELL_FROZEN/sestante" "$GUEST_BIN"
  vm_ssh "$GUEST_IP" "chmod +x $GUEST_BIN/*; mkdir -p /usr/share/catalyst /etc/catalyst /root/specs $STORE/builds/seed"
  vm_push "$GUEST_IP" "$ARCH_DIR" /usr/share/catalyst
  write_conf "$OUT/catalyst.conf"
  scp $(ssh_opts) "$OUT/catalyst.conf" "${VM_SSH_USER}@${GUEST_IP}:/etc/catalyst/catalyst.conf"
  scp $(ssh_opts) "$SELF" "${VM_SSH_USER}@${GUEST_IP}:/root/l6.sh"

  # scratch disk, kernel modules, squashfs tools (the golden image lacks tar2sqfs/sqfs2tar)
  step_ok prep "set -eux
modprobe squashfs; modprobe loop
grep -w squashfs /proc/filesystems
dev=\$(lsblk -dnb -o NAME,SIZE | awk '\$1 ~ /^vd/ && \$2 > 70e9 {print \"/dev/\" \$1; exit}')
[ -n \"\$dev\" ]
mkfs.ext4 -q -F \$dev
mkdir -p /var/cache/distfiles $STORE; mount \$dev $STORE; mkdir -p $STORE/builds/seed
command -v tar2sqfs sqfs2tar || emerge --oneshot --quiet sys-fs/squashfs-tools-ng
command -v tar2sqfs sqfs2tar
df -h $STORE
" || ok=0

  # Distfiles the mirrors no longer carry (the pinned tree names them): the package
  # manager still checks their digests, so a wrong file is refused, not used.
  if [ "$ok" = 1 ] && [ -n "${CELL_EXTRA_DISTFILES:-}" ] && [ -d "$CELL_EXTRA_DISTFILES" ]; then
    scp $(ssh_opts) "$CELL_EXTRA_DISTFILES"/* "${VM_SSH_USER}@${GUEST_IP}:/var/cache/distfiles/" || ok=0
  fi

  if [ "$ok" = 1 ]; then
    echo ">>> pushing the seed ($(du -h "$SEED_FILE" | cut -f1))"
    scp $(ssh_opts) "$SEED_FILE" "${VM_SSH_USER}@${GUEST_IP}:$STORE/builds/seed/$SEED_NAME.tar.xz"
    step_ok snapshot "set -eux
git config --global --add safe.directory '*'
mkdir -p $STORE/repos
git clone --bare file:///var/db/repos/gentoo $STORE/repos/gentoo.git
git -C $STORE/repos/gentoo.git rev-parse HEAD > /root/cell/treeish
$GUEST_BIN/sestante catalyst -s \$(cat /root/cell/treeish)
ls -l $STORE/snapshots
" || ok=0
  fi
  # Builds of an earlier run (a directory of stageN-*.tar.xz) put where catalyst looks for
  # the previous stage, so that CELL_STAGES=3 runs without stages 1 and 2.
  if [ "$ok" = 1 ] && [ -n "${CELL_PRESEED_BUILDS:-}" ] && [ -d "$CELL_PRESEED_BUILDS" ]; then
    vm_ssh "$GUEST_IP" "mkdir -p $STORE/builds/default" && \
      scp $(ssh_opts) "$CELL_PRESEED_BUILDS"/stage*-amd64-cell.tar.xz* "${VM_SSH_USER}@${GUEST_IP}:$STORE/builds/default/" || ok=0
  fi

  if [ "$ok" = 1 ]; then
    treeish=$(vm_ssh "$GUEST_IP" "cat /root/cell/treeish")
    write_specs "$OUT/specs" "$treeish"
    vm_push "$GUEST_IP" "$OUT/specs/." /root/specs
    # releng's stage config (profile/package.use.force/releng/alternatives picks
    # the app-alternatives defaults that stage1's `-*` USE would otherwise drop)
    # releng forces no app-alternatives/ninja flag, so stage2's `-*` leaves its
    # REQUIRED_USE unmet; add the line to a copy, never to the releng checkout
    cp -a "$CELL_PORTAGE_CONFDIR" "$OUT/confdir"
    echo "app-alternatives/ninja reference" \
      > "$OUT/confdir/profile/package.use.force/releng/cell-ninja"
    vm_push "$GUEST_IP" "$OUT/confdir/." /root/confdir
    for n in $CELL_STAGES; do
      [ "${CELL_SKIP_RUN:-0}" = 1 ] && continue
      step_ok "stage$n-run" "set -ux
$GUEST_BIN/sestante catalyst -f /root/specs/stage$n.spec --run --builder-dir $GUEST_BIN" || {
        diag_chroot "$n" "$treeish"
        ok=0
        break
      }
      step_ok "stage$n-finish" "set -ux
$GUEST_BIN/sestante catalyst -f /root/specs/stage$n.spec --finish" || { ok=0; break; }
    done
  fi
  [ "$ok" = 1 ] || echo ">>> a step failed: later items are not run (that is the result)"

  # pull what exists, then grade
  mkdir -p "$OUT/builds"
  vm_pull "$GUEST_IP" "$STORE/builds/default" "$OUT/builds" 2> /dev/null || true
  vm_pull "$GUEST_IP" /root/cell "$OUT/guest-cell" 2> /dev/null || true
  for n in $CELL_STAGES; do
    local tb
    tb=$(find "$OUT/builds" -maxdepth 1 -name "stage$n-amd64-cell.tar.xz" | head -n 1)
    if [ -n "$tb" ] && tar -tf "$tb" > /dev/null 2>&1; then
      record PASS "stage$n tarball unpacks (tar -t)"
    else
      record FAIL "stage$n tarball missing or does not unpack"
    fi
  done
  if [ -f "$OUT/builds/stage3-amd64-cell.tar.xz" ]; then
    grade_in_guest
  else
    record FAIL "stage3 not produced, tree checks not run"
  fi
}

grade_in_guest() {
  local out rc=0
  out=$(vm_ssh "$GUEST_IP" "set -e; rm -rf $STORE/check; mkdir -p $STORE/check
    tar -xpf $STORE/builds/default/stage3-amd64-cell.tar.xz -C $STORE/check --numeric-owner
    GRADE_EXEC=1 GRADE_BUILDER_DIR=$GUEST_BIN bash /root/l6.sh --grade-tree $STORE/check" 2>&1) || rc=$?
  while IFS= read -r line; do
    record "${line%%:*}" "${line#*: }"
  done < <(printf '%s\n' "$out" | grep -E '^(PASS|FAIL):' || true)
  printf '%s\n' "$out" > "$OUT/grade-guest.log"
  [ "$rc" = 0 ] || [ "$FAILS" -gt 0 ] || record FAIL "grading in the guest exited $rc without a verdict"
}

main
cleanup
GUEST_IP=""
trap - EXIT
echo ">>> results: $RESULTS"
FAILS=$(grep -c '^FAIL' "$RESULTS" || true)
echo ">>> $((FAILS)) FAIL"
[ "$FAILS" = 0 ]
