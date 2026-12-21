#!/bin/bash
# L0 -- resolver parity at real-tree scale.
#
# Builds portuale, runs `emerge -pv` for every entry in the atom list
# under both Portage and portuale inside a throwaway container, then
# diffs the merge lists / errors / exit codes on the host.
#
#   differential-test-bed/run/l0-resolver.sh [atomlist]
#
# Env: PORTTEST_IMAGE, PORTTEST_PODMAN, L0_SKIP_PORTAGE_UPGRADE,
#      L0_EMERGE_OPTS, L0_PORTUALE_OPTS, L0_PREPARE_PKGDIR  (see differential-test-bed/layers/l0/in-container.sh).
#
# Exit: 0 green, 1 unexplained divergences, 2 setup error.

set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/lib.sh"

ATOMLIST=$(realpath -e "${1:-$TEST_DIR/atomlists/l0-resolve.txt}" 2>/dev/null) \
  || { echo "atom list not found: ${1:-$TEST_DIR/atomlists/l0-resolve.txt}" >&2; exit 2; }
case $ATOMLIST in
  "$TEST_DIR"/*) REL_ATOMLIST="/TEST/${ATOMLIST#"$TEST_DIR"/}" ;;
  *) echo "atom list must live under $TEST_DIR/ (it is bind-mounted at /TEST)" >&2; exit 2 ;;
esac

RUN="l0-$(timestamp)"
OUT="$LOGS_DIR/$RUN"
mkdir -p "$OUT"
ln -sfn "$RUN" "$LOGS_DIR/l0-latest"

ensure_pm_built "$OUT"
ensure_image
run_options_stamp "$OUT" l0

echo ">>> running L0 probes in $IMAGE  (out: $OUT)"
podman_run_pm "porttest-l0-$$" \
  -e "L0_SKIP_PORTAGE_UPGRADE=${L0_SKIP_PORTAGE_UPGRADE:-0}" \
  -e "L0_SKIP_MULTI=${L0_SKIP_MULTI:-0}" \
  -e "L0_SKIP_INVARIANTS=${L0_SKIP_INVARIANTS:-0}" \
  -e "L0_PREPARE_PKGDIR=${L0_PREPARE_PKGDIR:-}" \
  -e "L0_EMERGE_OPTS=${L0_EMERGE_OPTS:--pv}" \
  -e "L0_PORTUALE_OPTS=${L0_PORTUALE_OPTS:-}" \
  -e "L0_PORTAGE_PIN=${L0_PORTAGE_PIN:-3.0.84-r1}" \
  --entrypoint /bin/bash "$IMAGE" \
  /TEST/layers/l0/in-container.sh "$REL_ATOMLIST" "/TEST/logs/$RUN"

echo ">>> comparing"
set +e
python3 "$TEST_DIR/compare/resolve-compare.py" "$OUT" "$TEST_DIR/compare/known-divergences.yaml"
rc=$?
# Expectation-free output invariants over portuale's own output
# (docs/second_python_copy_removal.md §1/§2); a violation fails the run.
python3 "$TEST_DIR/compare/check-invariants.py" "$OUT" | tee "$OUT/invariants.txt"
[ "${PIPESTATUS[0]}" = 0 ] || [ "$rc" != 0 ] || rc=1
set -e

ln -sfn "$RUN/l0-report.txt" "$LOGS_DIR/l0-report.txt"
ln -sfn "$RUN/l0-report.json" "$LOGS_DIR/l0-report.json"
echo ">>> report: $OUT/l0-report.txt   (rc=$rc)"
exit $rc
