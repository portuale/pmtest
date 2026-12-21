#!/bin/bash
# Portage's `emerge` as a fixture oracle (backlog #49) -- in-container half.
#
# Stages the fixture tree (`stage.sh`), then runs every case in the atom
# list with BOTH Portage's `emerge` and portuale under the same staged
# environment, saving outputs + exit codes in the layout
# `differential-test-bed/compare/resolve-compare.py` already consumes:
#
#   <outdir>/real/<slug>.txt       Portage `emerge -p <args>`
#   <outdir>/portuale/<slug>.txt   portuale `emerge -p <args>`
#   <outdir>/meta.tsv              slug \t kind \t portage_rc \t ptl_rc
#
# Usage (from differential-test-bed/run/l0-fixture-oracle.sh):
#   in-container.sh <atomlist> <outdir>
#
# Atom list format: one case per line, shell words = emerge args
# (`--update dev-libs/paired`); `#` comments and blank lines skipped.

set -u

ATOMLIST=${1:?atom list path}
OUTDIR=${2:?output dir}
PORTAGE_EMERGE=/usr/sbin/emerge
PTL=/usr/local/bin/emerge
STAGE=/tmp/l0-fixture-oracle

export LC_ALL=C.UTF-8 TZ=UTC
umask 022

mkdir -p "$OUTDIR"/real "$OUTDIR"/portuale
: > "$OUTDIR/meta.tsv"
: > "$OUTDIR/run.log"

log() { printf '%s\n' "$*" | tee -a "$OUTDIR/run.log" ; }

# Portage pin: portuale mirrors PIN (differential-test-bed/run/l0-resolver.sh's own step),
# and Portage's --pretend output differs between patch releases, so a stale
# image must be upgraded before the cases run (the image's own config is
# still in place here; PORTAGE_REPOSITORIES comes after).
PIN=${L0_PORTAGE_PIN:-3.0.84-r1}
cur=$("$PORTAGE_EMERGE" --version 2>/dev/null | sed -n 's/^Portage \([0-9.]*\).*/\1/p')
if [ "$cur" != "${PIN%-r[0-9]*}" ]; then
  log "upgrading portage $cur -> $PIN"
  ACCEPT_KEYWORDS=~amd64 "$PORTAGE_EMERGE" -q "=sys-apps/portage-$PIN" >> "$OUTDIR/run.log" 2>&1 \
    && log "portage now $("$PORTAGE_EMERGE" --version 2>/dev/null | sed -n 's/^Portage \([0-9.]*\).*/\1/p')" \
    || log "!!! portage upgrade FAILED -- comparison is against $cur, not $PIN"
fi

log "staging the fixture tree"
"$(dirname "${BASH_SOURCE[0]}")/stage.sh" "$STAGE" >> "$OUTDIR/run.log" 2>&1 \
  || { log "!!! staging failed"; exit 2; }
FX="$STAGE/fixtures"

# The running root's installed set is what Portage's "The following installed
# packages are masked" check reads; replace the image's gentoo set with the
# fixture vdb so both roots agree even for a case with no BDEPEND (belt
# and braces alongside the PORTAGE_RUNNING_ROOT pin below). The portage
# upgrade above already installed 3.0.84-r1's code on disk; only its vdb
# entry disappears, which --pretend does not need.
rm -rf /var/db/pkg
cp -r "$FX/var/db/pkg" /var/db/pkg
if [ -f "$FX/var/lib/portage/world" ]; then
  mkdir -p /var/lib/portage
  cp "$FX/var/lib/portage/world" /var/lib/portage/world
fi

