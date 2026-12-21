#!/bin/bash
# L2 -- portuale as builder: build the atom list from source with BOTH
# package managers (`--buildpkgonly`), structurally validate every
# portuale archive, diff it against the portage-built sibling, then
# cross-install: Portage merges the PORTUALE-built set (candidate)
# and the PORTAGE-built set (reference) into two identical fresh
# containers, and the resulting $ROOT + VDB snapshots are diffed.
#
#   differential-test-bed/run/l2-portuale-builder.sh [atomlist]      (default l1-merge.txt)
#   differential-test-bed/run/l2-portuale-builder.sh differential-test-bed/atomlists/l1-porttest.txt
#
# Env: PORTTEST_IMAGE, PORTTEST_PODMAN,
#      L2_MODE=strict|payload-tolerant  (default strict; the real set
#          wants payload-tolerant -- compiled bytes legitimately differ)
#      L2_BINPKG_FORMAT=gpkg|xpak  (default gpkg; xpak builds with
#          BINPKG_FORMAT=xpak into separate `_l2-pkgcache-*-xpak` dirs and
#          grades them with compare/xpak_diff.py; #326 S5)
#      L2_REBUILD=1 (wipe the two pkgcaches), L2_SKIP_BUILD=1 (reuse),
#      L2_JOBS, L2_SKIP_PORTAGE_UPGRADE, L2_KEEP_UNKNOWN=1 (report-only)
#      L2_STALECACHE=1 (stale the porttest/docs entry: wrong _md5_ +
#      a DESCRIPTION sentinel; #46 S4)
#      L2_CACHELESS=1 (delete the porttest overlay's committed
#          metadata/md5-cache in both build containers, so the ebuild
#          fallback -- Portage depcache / portuale C2+C3 -- is what
#          produces the metadata; #41 C3's variant)
#
# Exit: 0 green (every finding known/adjudicated), 1 unexplained
#       finding(s), 2 setup error.

set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/lib.sh"

ATOMLIST=$(realpath -e "${1:-$TEST_DIR/atomlists/l1-merge.txt}" 2>/dev/null) \
  || { echo "atom list not found" >&2; exit 2; }
