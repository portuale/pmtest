#!/bin/bash
# L1 -- merge the whole $PKGDIR set with ONE package manager into the
# container's own `/`, then snapshot exactly what the merge touched.
# Run once per PM in two identical fresh containers; the host then diffs
# the two snapshots.
#
# Usage (from the host orchestrator):
#   podman run ... IMAGE /TEST/layers/l1/consume.sh <portage|portuale> \
#       /TEST/atomlists/l1-merge.txt /TEST/logs/<run>/<pm>
#
# Env:
#   PKGDIR                     (required) the shared binpkg dir, ro mount
#   L1_PORTAGE_PIN=3.0.83-r1
#   L1_SKIP_PORTAGE_UPGRADE=0  (portage consumer only)

set -u
PM=${1:?portage|portuale}
ATOMLIST=${2:?atom list}
OUT=${3:?output prefix}
PIN=${L1_PORTAGE_PIN:-3.0.83-r1}
: "${PKGDIR:?PKGDIR must be set}"

case $PM in
  portage)  EM=/usr/sbin/emerge ;;
  portuale) EM=/usr/local/bin/emerge ;;
  *) echo "PM must be portage or portuale" >&2; exit 2 ;;
esac

export PORTAGE_CONFIGROOT=/ ROOT=/ PORTAGE_RUNNING_ROOT=/
export LC_ALL=C.UTF-8 TZ=UTC
export PKGDIR
export EMERGE_DEFAULT_OPTS=""
export FEATURES="-buildpkg -cgroup -ccache -distcc -sign xattr filecaps ${L1_EXTRA_FEATURES:-}"
umask 022

# Test-bed binhost policy (backlog #43): the image's catalyst
# binrepos.conf points at a real remote gentoo binhost -- signed, and at
# *different revisions* than the $PKGDIR set under test. Under
# `-k --getbinpkg` Portage would silently substitute a
# gentoo-revision binary for the one being tested, and dies on GnuPG
# verification when the local test archives (unsigned) make it fall
# back. The set under test is $PKGDIR + installed deps: drop it.
rm -f /etc/portage/binrepos.conf/gentoo.conf
mkdir -p "$(dirname "$OUT")"

log() { printf '[l1-consume %s] %s\n' "$PM" "$*"; }

# porttest overlay (see build.sh) -- the binpkgs carry `REPO=porttest`,
# so both consumers need a matching repos.conf entry for `-k` to resolve
# them. No-op when the atom list has no `porttest/` atoms.
if [ -d /porttest-overlay ] && grep -q '^porttest/' "$ATOMLIST"; then
  rm -rf /var/db/repos/porttest
  cp -a /porttest-overlay /var/db/repos/porttest
  cat > /etc/portage/repos.conf/porttest.conf <<-EOF
	[porttest]
	location = /var/db/repos/porttest
	masters = gentoo
	auto-sync = no
	EOF
  # the porttest/installmask fixture ships files these patterns should
  # drop at merge -- set in make.conf (the resolved-config layer) so
  # BOTH PMs read it identically. (portuale reads env-var INSTALL_MASK
  # for a source merge but not a --getbinpkg merge -- L1-d; put it here
  # to actually exercise the mask logic.)
  printf 'INSTALL_MASK="/usr/share/porttest/im/drop.txt /usr/share/porttest/im/*.log *.la"\n' \
    >> /etc/portage/make.conf
fi

# `L1_CONSUME_INSTALL_MASK="<patterns>"` (backlog #358, opt-in): append
# the patterns to make.conf's INSTALL_MASK, in `${INSTALL_MASK}`-append
# form so a mask already there (see above) is kept. Set in make.conf
# (the resolved-config layer) so BOTH PMs read it identically. A
# differing-image reinstall then makes both PMs delete real files on a
# live system -- documentation trees only, harmless -- which is what
# lets the gate see the stale-file bug class (#354).
if [ -n "${L1_CONSUME_INSTALL_MASK:-}" ]; then
  printf 'INSTALL_MASK="${INSTALL_MASK} %s"\n' "$L1_CONSUME_INSTALL_MASK" \
    >> /etc/portage/make.conf
  log "L1_CONSUME_INSTALL_MASK: ${L1_CONSUME_INSTALL_MASK}"
