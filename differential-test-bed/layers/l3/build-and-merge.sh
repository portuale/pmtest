#!/bin/bash
# L3 -- source-build parity, in-container half: ONE package manager runs
# `emerge --emptytree --oneshot --usepkg=n` on the same atom list into
# its own throwaway `/`, under the determinism block, then the whole
# installed tree + VDB is snapshotted. Run once per PM in two identical
# fresh containers; the host orchestrator diffs the snapshots.
#
# Usage (from the host orchestrator):
#   podman run ... IMAGE /TEST/layers/l3/build-and-merge.sh <portage|portuale> \
#       /TEST/atomlists/l3-smoke.txt /TEST/logs/<run>/<pm>
#
# Env:
#   L3_PORTAGE_PIN=3.0.84-r1
#   L3_SKIP_PORTAGE_UPGRADE=0
#   L3_BUILD_ARGS              effective build args: env wins when SET
#                              (even to a value equal to the default),
#                              else the atom list's `# l3-build-args:`
#                              directive, else `--emptytree --oneshot
#                              --usepkg=n --color=n` (#280)
#   L3_TMPFS=1                 when 1 and /var/tmp/portage is a tmpfs
#                              mount, its peak use is sampled across the
#                              merge and written to $OUT.tmpfs-peak (#282)
#   L3_JOBS=1                  MAKEOPTS -j only (1 = deterministic; batch
#                              2026-09-24 R1: pass 20 on gate/source cells)
#
# Exit: the PM's own rc (0 green); a non-zero run still writes
# `<out>.partial` and the merged-cpvs list so triage has data.

set -u
PM=${1:?portage|portuale}
ATOMLIST=${2:?atom list}
OUT=${3:?output prefix}
PIN=${L3_PORTAGE_PIN:-3.0.84-r1}
SKIP_UPGRADE=${L3_SKIP_PORTAGE_UPGRADE:-0}
# #280: effective build args resolve below (after log() exists), as env
# L3_BUILD_ARGS when SET (even to a value equal to the default) -> else
# the atom list's `# l3-build-args:` header directive (first match,
# anywhere in the file's comment lines; leading/trailing space stripped)
# -> else today's default. The atom-line parser strips `#...` comments,
# so the directive line is naturally not an atom.
DEFAULT_BUILD_ARGS="--emptytree --oneshot --usepkg=n --color=n"
JOBS=${L3_JOBS:-1}

case $PM in
  portage)  EM=/usr/sbin/emerge ;;
  portuale) EM=/usr/local/bin/emerge ;;
  *) echo "PM must be portage or portuale" >&2; exit 2 ;;
esac

export PORTAGE_CONFIGROOT=/ ROOT=/ PORTAGE_RUNNING_ROOT=/
export LC_ALL=C.UTF-8 TZ=UTC
export EMERGE_DEFAULT_OPTS=""
umask 022
mkdir -p "$(dirname "$OUT")"

log() { printf '[l3-build %s] %s\n' "$PM" "$*"; }

# --- determinism block -------------------------------------------------
# docs/real-world-testing.md §2: `SOURCE_DATE_EPOCH`, `MAKEOPTS=-j1`,
# `EMERGE_DEFAULT_OPTS=""`, `LC_ALL`/`TZ`/`umask`. The FEATURES pin keeps
# the execution model both PMs implement: `userpriv`/`usersandbox`/
# `userfetch`/`usersync` are portuale non-goals, `test` is its own axis,
# and `splitdebug` stays on so #38 remains under test. Put it in
# `/etc/portage/make.conf` (the resolved-config layer both PMs read)
# rather than the process env, so #37's config path is what is exercised.
if ! grep -q 'portuale-l3 determinism block' /etc/portage/make.conf 2>/dev/null; then
  # A second `FEATURES=` in the same file would *replace* the first for
  # Portage (make.conf is sourced bash-style; the last assignment
  # is that file's incremental layer), so replace the image's own line
  # in place instead of appending -- keeping the two PMs on the same
  # value, which is the whole point of the block.
  if grep -qE '^[[:space:]]*FEATURES=' /etc/portage/make.conf; then
    sed -i 's|^[[:space:]]*FEATURES=.*|FEATURES="-buildpkg -sign -ccache -distcc -cgroup -userpriv -usersandbox -userfetch -usersync sandbox pid-sandbox xattr filecaps splitdebug"|' \
      /etc/portage/make.conf
  else
    printf 'FEATURES="-buildpkg -sign -ccache -distcc -cgroup -userpriv -usersandbox -userfetch -usersync sandbox pid-sandbox xattr filecaps splitdebug"\n' \
      >> /etc/portage/make.conf
  fi
  cat >> /etc/portage/make.conf <<EOF

