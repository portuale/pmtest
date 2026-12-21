# `differential-test-bed/` — real-tree validation for portuale

Scaffolding for running `portuale` (and Portage's `emerge`) against a real
Gentoo tree inside container images.

Role (portuale charter, `../../portuale/docs/charter.md`): portuale is an
independent Gentoo package manager, not a Portage fork, and Portage is no
longer the oracle. Correctness is judged by the health properties, checked
by `pytests-contract-suite/health_checker.py` (see "L0 health" below). The
Portage-vs-portuale layers (L0 resolver, L0 fixture oracle, L1, L2, L3)
record where the two differ. They are a regression and comparison tool
that also helps Portage's development; a difference is not by itself a
portuale bug, and agreement with Portage is not a proof of correctness.

Two things live here:

1. **The legacy `/init` probes** (`scripts/`, `create-container.bash`) —
   ad-hoc reproducers from earlier slices, run in lexicographic order by
   the container's PID-1 `/init`.
2. **The test bed** (`run/`, `compare/`, `layers/`,
   `atomlists/`, `net/`, `images/`) — the portuale health check plus the
   structured Portuale-vs-Portage comparison described in
   [`docs/history/real-world-testing.md`](../docs/history/real-world-testing.md). Built
   slice by slice; **slice 1 = infra + L0**.

---

## The test bed

### Prerequisites

Check them all in one shot: `../scripts/check-prereqs.sh`.

- `podman` + `buildah`; root containers are fine (and preferred where
  they give a cleaner test — see the doc §1.10).
- The `localhost/test-portuale:latest` image:
  `sudo differential-test-bed/create-container.bash`. It bakes the pinned `gentoo` +
  `buildovl` repos, the `porttest` overlay skeleton
  (`images/overlay/porttest/`), and stable portage.
- Host: `python3` + `PyYAML`, and `dev-util/diffoscope` for L2 drill-down.
- `portuale` is built automatically by the `run/` orchestrators
  (`cargo build --release -p portuale`, plus the `emerge`/`ebuild`/`mrg`
  multicall symlinks).

### L0 health — the charter's properties on real-tree plans

```sh
differential-test-bed/run/l0-health.sh [atomlist]     # default atomlists/l0-resolve.txt
```

Portuale only; Portage is not run. For every atom list entry, inside the
container (so it can read the VDB), portuale plans with `emerge --pretend
-v --json` and `pytests-contract-suite/health_checker.py` checks the plan
for charter property 1 (dependencies hold), 2 (order is legal) and 3 (newest
visible versions, binary packages from the local binary index included, as far as
the plan's `options` let the run use them); a removal plan (`-C`, `--depclean`, `--prune`) is checked for
property 4 (linked libraries are kept).
`compare/health-report.py` summarises the findings per property and per
family. Green (exit 0) iff no plan portuale would run has a failure the
plan itself introduced; findings already present before the plan, cycle
notes and plans portuale refuses do not count. Exit 2 is a setup error.

Output: `differential-test-bed/logs/l0-health-<timestamp>/` (`plans/`,
`health.jsonl`, `health-report.txt`).

`compare/health-mutants.py --vdb VDB PLAN.json...` tests the checker
itself: it breaks clean plans on purpose and exits 1 when the checker
misses a mutant. Unit tests: `pytests-contract-suite/test_health_checker.py`.
The checker covers properties 1 to 4; property 5 (messages help) has no
checker yet.

`compare/check-world-mutants.py [--tree DIR] [--mrg PROGRAM...]` tests
`mrg --check-world --json` the same way: it breaks a copy of the fixture tree
(mask the best version, drop a keyword, raise a dependency bound, delete a
package, make an ebuild unreadable) and exits 1 when the check does not
report it, when a mutation changed no file, or when a harmless control mask
changes the result. Unit test: `pytests-contract-suite/test_check_world_mutants.py`.

`compare/world-crosscheck.py RESOLVER.json FAST.json [--check CHECK.jsonl]`
sets the resolver's `@world` plan, `mrg --plan-world --json` and
`mrg --check-world --json` side by side and labels each line `[judge]`
(version differs, a world atom the check calls unsatisfiable that a plan
holds, a resolver that refused a world the check finds clean, a consumer whose
stale slot-operator binding only one plan names: `stale-binding-fast-only` /
`stale-binding-resolver-only`, keyed by the consumer `cat/pkg`) or `[note]`
(a slot only one plan lists; the resolver's reinstalls counted apart). It
never fails by itself. `run/l0-health.sh` runs it for the default resolver
plan and for `--getbinpkg=n`, prints it as the report section "world
cross-check", and feeds the fast plan to the checker as `FAST_world`, whose
findings are shown but do not gate the run. Unit tests:
`pytests-contract-suite/test_world_crosscheck.py`.

### Installed-state health — what a real merge leaves behind

`health_checker.py --installed ROOT [--baseline BEFORE.jsonl]` checks the
system installed under ROOT (its VDB and its files) for properties 1 and 4:
every installed package's runtime and post-merge dependencies are matched, no
blocker matches, `REQUIRED_USE` holds, no slot holds two packages, and every
shared library an installed ELF file needs is found by the dynamic linker (a
preserved library is a file on disk, so it is found). A library installed
outside the search path is a `private-library` note, and files of an ABI the
system cannot run (a vendored ppc64 or arm library) are skipped. Order (2) and
newest version (3) are not checked here, because a final state does not record
them. On this host's real root (2376 packages) it takes about 30 s and reports
no failure.

`run/l1-merge-from-binpkg.sh` runs it inside each consumer container before
and after the merge (`layers/l1/consume.sh`), with the "before" findings as the
baseline, and `compare/health-state-report.py` lists what the merge introduced
at the end of `l1-report.txt`. A failure portuale introduced makes the run exit
1, so the merge-path safety gate (`l1-merge-gate.txt`) now reports health as
well as the diff against Portage; Portage's result is a control, and a failure
both sides introduce is marked as shared.

`compare/health-state-mutants.py ROOT` tests the check itself: it breaks a
copy of the VDB on purpose (drop a needed package, add a blocker, break a
`REQUIRED_USE`, put a second version in a slot, make an ELF file need a library
that is nowhere) and exits 1 if a mutant is not reported or a harmless change
is. Unit tests are in `pytests-contract-suite/test_health_checker.py`, and an
end-to-end one in `test_portuale.py` merges a package into a temporary root and
checks the result.

The L3 and L32 beds run the same check (`--installed /`, baseline taken
before the build or cell) inside each container; `run/l3-source-parity.sh` and
`run/l32-lifecycle.sh` grade what portuale introduced with
`compare/health-state-report.py`, with Portage's run as the control.

### L0 — resolver comparison at real-tree scale

```sh
differential-test-bed/run/l0-resolver.sh                       # full atom list
differential-test-bed/run/l0-resolver.sh differential-test-bed/atomlists/foo.txt
```

Runs `emerge -pv` for every entry in `atomlists/l0-resolve.txt` under
both Portage (`/usr/sbin/emerge`) and portuale
(`/usr/local/bin/emerge`) inside a throwaway container, then
`compare/resolve-compare.py` diffs the merge lists / USE / order /
errors / exit codes. Findings that match `compare/known-divergences.yaml`
are "explained"; the run is green iff none are unexplained **and**
`compare/check-invariants.py` finds no violation in portuale's own output
(the expectation-free checks from `pytests-contract-suite/output_invariants.py`, over each
probe's extra `--json`/`--tree`/`--quiet` runs, plus a zero
unparsed-dependency-token count, whose failure message also names the per-site counts (`site=n`) when portuale prints them; report in `invariants.txt`).

Output: `differential-test-bed/logs/l0-<timestamp>/` (raw `emerge` outputs, `meta.tsv`,
`fingerprint.tsv`, `l0-report.txt`, `l0-report.json`);
`differential-test-bed/logs/l0-report.txt` symlinks the latest.

Env: `L0_SKIP_PORTAGE_UPGRADE=1` (skip the `=sys-apps/portage-3.0.84-r1`
step), `L0_SKIP_MULTI=1` (skip the `@system`/`@world` whole-graph runs),
`L0_SKIP_INVARIANTS=1` (skip the extra portuale mode runs),
`L0_EMERGE_OPTS`, `PORTTEST_IMAGE`, `PORTTEST_PODMAN`.

`L0_PORTUALE_OPTS` (default empty) appends extra flags to portuale's
argv only — Portage's argv is unchanged, and empty leaves portuale's
argv byte-identical to the default run. Backlog #34's pubgrub comparison
mode uses `L0_PORTUALE_OPTS=--solver=pubgrub`; the `--tree`, `--quiet`
and `--json` invariant runs take the same options, so the invariants
read a pubgrub plan (backlog #731). A run records what it was asked to
do in `run-options.json` next to `pm.json` (which also carries the
binary's sha256); the grader reads the solver and whether `--usepkg` was
on from it. In `known-divergences.yaml`, `layer: l0` entries cover every
solver, `l0-pubgrub` ones only pubgrub runs, and `solver:` / `usepkg:`
narrow an entry further (backlog #726). The count mode grades with
`compare/resolve-compare.py --count-categories missing,extra,version,action,exit`,
which counts only the package-set/action findings against the
`l0-pubgrub` allowlist layer.

### L0 fixture comparison — Portage's `emerge` on the checked-in fixture tree

```sh
differential-test-bed/run/l0-fixture-oracle.sh        # differential-test-bed/atomlists/l0-fixture-oracle.txt
```

Stages a copy of `fixtures/` inside the container (absolute repo
locations, `PORTAGE_REPOSITORIES`, categories, per-ebuild Manifests, the
fixture vdb as the running root — 12 documented deltas in
`layers/l0-fixture-oracle/stage.sh`) and runs Portage's `emerge -p` and
portuale on the same cases through the same comparator as L0, against
`compare/known-divergences-fixture-oracle.yaml`. Real-execution-only:
no contract `CASES` entry, no Python mirror. Findings and their
adjudication: `differential-test-bed/findings/l0-fixture-oracle.md` (backlog #49).

### L1 — merge comparison from an identical prebuilt binpkg set

```sh
differential-test-bed/run/l1-merge-from-binpkg.sh                       # the default set
differential-test-bed/run/l1-merge-from-binpkg.sh differential-test-bed/atomlists/l1-porttest.txt   # synthetic edge cases
```

`atomlists/l1-porttest.txt` is the `porttest` synthetic set (§7 of
`docs/history/real-world-testing.md`) — nine fixtures each isolating one
merge-path behaviour (setuid/caps, hardlinks, symlink farm, `keepdir`,
`dodoc`, `INSTALL_MASK`, `pkg_*` phase markers, `splitdebug`, unicode
names). Live-mounted from `images/overlay/porttest/`, staged only when
the atom list has `porttest/` atoms — no image rebuild.

Portage builds `atomlists/l1-merge.txt` (+ deps) from source **once**,
into a persistent `differential-test-bed/logs/_l1-pkgcache/` `$PKGDIR`. Then Portage and
portuale each `emerge -k --getbinpkg --oneshot` that same `$PKGDIR` into their own
fresh container's `/`; `compare/snapshot.sh` captures exactly the merged
files + `/etc` + the VDB; `compare/normalize.py` strips the legitimately-
volatile bits (`BUILD_TIME`/`COUNTER`, `env_update` output, `.pyc`,
regenerated caches — see `normalize.md`); `compare/diff.py` emits typed
findings (`MISSING`/`MODE`/`OWNER`/`XATTR`/`SIZE`/`CONTENT`/`SYMLINK`/
`VDB:<file>`/`CONTENTS`, plus a non-fatal `MTIME` count). Green iff every
hard finding matches `known-divergences.yaml`.

Output: `differential-test-bed/logs/l1-<timestamp>/` (`portage.*` / `portuale.*` snapshots
+ merge logs, `l1-report.txt`, `l1-report.json`);
`differential-test-bed/logs/l1-report.txt` symlinks the latest.

Env: `L1_REBUILD=1` (wipe the pkgcache), `L1_SKIP_BUILD=1` (reuse it),
`L1_JOBS`, `L1_SKIP_PORTAGE_UPGRADE`, `PORTTEST_IMAGE`, `PORTTEST_PODMAN`.
`L1_CONSUME_REINSTALL=1` forces both PMs to re-merge the already-installed
set (the merge-path safety gate's glibc/bash cell);
`L1_CONSUME_INSTALL_MASK="<patterns>"` (opt-in, backlog #358) appends the
patterns to make.conf's `INSTALL_MASK` in both consumers before the merge,
so a reinstall deletes real files (doc trees only, e.g.
`"/usr/share/doc /usr/share/info /usr/share/man"`) and the gate sees the
stale-file bug class. The snapshot's path list always includes the
**pre-merge** `CONTENTS` paths of replaced or reinstalled packages
(copied to `<run>/<pm>.pre-contents/` before the merge), because a file
one PM deletes and the other keeps is in neither post-merge `CONTENTS`.

> **Image tip:** the image entrypoint is portuale's, so to ask the image for
> Portage's version run `podman run --rm --entrypoint /usr/bin/emerge
> localhost/test-portuale:latest --version`.

> **Do not pass `L1_SKIP_PORTAGE_UPGRADE=1` for L1.** The image's base
> portage (`3.0.81.3`) predates the VDB **consolidated `metadata` file**
> (`_consolidate_to_metadata_file`, `vartree.py`), which portuale mirrors
> because it targets `3.0.84-r1` (the version the image is pinned to). Skip
> the upgrade and every merged package shows a spurious
> `[VDB] …/metadata  present for portuale, absent for portage` finding —
> a reference-version artefact, not a portuale bug. (L0 is `--pretend`
> only, so `L0_SKIP_PORTAGE_UPGRADE=1` there is fine and faster.)

The reinstall + upgrade sub-cases are a slice-2 follow-up.

### L2 — portuale as builder (structure + cross-install)

```sh
differential-test-bed/run/l2-portuale-builder.sh differential-test-bed/atomlists/l1-porttest.txt   # fixture track, strict
L2_MODE=payload-tolerant L2_BUILD_MODE=deep \
  differential-test-bed/run/l2-portuale-builder.sh                               # real L1 set
```

Both package managers build the atom list from source into separate
fresh `$PKGDIR`s with a shared `DISTDIR`
(`layers/l2/build-portage.sh`, `layers/l2/build-portuale.sh`), then:
`gpkg-structure.sh --dir … --packages` validates every archive
(member set, inner roots, the stable metadata-key set, Manifest,
filename↔`BUILD_ID`, `Packages` stanza);
`gpkg-diff.sh --mode strict|payload-tolerant` diffs each
portage-built/portuale-built pair (outer layout, normalised metadata,
image paths/attrs, payload; strict = payload hard, for the
deterministic `porttest` fixtures); finally Portage merges the
portuale-built **candidate** and the portage-built **reference** into
two identical fresh containers (`layers/l1/consume.sh`), portuale
merges the portage-built set as the L1 **control**, and
`diff.py --layer l2 [--tolerate-payload]` compares the normalised
snapshots. `L2_BUILD_MODE=bpkgonly` (default) is archive-only
`--buildpkgonly`; `deep` builds+merges the dependency closure first
(Portage `-B` refuses unmerged deps).

Output: `differential-test-bed/logs/l2-<timestamp>/` (`structure-*.txt`,
`archive-<cat>-<pn>.txt`, `cross-install.txt`, `control.txt`,
`classification.txt`, `l2-report.txt`, `l2-report.json`);
`differential-test-bed/logs/l2-report.txt` symlinks the latest. Env: `L2_MODE`,
`L2_BUILD_MODE`, `L2_BINPKG_FORMAT=gpkg|xpak`, `L2_REBUILD`, `L2_SKIP_BUILD`, `L2_JOBS`,
`L2_SKIP_PORTAGE_UPGRADE`, `PORTTEST_*`.

Status (2026-09-13): the **fixture track is green modulo filed
producer gaps** — 0 unexplained structural/archive findings, 0
unexplained in the cross-install diff, control 0/0. The real set is
**blocked** on a systemic build-env gap (see
[`findings/l2.md`](findings/l2.md) `l2-bpkgonly-env`); all open
findings are filed there and adjudicated temporarily via
`known-divergences.yaml` (`layer: l2`, `owner: portuale-bug`).

Host-only self-tests (no container): `compare/test-gpkg-structure.sh`,
`compare/test-gpkg-diff.sh`, `compare/test-diff-tolerance.py`.

### L3 — source-build parity

L3 source-build comparison (`run/l3-source-parity.sh` + `layers/l3/build-and-merge.sh`)
builds one atom list from source under both PMs and diffs the snapshots.
The per-slice smoke is `atomlists/l3-smoke.txt` (tree, pv, dmidecode plus
glibc + bash — the two packages whose files every process maps, so the
smoke also covers the SOURCE half of the merge-path safety gate):

```sh
differential-test-bed/run/l3-source-parity.sh differential-test-bed/atomlists/l3-smoke.txt
```

About 15 min at `-j28` serial (≈9 min building, ≈5.5 min for the two
full-tree snapshots, run one after the other), `L3_PM=both`, no control pair. By default the two sides
now run concurrently (`L3_CONCURRENT=1`, one 6-core CCX half each, wall time ≈ max(side A, side B);
`L3_CONCURRENT=0` restores the old serial order), each at `-j${L3_JOBS:-1}` (smoke use: `L3_JOBS=12`). Effective build args resolve
as: env `L3_BUILD_ARGS` when set → else the atom list's `# l3-build-args:`
directive → else `--emptytree --oneshot --usepkg=n --color=n` (#280); the
smoke list carries `# l3-build-args: --oneshot --usepkg=n --color=n`
(deps come from the image, no `--emptytree`). Builds run on a tmpfs at
`/var/tmp/portage` (`L3_TMPFS=1`, size `L3_TMPFS_SIZE`, default `8g`:
measured peaks 3.1 GiB for `l3-core`, 0.9 GiB for the smoke; `L3_TMPFS=0` = disk); the mount needs `exec` because podman's
`--tmpfs` defaults to `noexec` and builds run configure scripts there
(#282). The image now ships Portage 3.0.84-r1 baked in
(`create-container.bash`, #281), so the layers' portage-upgrade blocks
are no-ops.

`net/up.sh` / `net/down.sh` (shared network + volumes) for the HTTP
binhost / `mrg` client. Designs, controls, deferred fixtures, risks,
and metrics: `docs/real-world-testing.md` §§2–8 (extracted from
`docs/history/real-world-testing.md`, whose §14 slice history and §1
methodology critique stay there).

### L31b — remote merge into a separate bare client (portuale #326 S8)

The two-container companion to `run/l31-remote-merge.sh` (l31, whose
candidate merges over a loopback sshd into a far ROOT inside the *same*
container). L31b is the cell portuale's S8a change needs: the server
installs and verifies its own binary on the client, which only a
separate bare machine can prove.

```sh
differential-test-bed/images/build-mrg-client.sh   # once: localhost/test-mrg-client:latest
differential-test-bed/run/l31b-two-container.sh                       # default atomlists/l31-s0.txt
L31B_SKIP_BUILD=1 differential-test-bed/run/l31b-two-container.sh     # reuse the shared _l31-pkgcache
```

What it proves: a `test-mrg-client` container (the nopy image asserted
at build time — bash ≥ 5.3, the §6 tool floor, sshd, NO portuale, NO
Python, NO repo mount, NO `/opt/bin`) is reached over a dedicated
podman network (created per run, removed on exit) and merged into its
own `/` through one `mrg --remote-binpkg` per atom — the same trial
path l31 uses for the same atom list, so the pkgcache
(`logs/_l31-pkgcache`) is shared with l31 and "the same gpkgs" is
literal. The client snapshot is diffed against Portage's consume
of those gpkgs with the same normalise/diff tooling and no allowlist.
Green iff 0 hard / 0 unexplained **and** the install-bin assertions in
`<run>/install-bin.txt` hold:

- first pass: exactly one `portuale-remote: install-bin 0` line, and
  the client holds `/usr/local/bin/portuale-<hash>` (`/opt/bin` is
  absent from the client image, so the D5 search deterministically
  lands there) with the server binary's SHA-256 and mode 0755;
- re-run against the same client: no `install-bin` line, same path,
  same digest, same inode/mtime.

Two bed-side orderings matter, both documented in the scripts: the
parity snapshot is taken after the *first* pass (the trial path
re-executes hooks on a re-merge, so a post-re-run snapshot would carry
both passes' `phase.log` lines), and the bed `INSTALL_MASK` is staged
in the client's `make.conf` by `layers/l31b/client-init.sh` (the
client merge resolves it from the client's own config, as Portage
Portage would; l31 gets this for free because its client and server
are one container).

Env: `PORTTEST_MRG_CLIENT_IMAGE` (default
`localhost/test-mrg-client:latest`), `L31B_SKIP_BUILD=1`,
`L31B_REBUILD=1` (wipes the *shared* `_l31-pkgcache`), `L31B_JOBS`,
`L31B_SINGLE=1` (one pass only; skips the re-run assertions),
`L31B_KEEP=1` (leave the client + network up for forensics),
`L1_SKIP_PORTAGE_UPGRADE`. Exit: 0 green, 1 divergence or assertion
failure, 2 setup error. Output: `differential-test-bed/logs/l31b-<timestamp>/`
(`reference.*` / `client.*` snapshots, per-atom `*.first/second.*`
mrg logs, `install-bin.txt`, `l31b-report.txt`);
`differential-test-bed/logs/l31b-report.txt` symlinks the latest.
The non-root (`--remote-portuale-dir`) and arch-mismatch
(`--remote-portuale-binary`) variants are unit-tested in portuale;
the bed cell covers the root login only.

### Z326 close-out — nopy / noportage builds vs Portage (portuale #326 Z)

```sh
differential-test-bed/run/z326-closeout.sh [--jobs N]
    [--skip-leg-a] [--skip-leg-b] [--skip-ref] [--skip-gate] [--skip-l31b]
    [--leg-a-dir <run>] [--leg-b-dir <run>]
```

- **(a) [nopy]** `nopy-build.sh --variant nopy --reinstall` over
  `atomlists/z326-nopy.txt` (eix, bash, the P0 probe ebuilds):
  `--buildpkg` (gpkg), `--usepkgonly` re-merge, xpak rebuild.
- **(b) [noportage]** the same over `atomlists/l1-merge-gate.txt`
  (glibc + bash). A phase-env audit (`compare/z326-audit.py`)
  asserts over both legs that `portuale-python` was the only
  interpreter any Portage helper invoked (census + live `ps`
  sampler + log scan; build-system python is allowed and counted).
- **(c) reference** Portage builds both lists from source in the
  normal image (`layers/z326/ref-build-merge-snapshot.sh`, the l1
  build path plus the same xpak step), then `normalize.py` +
  `diff.py` (strict, existing allowlist only) on vdb + installed
  files and `gpkg_diff.py --mode strict` per gpkg pair.
- Then **[gate]** (`l1-merge-from-binpkg.sh` on the gate list, plus
  `L1_SKIP_BUILD=1 L1_CONSUME_REINSTALL=1`) and **l31b**
  (`L31B_SKIP_BUILD=1 l31b-two-container.sh`).

Requires `GENTOO_MIRRORS="http://<eth0 IP>:8080"` (refused without
it). Output: `logs/z326-<timestamp>/` (`legs.tsv`, reference
snapshots, `diff-*` / `gpkg-*` / `audit-*` reports,
`z326-report.txt`); reference binpkgs persist in
`logs/_z326-pkgcache-{nopy,noportage}/`. Findings:
`findings/z326-closeout.md`. Exit: 0 green, 1 divergence/step
failure, 2 setup error.

`nopy-build.sh` options beyond P0: `--reinstall` (force rebuild +
re-merge of already-installed atoms), `NOPY_JOBS` (guest MAKEOPTS),
`NOPY_SNAPSHOT=1` (restricted merge snapshot for the (c) diff),
`NOPY_AUDIT=1` (audit capture). Env passthrough and the variant
images are unchanged from P0 (`NOPY_IMAGE` / `NOPORTAGE_IMAGE`,
`PM_BARE=1` mounts).

### Container mount modes (`PM_RELOCATED`, `PM_BARE`, `PM_NO_CHECKOUT`)

Every `run/` orchestrator mounts the PM through `run/lib.sh`'s
`pm_mounts` (one directory as the container's `/usr/local/bin`, the bed
itself at `/TEST`). What else is mounted is an env knob:

| mode | repo mount | checkout mount | proves |
|---|---|---|---|
| default | `$PM_REPO` at its host path | inside the repo mount when present | the standard gate shape |
| `PM_RELOCATED=1` | none (`bin/` comes from the binary's embedded copy, backlog #322) | `$PM_REPO/3rdparty/portage` only | the relocated binary, with the checkout available |
| `PM_BARE=1` | none | none (and no `PORTUALE_PORTAGE_CHECKOUT` in the container env) | full self-sufficiency: the [nopy]/[noportage] cells (backlog #326 P0) |
| `PM_NO_CHECKOUT=1` | `$PM_REPO` at its host path | masked with an empty dir (and `PORTUALE_PORTAGE_CHECKOUT` pinned to the masked path, so an operator override cannot silently defeat the mask) | the standard gate shape with no checkout — as if the tree had none (backlog #326 S9) |

`PM_BARE` wins over `PM_NO_CHECKOUT`, which wins over
`PM_RELOCATED`. The L1 merge gate runs green under
`PM_NO_CHECKOUT=1` from a tree *with* the checkout, and as-is from a
tree without it (a fresh clone, a worktree — the checkout is
gitignored).

Companion check: `portuale_phase_helpers_preflight` (`run/lib.sh`)
requires the checkout **only with
`PORTUALE_PYTHON_HELPERS=real`** (the D2 oracle handle, where
`bin_dir()` overlays `bin/` on the checkout's `bin/`); native runs
(the default) skip it. Combining `PM_NO_CHECKOUT=1` with `=real`
fails loud in the preflight instead of dying mid-merge.

```sh
PM_NO_CHECKOUT=1 differential-test-bed/run/l1-merge-from-binpkg.sh \
  differential-test-bed/atomlists/l1-merge-gate.txt
```

### Layout

```
run/          host orchestrators (l0-health.sh, l0-resolver.sh, l0-fixture-oracle.sh,
              l1-merge-from-binpkg.sh, l2-portuale-builder.sh,
              l3-source-parity.sh, l31-remote-merge.sh,
              l31b-two-container.sh, nopy-build.sh, z326-closeout.sh,
              lib.sh)
layers/l0/    in-container.sh — the per-atom probe driver
layers/l0-health/  in-container.sh — plan every atom, run health_checker.py
layers/l0-fixture-oracle/  stage.sh + in-container.sh (Portage emerge on fixtures)
layers/l1/    build.sh (Portage, from source) + consume.sh (one PM, merge + snapshot)
layers/l2/    build-portage.sh + build-portuale.sh (archive-only / deep)
layers/l3/    source-build comparison (build-and-merge.sh)
layers/l31/   consume-remote.sh (one-container remote merge over loopback sshd)
layers/l31b/  client-init.sh + server-merge.sh + client-snapshot.sh
              (two-container remote merge over a dedicated network)
layers/z326/  merged-snapshot-lib.sh (shared restricted snapshot) +
              ref-build-merge-snapshot.sh (reference from-source build
              + snapshot for the #326 Z close-out)
atomlists/    curated atom / package lists (incl. z326-nopy.txt)
compare/      health-report.py + health-mutants.py + check-world-mutants.py + world-crosscheck.py (L0 health), resolve-compare.py (L0), snapshot.sh + normalize.py + diff.py (L1/L2),
              gpkg-structure.sh + gpkg-diff.sh (L2), z326-audit.py (the #326 Z
              phase-env audit), test-*.sh, normalize.md,
              known-divergences.yaml, known-divergences-fixture-oracle.yaml
net/          up.sh / down.sh
images/       Containerfile material + overlay/porttest/ (incl. metadata/md5-cache)
              + mrg-client/ (the l31b bare-client recipe) + build-*.sh
logs/         run output (git-ignored)  — incl. _l1-pkgcache/, _l2-*
```

---

## The legacy `/init` probes

From the repo root:

```sh
podman run --rm --cgroups=enabled --cgroupns=private \
  --security-opt seccomp=unconfined \
  -v ./differential-test-bed/scripts:/TEST/scripts -v ./differential-test-bed/logs:/TEST/logs \
  -v "$PWD/target/release:/usr/local/bin" \
  localhost/test-portuale
```

- `/TEST/scripts` — executables run in lexicographic order by `/init`.
- `00-install-portage.sh` — upgrades the image's stable portage to
  `~amd64 =sys-apps/portage-3.0.84-r1` (the version portuale mirrors).
  Must stay lexicographically first.
- `10-config-dump.sh`, `20-real-compare.sh`, `31-…`, `40-…`, `42-…`,
  `43-…` — earlier-slice reproducers.

Inside the container you are `root` (user namespaces; uid 1000 outside).

A slice that adds or changes dependency grammar (slot, sub-slot, `:=`, `[use]`, `::repo`, blockers)
adds a row to `pytests-contract-suite/grammar_registry.py`: a resolvable and an unsatisfiable CASES
entry, both reached through a fixture ebuild's dependency string, plus Portage's wording and its depgraph.py line.
