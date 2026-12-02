#!/bin/bash
# L1 -- merge parity from an identical prebuilt binpkg set.
#
# Portage builds the differential-test-bed/atomlists/l1-merge.txt set from source once
# (cached in a persistent host dir); then Portage and portuale each
# merge that same $PKGDIR into their own fresh container; then the two
# resulting $ROOT + VDB snapshots are normalised and diffed. Every
# unexplained hard diff is a portuale merge-path bug.
#
#   differential-test-bed/run/l1-merge-from-binpkg.sh [atomlist]
#
# Env: PORTTEST_IMAGE, PORTTEST_PODMAN, L1_REBUILD=1 (wipe the pkgcache
#      first), L1_SKIP_BUILD=1 (reuse whatever is in the pkgcache),
#      L1_EXTRA_FEATURES="observability" (FEATURES tokens added on both sides;
#        portuale then logs `portageq jobs --json` every 0.2 s),
#      L1_JOBS, L1_SKIP_PORTAGE_UPGRADE, L1_CONSUME_REINSTALL=1,
#      L1_PORTUALE_VDB=sqlite|redb (portuale merges through mrg --vdb-backend=<kind>)
#      L1_PORTAGE_VDB_MOUNT=sqlite|redb (Portage merges through
#        `portuale vdb mount --rw` over a database of that kind; #317)
#      L1_CONSUME_INSTALL_MASK="<patterns>" (opt-in, #358: appended to
#        make.conf's INSTALL_MASK in both consumers before the merge, so
#        a reinstall deletes real files -- doc trees only -- and the gate
#        sees the stale-file bug class; use with L1_CONSUME_REINSTALL=1)
#      (`--reinstall`: force both PMs to re-merge an already-installed
#      set -- the merge-path safety gate's glibc/bash cell).
#
# Exit: 0 green, 1 unexplained divergence, 2 setup error.

set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/lib.sh"

ATOMLIST=$(realpath -e "${1:-$TEST_DIR/atomlists/l1-merge.txt}" 2>/dev/null) \
  || { echo "atom list not found" >&2; exit 2; }
case $ATOMLIST in
  "$TEST_DIR"/*) REL_ATOMLIST="/TEST/${ATOMLIST#"$TEST_DIR"/}" ;;
  *) echo "atom list must live under $TEST_DIR/" >&2; exit 2 ;;
esac

PKGCACHE="$LOGS_DIR/_l1-pkgcache"
RUN="l1-$(timestamp)"
OUT="$LOGS_DIR/$RUN"
mkdir -p "$OUT" "$PKGCACHE"
ln -sfn "$RUN" "$LOGS_DIR/l1-latest"

ensure_pm_built "$OUT"
portuale_phase_helpers_preflight
ensure_image

[ "${L1_REBUILD:-0}" = 1 ] && { echo ">>> L1_REBUILD: wiping $PKGCACHE"; rm -rf "${PKGCACHE:?}"/*; }

# The porttest synthetic overlay is live-mounted (no image rebuild) into
# every container; build.sh / consume.sh only stage it when the atom
# list actually has `porttest/` atoms.
PORTTEST_OVL="$TEST_DIR/images/overlay/porttest"
ovl_mount=()
[ -d "$PORTTEST_OVL/porttest" ] && ovl_mount=(-v "$PORTTEST_OVL:/porttest-overlay:ro")

# --- build (Portage only) ------------------------------------------------
if [ "${L1_SKIP_BUILD:-0}" != 1 ]; then
  echo ">>> building the set from source with Portage (pkgcache: $PKGCACHE)"
  "$PODMAN" run --rm --name "porttest-l1-build-$$" \
    --security-opt seccomp=unconfined --cgroups=enabled --cgroupns=private \
    -v "$TEST_DIR:/TEST:ro" -v "$PKGCACHE:/pkgs" "${ovl_mount[@]}" \
    -e PKGDIR=/pkgs \
    -e "L1_JOBS=${L1_JOBS:-1}" \
    -e "L1_SKIP_PORTAGE_UPGRADE=${L1_SKIP_PORTAGE_UPGRADE:-0}" \
    --entrypoint /bin/bash "$IMAGE" \
    /TEST/layers/l1/build.sh "$REL_ATOMLIST"
else
  echo ">>> L1_SKIP_BUILD: using $(find "$PKGCACHE" -name '*.gpkg.tar' | wc -l) cached binpkgs"
fi

# --- consume (both PMs, identical fresh containers) --------------------
consume() {  # pm
  local pm=$1
  local fuse=()
  # L1_PORTAGE_VDB_MOUNT (#317): Portage merges through a FUSE mount,
  # which needs the device and, as container root, CAP_SYS_ADMIN (S0).
  if [ "$pm" = portage ] && [ -n "${L1_PORTAGE_VDB_MOUNT:-}" ]; then
    fuse=(--device /dev/fuse --cap-add SYS_ADMIN)
  fi
  echo ">>> merging with $pm"
  podman_run_pm "porttest-l1-$pm-$$" "${fuse[@]}" \
    -v "$PKGCACHE:/pkgs:ro" "${ovl_mount[@]}" \
    -v "$REPO_ROOT/pytests-contract-suite/health_checker.py:/HC/health_checker.py:ro" \
    -e PKGDIR=/pkgs \
    -e "L1_SKIP_PORTAGE_UPGRADE=${L1_SKIP_PORTAGE_UPGRADE:-0}" \
    -e "L1_CONSUME_REINSTALL=${L1_CONSUME_REINSTALL:-0}" \
    -e "L1_CONSUME_INSTALL_MASK=${L1_CONSUME_INSTALL_MASK:-}" \
    -e "L1_PORTUALE_VDB=${L1_PORTUALE_VDB:-files}" \
    -e "L1_PORTAGE_VDB_MOUNT=${L1_PORTAGE_VDB_MOUNT:-}" \
    -e "L1_EXTRA_FEATURES=${L1_EXTRA_FEATURES:-}" \
    --entrypoint /bin/bash "$IMAGE" \
    /TEST/layers/l1/consume.sh "$pm" "$REL_ATOMLIST" "/TEST/logs/$RUN/$pm"
}
consume portage
consume portuale

# --- normalise + diff -------------------------------------------------
echo ">>> normalising"
python3 "$TEST_DIR/compare/normalize.py" "$OUT/portage"
python3 "$TEST_DIR/compare/normalize.py" "$OUT/portuale"

echo ">>> diffing"
set +e
python3 "$TEST_DIR/compare/diff.py" "$OUT/portage" "$OUT/portuale" \
  "$TEST_DIR/compare/known-divergences.yaml" | tee "$OUT/l1-report.txt"
rc=${PIPESTATUS[0]}
set -e

# --- health of portuale's installed state (charter properties 1 and 4) --
# Run inside each consumer, before and after the merge; what the merge
# introduced fails the run. Portage's result is only a control.
if [ -f "$OUT/portuale.health-after.jsonl" ]; then
  echo ">>> health of the installed state"
  set +e
  python3 "$TEST_DIR/compare/health-state-report.py" "$OUT/portuale.health-after.jsonl" \
    "$OUT/portage.health-after.jsonl" | tee -a "$OUT/l1-report.txt"
  health_rc=${PIPESTATUS[0]}
  set -e
  [ "$rc" = 0 ] && rc=$health_rc
fi

ln -sfn "$RUN/l1-report.txt" "$LOGS_DIR/l1-report.txt"
echo ">>> report: $OUT/l1-report.txt   (rc=$rc)"
exit "$rc"