case $ATOMLIST in
  "$TEST_DIR"/*) REL_ATOMLIST="/TEST/${ATOMLIST#"$TEST_DIR"/}" ;;
  *) echo "atom list must live under $TEST_DIR/" >&2; exit 2 ;;
esac

MODE=${L2_MODE:-strict}
case $MODE in strict|payload-tolerant) ;; *) echo "L2_MODE must be strict|payload-tolerant" >&2; exit 2 ;; esac

FORMAT=${L2_BINPKG_FORMAT:-gpkg}
case $FORMAT in
  gpkg) SFX=""; BINPAT='*.gpkg.tar'; BINEXT='.gpkg.tar' ;;
  xpak) SFX="-xpak"; BINPAT='*.xpak'; BINEXT='.xpak' ;;
  *) echo "L2_BINPKG_FORMAT must be gpkg|xpak" >&2; exit 2 ;;
esac
PKG_PORTAGE="$LOGS_DIR/_l2-pkgcache-portage$SFX"
PKG_PORTUALE="$LOGS_DIR/_l2-pkgcache-portuale$SFX"
DISTFILES="$LOGS_DIR/_l2-distfiles"
RUN="l2-$(timestamp)"
OUT="$LOGS_DIR/$RUN"
mkdir -p "$OUT" "$PKG_PORTAGE" "$PKG_PORTUALE" "$DISTFILES"
ln -sfn "$RUN" "$LOGS_DIR/l2-latest"

ensure_pm_built "$OUT"
ensure_image

[ "${L2_REBUILD:-0}" = 1 ] && { echo ">>> L2_REBUILD: wiping the pkgcaches"; rm -rf "${PKG_PORTAGE:?}"/* "${PKG_PORTUALE:?}"/*; }

PORTTEST_OVL="$TEST_DIR/images/overlay/porttest"
ovl_mount=()
[ -d "$PORTTEST_OVL/porttest" ] && ovl_mount=(-v "$PORTTEST_OVL:/porttest-overlay:ro")

UNEXPLAINED=0
KNOWN_HITS=0

# finding lines that are a filed portuale producer gap, not a regression
# (ids match differential-test-bed/findings/l2.md; delete an entry when its gap is fixed).
# The `l2-gpkg-metadata-members`/`l2-pkgindex-eapi-missing` rows are gone
# (#39, 2026-09-13): the archive metadata and `Packages` stanza now match
# Portage, archive diffs are `hard=0 soft=0`, and the merged VDB is clean.
KNOWN_FINDINGS=(
  # `porttest/setuid`'s three byte-identical binaries share one build-id;
  # which name the shared `.build-id/e0/2277…` links target depends on
  # `estrip`'s `___parallel` traversal order. Portage disagrees with itself
  # (oracle `pt-setuid`, a later real L2 build `pt-sticky`), so this one
  # link pair is the only ungradable row (#38 S0/S2).
  "l2-gpkg-dostrip-splitdebug|usr/lib/debug/\.build-id/e0/2277.*: a=.*b="
)

classify_file() {  # <label> <findings-file>
  local label=$1 f=$2 line id kid pat
  [ -s "$f" ] || return 0
  while IFS= read -r line; do
    case $line in
      "[UNEXPLAINED]"*|"gpkg-diff:"*|"gpkg-structure"*|"xpak-diff:"*|"xpak-structure"*) continue ;;
      "[outer-name]"*|"[payload]"*) continue ;;   # informational (soft)
    esac
    case $line in
      "["*) : ;; *) continue ;;
    esac
    id=""
    for k in "${KNOWN_FINDINGS[@]}"; do
      kid=${k%%|*}; pat=${k#*|}
      if printf '%s\n' "$line" | grep -qE "$pat"; then id=$kid; break; fi
    done
    if [ -n "$id" ]; then
      echo "[known:$id] $label: $line" >> "$OUT/classification.txt"
      KNOWN_HITS=$((KNOWN_HITS + 1))
    else
      echo "[UNEXPLAINED] $label: $line" >> "$OUT/classification.txt"
      UNEXPLAINED=$((UNEXPLAINED + 1))
    fi
  done < <(grep -E '^\[' "$f" || true)
}
: > "$OUT/classification.txt"

# --- build ---------------------------------------------------------------
if [ "${L2_SKIP_BUILD:-0}" != 1 ]; then
  echo ">>> building the set with Portage (archive-only) -> $PKG_PORTAGE"
  "$PODMAN" run --rm --name "porttest-l2-build-portage-$$" \
    --security-opt seccomp=unconfined --cgroups=enabled --cgroupns=private \
    -v "$TEST_DIR:/TEST:ro" -v "$PKG_PORTAGE:/pkgs" -v "$DISTFILES:/distfiles" \
    "${ovl_mount[@]}" \
    -e PKGDIR=/pkgs -e DISTDIR=/distfiles \
    ${MIRROR_ENV[@]+"${MIRROR_ENV[@]}"} \
    -e "L2_JOBS=${L2_JOBS:-1}" \
    -e "L2_SKIP_PORTAGE_UPGRADE=${L2_SKIP_PORTAGE_UPGRADE:-0}" \
    -e "L2_PORTAGE_PIN=${L2_PORTAGE_PIN:-3.0.84-r1}" \
    -e "L2_BUILD_MODE=${L2_BUILD_MODE:-bpkgonly}" \
    -e "L2_BINPKG_FORMAT=$FORMAT" \
    -e "L2_CACHELESS=${L2_CACHELESS:-0}" \
    -e "L2_STALECACHE=${L2_STALECACHE:-0}" \
    --entrypoint /bin/bash "$IMAGE" \
    /TEST/layers/l2/build-portage.sh "$REL_ATOMLIST" 2>&1 | tee "$OUT/build-portage.log"

  echo ">>> building the set with portuale (archive-only) -> $PKG_PORTUALE"
  podman_run_pm "porttest-l2-build-portuale-$$" \
    -v "$PKG_PORTAGE:/ref-pkgs:ro" -v "$PKG_PORTUALE:/pkgs" -v "$DISTFILES:/distfiles" \
    "${ovl_mount[@]}" \
    -e PKGDIR=/pkgs -e DISTDIR=/distfiles \
    ${MIRROR_ENV[@]+"${MIRROR_ENV[@]}"} \
    -e "L2_JOBS=${L2_JOBS:-1}" \
    -e "L2_SKIP_PORTAGE_UPGRADE=${L2_SKIP_PORTAGE_UPGRADE:-0}" \
    -e "L2_PORTAGE_PIN=${L2_PORTAGE_PIN:-3.0.84-r1}" \
    -e "L2_BUILD_MODE=${L2_BUILD_MODE:-bpkgonly}" \
    -e "L2_BINPKG_FORMAT=$FORMAT" \
    -e "L2_CACHELESS=${L2_CACHELESS:-0}" \
    -e "L2_STALECACHE=${L2_STALECACHE:-0}" \
    --entrypoint /bin/bash "$IMAGE" \
    /TEST/layers/l2/build-portuale.sh "$REL_ATOMLIST" 2>&1 | tee "$OUT/build-portuale.log"
else
  echo ">>> L2_SKIP_BUILD: reusing $(find "$PKG_PORTAGE" -name "$BINPAT" | wc -l) portage + $(find "$PKG_PORTUALE" -name "$BINPAT" | wc -l) portuale archives"
fi

# --- structural validation ----------------------------------------------
echo ">>> $FORMAT structure over both pkgdirs"
if [ "$FORMAT" = xpak ]; then
  STRUCTURE=(python3 "$TEST_DIR/compare/xpak_diff.py" --structure)
  DIFFER=(python3 "$TEST_DIR/compare/xpak_diff.py")
else
  STRUCTURE=("$TEST_DIR/compare/gpkg-structure.sh")
  DIFFER=("$TEST_DIR/compare/gpkg-diff.sh")
fi
set +e
"${STRUCTURE[@]}" --dir "$PKG_PORTAGE" --packages > "$OUT/structure-portage.txt" 2>&1
rc_p=$?
"${STRUCTURE[@]}" --dir "$PKG_PORTUALE" --packages > "$OUT/structure-portuale.txt" 2>&1
rc_u=$?
set -e
classify_file "structure-portage" "$OUT/structure-portage.txt"
classify_file "structure-portuale" "$OUT/structure-portuale.txt"

# --- archive-vs-archive pairs -------------------------------------------
echo ">>> $FORMAT diff portage-built vs portuale-built per atom"
: > "$OUT/archive-diffs.txt"
while IFS= read -r line || [ -n "$line" ]; do
  atom=${line%%#*}; atom=$(printf '%s' "$atom" | tr -d '[:space:]')
  [ -n "$atom" ] || continue
  cat=${atom%%/*}; pn=${atom#*/}
  a=$(find "$PKG_PORTAGE/$cat" -name "$pn-*$BINEXT" 2>/dev/null | LC_ALL=C sort | head -1 || true)
  b=$(find "$PKG_PORTUALE/$cat" -name "$pn-*$BINEXT" 2>/dev/null | LC_ALL=C sort | head -1 || true)
  pair_out="$OUT/archive-$cat-$pn.txt"
  {
    echo "### $atom"
    echo "portage : ${a:-MISSING}"
    echo "portuale: ${b:-MISSING}"
  } > "$pair_out"
  if [ -n "$a" ] && [ -n "$b" ]; then
    set +e
    "${DIFFER[@]}" --mode "$MODE" "$a" "$b" >> "$pair_out" 2>&1
    set -e
    cat "$pair_out" >> "$OUT/archive-diffs.txt"
    classify_file "archive-diff:$atom" "$pair_out"
  else
    echo "[UNEXPLAINED] archive-diff:$atom: archive missing (portage='$a' portuale='$b')" >> "$OUT/classification.txt"
    UNEXPLAINED=$((UNEXPLAINED + 1))
  fi