# PORTAGE_RUNNING_ROOT pinned to the same staged tree, matching
# portuale's own contract-test `fixture_env` fixture: without it, EAPI
# 7+ BDEPEND/IDEPEND resolution runs against the container's *actual* /
# for both Portage and portuale (neither of which has the staged testrepo
# configured there), not the fixture -- invisible until #53 added the
# first fixture-oracle case with a BDEPEND chain.
#
# FX_HOST_ROOTS=1 switches to the *host-exact* shape: ROOT=/ with the
# fixture tree as PORTAGE_CONFIGROOT only. Portage's `create_trees`
# (portage/__init__.py:497-529) equates the running root with the target
# root only when `ROOT == "/"`; with the default `ROOT=$FX` Portage resolves
# BDEPEND against a second tree at the container's `/`, and a slot-op
# cascade splits across both (B0b; `differential-test-bed/findings/l0.md` "#68/#72 B0b",
# "#71 S0"). The target root's vdb/world are the fixture copies written
# just above, so `/` carries the same installed set. Used by the
# slotop matrix run (`FX_SLOTOP_BDEP=1 FX_HOST_ROOTS=1 ...`); every
# other atomlist keeps the default.
#
# FX_HOST_RUNNING_ROOT=1 drops the `PORTAGE_RUNNING_ROOT=$FX` pin above
# (unsets it): portuale's running root is then the container's real `/`
# -- exactly where Portage (which has no such variable -- it is
# portuale-only, see `running_root_from_env`) always resolved `BDEPEND`/
# `IDEPEND`/`DEPEND` under a non-`/` ROOT. The target root's vdb/world
# are the fixture copies written just above AND `/var/db/pkg` carries
# the same fixture copy, so both roots resolve the same trees; only the
# profile differs (host vs fixture), which is precisely the cross-root
# USE paint backlog #242 Slice D pins (the blk0 missed line). Used by
# the main atomlist only; every other list keeps the pin (single-root
# portuale there, whose `to`-suffix adds the comparator ignores).
if [ "${FX_HOST_ROOTS:-}" = 1 ]; then
  export PORTAGE_CONFIGROOT="$FX" ROOT="/" PORTAGE_RUNNING_ROOT="/" DISTDIR="$FX/distfiles"
elif [ "${FX_HOST_RUNNING_ROOT:-}" = 1 ]; then
  export PORTAGE_CONFIGROOT="$FX" ROOT="$FX" DISTDIR="$FX/distfiles"
  unset PORTAGE_RUNNING_ROOT
else
  export PORTAGE_CONFIGROOT="$FX" ROOT="$FX" PORTAGE_RUNNING_ROOT="$FX" DISTDIR="$FX/distfiles"
fi
# Hide the image's own repository configuration: with PORTAGE_REPOSITORIES
# set, Portage parses exactly this INI text and ignores repos.conf on disk
# (portage/repository/config.py::load_repository_config).
export PORTAGE_REPOSITORIES="$(cat "$FX/etc/portage/repos.conf/repos.conf")"
# Portage's `_serialize_tasks`/`_display_autounmask` iterate plain `set`s, so
# its order is PYTHONHASHSEED-randomised for order-independent pairs; the
# L0 bed pins it and so does this one.
export PYTHONHASHSEED=0

slug() { printf '%s' "$*" | tr -c 'A-Za-z0-9._-' '_' ; }

{
  echo "date_utc	$(date -u +%FT%TZ)"
  echo "portuale_bin	$($PTL --help 2>&1 | head -1 | tr -d '\r' || true)"
  echo "real_portage	$($PORTAGE_EMERGE --version 2>/dev/null | head -1)"
  echo "portage_pin	$PIN"
  echo "staged_at	$FX"
} > "$OUTDIR/fingerprint.tsv"

log "running fixture-oracle cases"
n=0
while IFS= read -r line || [ -n "$line" ]; do
  line=${line%%#*}; line=$(printf '%s' "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  [ -z "$line" ] && continue
  read -r -a args <<< "$line"
  s=$(slug "$line")
  timeout 600 "$PORTAGE_EMERGE" -p --color=n "${args[@]}" > "$OUTDIR/real/$s.txt" 2>&1 ; rrc=$?
  timeout 600 "$PTL"  -p --color=n "${args[@]}" > "$OUTDIR/portuale/$s.txt" 2>&1 ; prc=$?
  printf '%s\t%s\t%s\t%s\n' "$s" "case" "$rrc" "$prc" >> "$OUTDIR/meta.tsv"
  log "  $line  (Portage rc=$rrc  ptl rc=$prc)"
  n=$((n+1))
done < "$ATOMLIST"

log "done: $n case(s) -> $OUTDIR"