# portuale-l3 determinism block (differential-test-bed/layers/l3/build-and-merge.sh)
# MAKEOPTS is the L3_JOBS knob (MAKEOPTS only; batch 2026-09-24 R1:
# 1 = deterministic, gate/source cells may raise it to 20).
MAKEOPTS="-j${JOBS}"
SOURCE_DATE_EPOCH=1740000000
EMERGE_DEFAULT_OPTS=""
EOF
fi
# The image's signed, different-revision gentoo binrepo must not
# substitute for the set under test (backlog #43); `--usepkg=n` already
# forbids it, this is belt and braces for a stray `-k`.
rm -f /etc/portage/binrepos.conf/gentoo.conf

# --- same base on both sides -------------------------------------------
if [ "$SKIP_UPGRADE" != 1 ]; then
  cur=$(/usr/sbin/emerge --version 2>/dev/null | sed -n 's/^Portage \([0-9.]*\).*/\1/p')
  if [ "$cur" != "${PIN%-r[0-9]*}" ]; then
    log "upgrading portage $cur -> $PIN"
    FEATURES="-cgroup" ACCEPT_KEYWORDS="~amd64" /usr/sbin/emerge -q -1 --usepkg=n "=sys-apps/portage-$PIN" \
      || { log "!!! portage upgrade failed"; exit 1; }
  fi
fi
log "$($EM --version 2>/dev/null | head -1 || echo "$PM")"

if [ -n "${L3_BUILD_ARGS+x}" ]; then
  BUILD_ARGS=$L3_BUILD_ARGS
  BUILD_ARGS_SOURCE=env
else
  BUILD_ARGS=$(sed -n 's/^[[:space:]]*#[[:space:]]*l3-build-args:[[:space:]]*//p' "$ATOMLIST" | head -n 1 | sed 's/[[:space:]]*$//')
  if [ -n "$BUILD_ARGS" ]; then
    BUILD_ARGS_SOURCE=atomlist
  else
    BUILD_ARGS=$DEFAULT_BUILD_ARGS
    BUILD_ARGS_SOURCE=default
  fi
fi
log "build args ($BUILD_ARGS_SOURCE): $BUILD_ARGS"