done < "$ATOMLIST"

# --- cross-install: Portage consumes the portuale-built set --------
consume() {  # <label> <pkgdir> <portage|portuale>
  local label=$1 pkgdir=$2 pm=$3
  echo ">>> cross-install $label: $pm merges $(basename "$pkgdir")"
  podman_run_pm "porttest-l2-$label-$$" \
    -v "$pkgdir:/pkgs:ro" \
    -e PKGDIR=/pkgs \
    -e "L1_SKIP_PORTAGE_UPGRADE=${L2_SKIP_PORTAGE_UPGRADE:-0}" \
    --entrypoint /bin/bash "$IMAGE" \
    /TEST/layers/l1/consume.sh "$pm" "$REL_ATOMLIST" "/TEST/logs/$RUN/$label"
}
consume ref  "$PKG_PORTAGE"  portage
consume cand "$PKG_PORTUALE" portage
consume ctrl "$PKG_PORTAGE"  portuale

echo ">>> normalising"
for d in ref cand ctrl; do python3 "$TEST_DIR/compare/normalize.py" "$OUT/$d" >/dev/null; done

TOL=()
[ "$MODE" = payload-tolerant ] && TOL=(--tolerate-payload)
echo ">>> diffing ref vs cand"
set +e
python3 "$TEST_DIR/compare/diff.py" --layer l2 "${TOL[@]}" \
  "$OUT/ref" "$OUT/cand" "$TEST_DIR/compare/known-divergences.yaml" \
  | tee "$OUT/cross-install.txt"