fi

# Both containers must start from an IDENTICAL `/` -- so BOTH upgrade
# portage to <PIN> (the portage consumer merges with it; the portuale
# consumer just needs the installed state to match). `-1` (oneshot) so
# `world` / `COUNTER` are not perturbed.
if [ "${L1_SKIP_PORTAGE_UPGRADE:-0}" != 1 ]; then
  cur=$(/usr/sbin/emerge --version 2>/dev/null | sed -n 's/^Portage \([0-9.]*\).*/\1/p')
  if [ "$cur" != "${PIN%-r[0-9]*}" ]; then
    log "upgrading portage $cur -> $PIN (oneshot, ~amd64 for that one atom only)"
    ACCEPT_KEYWORDS="~amd64" /usr/sbin/emerge -q -1 --usepkg=n "=sys-apps/portage-$PIN" \
      || { log "!!! upgrade failed"; exit 1; }
  fi
fi

installed_cpvs() { ( cd /var/db/pkg && ls -d */*/ 2>/dev/null | sed 's:/$::' ) | LC_ALL=C sort; }

atoms=()
while IFS= read -r line || [ -n "$line" ]; do
  line=${line%%#*}; line=$(printf '%s' "$line" | tr -d '[:space:]')
  [ -n "$line" ] && atoms+=("$line")
done < "$ATOMLIST"

installed_cpvs > "$OUT.installed-before.txt"

# Health of the installed state (charter properties 1 and 4), before and
# after the merge: health_checker.py is mounted at /HC by the run script.
# The "after" run takes the "before" findings as its baseline, so only what
# the merge introduced counts (health-state-report.py grades it).
health_state() { # $1 = before|after
  [ -f /HC/health_checker.py ] || return 0
  local baseline=()
  [ "$1" = after ] && baseline=(--baseline "$OUT.health-before.jsonl")
  python3 /HC/health_checker.py --installed / "${baseline[@]}" \
    > "$OUT.health-$1.jsonl" 2> "$OUT.health-$1.err" || true
}
health_state before

# Pre-merge CONTENTS snapshot (backlog #358): copy every installed
# package's CONTENTS now, before the vdb conversions below rewrite
# /var/db/pkg (the `mrg --vdb-backend` / FUSE-mount paths). The path
# list further down also emits these pre-merge paths for replaced or
# reinstalled cpvs, so a file one PM deletes and the other keeps is
# still compared (it is in neither post-merge CONTENTS).
rm -rf "$OUT.pre-contents"
mkdir -p "$OUT.pre-contents"
while read -r _cpv; do
  _cat="${_cpv%%/*}"; _pf="${_cpv#*/}"
  [ -f "/var/db/pkg/$_cat/$_pf/CONTENTS" ] || continue
  mkdir -p "$OUT.pre-contents/$_cat/$_pf"
  cp -a "/var/db/pkg/$_cat/$_pf/CONTENTS" "$OUT.pre-contents/$_cat/$_pf/CONTENTS"
done < "$OUT.installed-before.txt"
log "merging ${#atoms[@]} atoms (+deps) from \$PKGDIR with $($EM --version 2>/dev/null | head -1 || echo "$PM")"

# `L1_CONSUME_REINSTALL=1` (the merge-path safety gate atomlist): the set
# is already installed at the built versions, so a plain `-k` leaves it
# alone. `--reinstall-atoms` (implemented by both PMs; plain `--reinstall`
# is a recognized no-op in portuale) forces the re-merge over the running
# system -- the shape that matters for glibc/bash.
reinstall_opts=()
[ "${L1_CONSUME_REINSTALL:-0}" = 1 ] && reinstall_opts=(--reinstall-atoms "${atoms[*]}")

# `L1_PORTUALE_VDB=sqlite|redb` (portuale feat#157 / #305 S4.6 / S5.6,
# opt-in): the portuale side converts the container's /var/db/pkg into a
# database of that kind, merges through `mrg --vdb-backend=<kind>`,
# and converts the result back into /var/db/pkg before the snapshot, so
# the usual diff against Portage grades the database merge. The
# portage side and the default run are unchanged.
merge_cmd=("$EM")
VDB_KIND=${L1_PORTUALE_VDB:-files}
if [ "$PM" = portuale ] && { [ "$VDB_KIND" = sqlite ] || [ "$VDB_KIND" = redb ]; }; then
  VDB_DB=/var/lib/portage/vdb.$VDB_KIND
  if ! /usr/local/bin/portuale vdb convert --from files:/ --to "$VDB_KIND:$VDB_DB" 2>&1 | tee "$OUT.vdb-import.log"; then
    log "!!! vdb convert files -> $VDB_KIND failed"; exit 1
  fi
  merge_cmd=(/usr/local/bin/mrg "--vdb-backend=$VDB_KIND" "--vdb-path=$VDB_DB")
  log "portuale merges through the $VDB_KIND VDB $VDB_DB"
  # mrg has no --oneshot (it records in world unless told otherwise, the
  # emerge default); keep the gate about the merge itself by saving the
  # world file now and restoring it after the export below.
  [ -e /var/lib/portage/world ] && cp -a /var/lib/portage/world /var/lib/portage/world.l1-saved
fi
oneshot=(--oneshot)
[ -n "${VDB_DB:-}" ] && oneshot=()

# `L1_PORTAGE_VDB_MOUNT=sqlite|redb` (portuale #317 S6, opt-in): the
# *Portage* side merges through `portuale vdb mount --rw`. The
# container's /var/db/pkg is converted into a database of that kind, the
# directory is moved aside and the read-write FUSE view of the database is
# mounted in its place; Portage emerge then merges into the database. After
# the merge the mount is unmounted (the daemon imports world, the counter
# and the other stores Portage wrote under / and exits) and the database is
# converted back into /var/db/pkg before the snapshot, so the usual diff
# against portuale grades Portage's merge through the mount. Needs
# `--device /dev/fuse --cap-add SYS_ADMIN` (added by
# run/l1-merge-from-binpkg.sh). The portuale side is unchanged.
PMOUNT_KIND=${L1_PORTAGE_VDB_MOUNT:-}
PMOUNT_DB=
if [ "$PM" = portage ] && { [ "$PMOUNT_KIND" = sqlite ] || [ "$PMOUNT_KIND" = redb ]; }; then
  PMOUNT_DB=/var/lib/portage/vdb.$PMOUNT_KIND
  if ! /usr/local/bin/portuale vdb convert --from files:/ --to "$PMOUNT_KIND:$PMOUNT_DB" 2>&1 | tee "$OUT.vdb-import.log"; then
    log "!!! vdb convert files -> $PMOUNT_KIND failed"; exit 1
  fi
  mv /var/db/pkg /var/db/pkg.l1-files && mkdir /var/db/pkg
  if ! /usr/local/bin/portuale vdb mount --rw --root / "$PMOUNT_KIND:$PMOUNT_DB" /var/db/pkg 2>&1 | tee "$OUT.vdb-mount.log"; then
    log "!!! vdb mount --rw failed"; exit 1
  fi
  log "Portage merges through portuale vdb mount --rw over $PMOUNT_KIND ($(grep ' /var/db/pkg ' /proc/mounts | cut -d' ' -f1,3))"
fi

# `-k --getbinpkg`: prefer a $PKGDIR binpkg, fall back to an ebuild (so
# an installed dep with no binpkg is just satisfied). Both PMs run the
# identical command. Notes (differential-test-bed/findings/l1.md):
#  * NOT `--usepkgonly`/`-K`: portuale doesn't treat an installed dep
#    with no binpkg as satisfied under it (L1-a).
#  * portuale needs `--getbinpkg` to actually *execute* a local-$PKGDIR
#    binary merge where Portage merges on `-k` alone (L1-b); Portage
#    accepts the redundant `--getbinpkg` (no binhost -> no-op).
# The builder built the whole closure, so nothing is built here -- a
# `>>> Emerging (` line in the log breaks that invariant (asserted below).
# With `observability` in L1_EXTRA_FEATURES, sample `portageq jobs --json`
# every 0.2 s while the merge runs: the log shows what a reader saw.
JOBS_POLL=
if [ "$PM" = portuale ] && [[ " ${L1_EXTRA_FEATURES:-} " == *" observability "* ]]; then
  ( while :; do /usr/local/bin/portuale portageq jobs --json; sleep 0.2; done >> "$OUT.jobs.log" 2>&1 ) &
  JOBS_POLL=$!
fi
set -o pipefail
if ! "${merge_cmd[@]}" -k --getbinpkg "${oneshot[@]}" --verbose --color=n "${reinstall_opts[@]}" "${atoms[@]}" 2>&1 | tee "$OUT.merge.log"; then
  log "!!! merge failed -- see $OUT.merge.log"
  MERGE_RC=1
else
  MERGE_RC=0
fi
set +o pipefail
[ -n "$JOBS_POLL" ] && kill "$JOBS_POLL" 2>/dev/null

if grep -qE '^>>> Emerging \(' "$OUT.merge.log"; then
  log "!!! a package was built from source -- \$PKGDIR was incomplete; L1 parity is invalid"
  MERGE_RC=2
fi

if [ -n "${VDB_DB:-}" ]; then
  /usr/local/bin/portuale vdb status "$VDB_KIND:$VDB_DB" > "$OUT.vdb-status.log" 2>&1
  log "$VDB_KIND VDB status rc=$? (0 = nothing pending)"
  if ! /usr/local/bin/portuale vdb convert --force --from "$VDB_KIND:$VDB_DB" --to files:/ 2>&1 | tee "$OUT.vdb-export.log"; then
    log "!!! vdb convert $VDB_KIND -> files failed"; MERGE_RC=1
  fi
  if [ -e /var/lib/portage/world.l1-saved ]; then
    mv -f /var/lib/portage/world.l1-saved /var/lib/portage/world
  else
    rm -f /var/lib/portage/world
  fi
fi

if [ -n "$PMOUNT_DB" ]; then
  # The export below rewrites the stores; keep the world file Portage emerge
  # left (--oneshot: untouched) byte- and mtime-exact for the snapshot.
  [ -e /var/lib/portage/world ] && cp -a /var/lib/portage/world /var/lib/portage/world.l1-saved
  umount /var/db/pkg || { log "!!! umount /var/db/pkg failed"; MERGE_RC=1; }
  # The daemon imports the stores after the unmount, then exits and lets
  # the database go (redb allows one process); wait for that.
  for _ in $(seq 60); do
    /usr/local/bin/portuale vdb status "$PMOUNT_KIND:$PMOUNT_DB" > "$OUT.vdb-status.log" 2>&1 && break
    sleep 0.5
  done
  log "$PMOUNT_KIND VDB status after unmount: $(grep -E '^(installed|counter|pending):' "$OUT.vdb-status.log" | tr -s ' ' | paste -sd ';')"
  if ! /usr/local/bin/portuale vdb convert --force --from "$PMOUNT_KIND:$PMOUNT_DB" --to files:/ 2>&1 | tee "$OUT.vdb-export.log"; then
    log "!!! vdb convert $PMOUNT_KIND -> files failed"; MERGE_RC=1
  fi
  rm -rf /var/db/pkg.l1-files
  if [ -e /var/lib/portage/world.l1-saved ]; then
    mv -f /var/lib/portage/world.l1-saved /var/lib/portage/world
  else
    rm -f /var/lib/portage/world
  fi
fi

health_state after
installed_cpvs > "$OUT.installed-after.txt"
if [ "${L1_CONSUME_REINSTALL:-0}" = 1 ]; then
  # A reinstall keeps the same cpv, so the before/after diff sees nothing;
  # record every installed cpv whose cat/pkg matches an atom instead.
  : > "$OUT.merged-cpvs.txt"
  for atom in "${atoms[@]}"; do
    catpkg=${atom#[=<>~]}; catpkg=${catpkg%%[<>=~]*}; catpkg=${catpkg%%:*}
    grep -E "^${catpkg}-[0-9]" "$OUT.installed-after.txt" >> "$OUT.merged-cpvs.txt" || true
  done
  LC_ALL=C sort -u -o "$OUT.merged-cpvs.txt" "$OUT.merged-cpvs.txt"
else
  comm -13 "$OUT.installed-before.txt" "$OUT.installed-after.txt" > "$OUT.merged-cpvs.txt"
fi
log "merged $(wc -l < "$OUT.merged-cpvs.txt") packages"

# --- build the path list the snapshot restricts to -------------------
# every merged package's own installed obj/sym/dir (from its CONTENTS --
# a trailing "/" would recurse, so dirs are stat-only: CONTENTS `dir`
# lines include shared parents like /usr/lib64), plus any CONFIG_PROTECT
# `._cfg*` files the merge created and the env-update targets it
# rewrites. /var/db/pkg is NOT here -- compared via the vdb.tar.
#
# Paths are extracted following Portage's `_contents_re`
# (`lib/portage/dbapi/vartree.py:1951-1958`, backlog #357): `obj` strips
# ` <md5> <mtime>` from the right, `sym` cuts at the LAST ` -> ` (greedy,
# so a target containing ` -> ` mis-splits exactly as Portage splits it),
# `dir`/`dev`/`fif` take the rest of the line. A non-matching line is
# skipped, as Portage skips it. (The old `awk '{print $2}'` split on
# whitespace and broke on paths with spaces.)
contents_paths() { # $1 = CONTENTS file
  sed -E -n \
    -e '/^obj /{s/^obj //; s/ [^ ]+ [0-9]+$//; t emit; d}' \
    -e '/^sym /{s/^sym //; s/ [0-9]+$//; t sym_rest; d; :sym_rest; s/(.*) -> .*/\1/; t emit; d}' \
    -e '/^(dir|dev|fif) /{s/^[^ ]+ //; /^$/d; t emit; d}' \
    -e 'd; :emit; p' "$1"
}
{
  while read -r cpv; do
    cat="${cpv%%/*}"; pf="${cpv#*/}"
    d="/var/db/pkg/$cat/$pf"
    [ -f "$d/CONTENTS" ] && contents_paths "$d/CONTENTS"
  done < "$OUT.merged-cpvs.txt"
  # Pre-merge paths (backlog #358, observation only, always on): for
  # every cpv installed before the merge that is either gone afterwards
  # (replaced by an upgrade) or re-merged now (listed in merged-cpvs),
  # also emit its pre-merge CONTENTS paths. A file one PM deletes and
  # the other keeps is in neither post-merge CONTENTS, so without this
  # the snapshot never sees it.
  while read -r cpv; do
    cat="${cpv%%/*}"; pf="${cpv#*/}"
    if ! grep -qxF "$cpv" "$OUT.installed-after.txt" \
        || grep -qxF "$cpv" "$OUT.merged-cpvs.txt"; then
      pre="$OUT.pre-contents/$cat/$pf/CONTENTS"
      [ -f "$pre" ] && contents_paths "$pre"
    fi
  done < "$OUT.installed-before.txt"
  find /etc -name '._cfg????_*' 2>/dev/null
  printf '%s\n' \
    /var/lib/portage/world /var/lib/portage/config \
    /etc/ld.so.cache /etc/ld.so.conf /etc/profile.env /etc/csh.env \
    /etc/environment /etc/environment.d/ /usr/share/info/dir \
    /var/lib/porttest/
} | LC_ALL=C sort -u > "$OUT.paths.txt"

log "snapshotting $(wc -l < "$OUT.paths.txt") path entries + $(wc -l < "$OUT.merged-cpvs.txt") vdb dirs -> $OUT.*"
if ! bash /TEST/compare/snapshot.sh \
     --paths "$OUT.paths.txt" --vdb-list "$OUT.merged-cpvs.txt" / "$OUT" \
     2> "$OUT.snapshot.err"; then
  log "!!! snapshot.sh exited non-zero -- see $OUT.snapshot.err"
  tail -5 "$OUT.snapshot.err" | sed 's/^/    /'
fi

{
  echo "pm	$PM"
  echo "merge_rc	$MERGE_RC"
  echo "portage_version	$(/usr/sbin/emerge --version 2>/dev/null | head -1)"
  [ "$PM" = portuale ] && echo "portuale_bin	$(/usr/local/bin/emerge --help 2>&1 | head -1)"
  echo "merged_count	$(wc -l < "$OUT.merged-cpvs.txt")"
} >> "$OUT.meta.tsv"

log "done (merge_rc=$MERGE_RC)"
exit "$MERGE_RC"