atoms=()
while IFS= read -r line || [ -n "$line" ]; do
  line=${line%%#*}; line=$(printf '%s' "$line" | tr -d '[:space:]')
  [ -n "$line" ] && atoms+=("$line")
done < "$ATOMLIST"
[ "${#atoms[@]}" -gt 0 ] || { log "empty atom list $ATOMLIST"; exit 2; }

installed_cpvs() { ( cd /var/db/pkg && ls -d */*/ 2>/dev/null | sed 's:/$::' ) | LC_ALL=C sort; }
installed_cpvs > "$OUT.installed-before.txt"

# Health of the installed state (charter properties 1 and 4), before and
# after the build: health_checker.py is mounted at /HC by the run script.
# The "after" run takes the "before" findings as its baseline, so only what
# the build introduced counts (health-state-report.py grades it, #689).
health_state() { # $1 = before|after
  [ -f /HC/health_checker.py ] || return 0
  local baseline=()
  [ "$1" = after ] && baseline=(--baseline "$OUT.health-before.jsonl")
  python3 /HC/health_checker.py --installed / "${baseline[@]}" \
    > "$OUT.health-$1.jsonl" 2> "$OUT.health-$1.err" || true
}
health_state before

log "building ${#atoms[@]} atoms: $EM $BUILD_ARGS ${atoms[*]}"
# #282: when L3_TMPFS=1 and /var/tmp/portage is a tmpfs mount, sample
# its peak use around the merge only. Kept cheap on purpose (df every
# 5 s, no du); writes $OUT.tmpfs-peak as one `<bytes>\t<GiB, 1 decimal>`
# line when the sampler is killed below.
tmpfs_sampler_pid=""
if [ "${L3_TMPFS:-0}" = 1 ]; then
  tmpfs_fstype=$(findmnt -n -o FSTYPE /var/tmp/portage 2>/dev/null || stat -f -c %T /var/tmp/portage 2>/dev/null || true)
  if [ "$tmpfs_fstype" = tmpfs ]; then
    (
      peak=0
      write_peak() {
        gib=$(awk -v b="$peak" 'BEGIN { printf "%.1f", b/1073741824 }')
        printf '%s\t%s\n' "$peak" "$gib" > "$OUT.tmpfs-peak"
      }
      trap write_peak EXIT
      trap 'write_peak; exit 0' TERM
      while :; do
        used=$(df -B1 --output=used /var/tmp/portage 2>/dev/null | tail -n 1 | tr -d '[:space:]')
        case $used in ''|*[!0-9]*) ;; *) [ "$used" -gt "$peak" ] && peak=$used ;; esac
        sleep 5 & wait $! 2>/dev/null
      done
    ) &
    tmpfs_sampler_pid=$!
    log "tmpfs sampler on /var/tmp/portage (pid $tmpfs_sampler_pid)"
  fi
fi
set +e
# The effective build args always carry `--oneshot --usepkg=n`: the set
# must be rebuilt from source, never satisfied from `$PKGDIR`/installed
# state.
$EM $BUILD_ARGS "${atoms[@]}" > "$OUT.merge.log" 2>&1
rc=$?
# #282: stop the sampler right after the merge returns, before the
# snapshot. Guarded so it never changes this script's exit code.
if [ -n "$tmpfs_sampler_pid" ]; then
  kill "$tmpfs_sampler_pid" 2>/dev/null || true
  wait "$tmpfs_sampler_pid" 2>/dev/null || true
fi
set -e
installed_cpvs > "$OUT.installed-after.txt"
health_state after
comm -13 "$OUT.installed-before.txt" "$OUT.installed-after.txt" > "$OUT.merged-cpvs.txt"
log "merge rc=$rc, $(wc -l < "$OUT.merged-cpvs.txt") packages touched"

# Kept in a variable too: `compare/snapshot.sh` rewrites `$OUT.meta.tsv`
# with its own fingerprint (`>`), so on the snapshot path this block is
# re-appended afterwards (the `layers/l1/consume.sh` pattern); written
# here as well so a failed merge still leaves it for triage.
l3_meta=$({
  echo "pm	$PM"
  echo "merge_rc	$rc"
  echo "atoms	${#atoms[@]}"
  echo "merged	$(wc -l < "$OUT.merged-cpvs.txt")"
  echo "portage_version	$(/usr/sbin/emerge --version 2>/dev/null | head -1)"
  [ "$PM" = portuale ] && echo "portuale_bin	$(/usr/local/bin/emerge --help 2>&1 | head -1)"
  echo "build_args	$BUILD_ARGS"
  echo "build_args_source	$BUILD_ARGS_SOURCE"
  # #282: only present when the tmpfs sampler ran (L3_TMPFS=1 on tmpfs).
  [ -f "$OUT.tmpfs-peak" ] && echo "tmpfs_peak_bytes	$(cut -f1 "$OUT.tmpfs-peak")"
  echo "date_utc	$(date -u +%FT%TZ)"
  echo "source_date_epoch	1740000000"
  echo "profile	$(readlink -f /etc/portage/make.profile 2>/dev/null || echo none)"
})
printf '%s\n' "$l3_meta" > "$OUT.meta.tsv"

if [ "$rc" != 0 ]; then
  echo "partial" > "$OUT.partial"
  log "!!! build failed (rc=$rc) -- partial state captured, not graded"
  tail -40 "$OUT.merge.log" | sed 's/^/    /'
  exit "$rc"
fi

log "snapshotting full tree + full VDB -> $OUT.*"
if ! /TEST/compare/snapshot.sh / "$OUT" 2> "$OUT.snapshot.err"; then
  log "!!! snapshot.sh exited non-zero -- see $OUT.snapshot.err"
  tail -5 "$OUT.snapshot.err" | sed 's/^/    /'
  exit 2
fi
printf '%s\n' "$l3_meta" >> "$OUT.meta.tsv"
log "done"