rc_diff=${PIPESTATUS[0]}
set -e
echo ">>> control diff (portuale consumes the portage-built set)"
set +e
python3 "$TEST_DIR/compare/diff.py" --layer l2 "${TOL[@]}" \
  "$OUT/ref" "$OUT/ctrl" "$TEST_DIR/compare/known-divergences.yaml" \
  > "$OUT/control.txt" 2>&1
rc_ctrl=$?
set -e

# --- report --------------------------------------------------------------
{
  echo "# L2 report -- portuale as builder"
  echo
  echo "atoms   : $REL_ATOMLIST"
  echo "format  : $FORMAT"
  echo "mode    : $MODE"
  echo "dates   : $(date -u +%FT%TZ)"
  echo "portage : $PKG_PORTAGE ($(find "$PKG_PORTAGE" -name "$BINPAT" | wc -l) archives)"
  echo "portuale: $PKG_PORTUALE ($(find "$PKG_PORTUALE" -name "$BINPAT" | wc -l) archives)"
  echo
  echo "## structure"
  echo "  portage findings : $(grep -cE '^\[' "$OUT/structure-portage.txt" || true)"
  echo "  portuale findings: $(grep -cE '^\[' "$OUT/structure-portuale.txt" || true)"
  echo
  echo "## archive diffs (portage-built vs portuale-built)"
  grep -E "^$FORMAT-diff:" "$OUT/archive-diffs.txt" || true
  echo
  echo "## cross-install (Portage merges portuale-built)"
  sed -n '/^## summary/,/^$/p' "$OUT/cross-install.txt"
  echo "## control (portuale merges portage-built)"
  sed -n '/^## summary/,/^$/p' "$OUT/control.txt"
  echo
  echo "## classification"
  echo "  known (filed portuale producer gaps): $KNOWN_HITS"
  echo "  UNEXPLAINED                         : $UNEXPLAINED"
  echo "  cross-install diff rc               : $rc_diff"
  echo "  control diff rc                     : $rc_ctrl"
  echo
  if [ "$UNEXPLAINED" -gt 0 ]; then
    echo "## unexplained findings"
    grep '^\[UNEXPLAINED\]' "$OUT/classification.txt" || true
    echo
  fi
  if [ "$KNOWN_HITS" -gt 0 ]; then
    echo "## known findings (adjudicated, see differential-test-bed/findings/l2.md)"
    grep '^\[known:' "$OUT/classification.txt" | sort | uniq -c | sort -rn || true
    echo
  fi
} > "$OUT/l2-report.txt"
ln -sfn "$RUN/l2-report.txt" "$LOGS_DIR/l2-report.txt"

cat "$OUT/l2-report.txt"
rc=0
[ "$UNEXPLAINED" = 0 ] || rc=1
[ "$rc_diff" = 0 ] || rc=1
[ "$rc_ctrl" = 0 ] || rc=1
echo ">>> report: $OUT/l2-report.txt   (rc=$rc)"
exit "$rc"
