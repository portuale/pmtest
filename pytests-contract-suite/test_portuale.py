"""Black-box test for the emerge/ebuild portuale skeleton (see
LLM/agent-context.md, "emerge/ebuild binary shape"). Tests the real compiled
CLI via symlinks in a PATH, exactly as it would be invoked in practice --
not by importing anything from the binary.

Also covers `ebuild`'s CLI-surface-recognition follow-up (see
crates/portuale/src/ebuild.rs/ebuild_options.rs): real ebuild
options (bin/ebuild's own argparse setup) and real ebuild commands
(doebuild()'s own validcommands list) are recognized and accepted as a
still-a-no-op dry-run stub, while genuinely invalid input (an
unrecognized option, a bad filename, an unrecognized command, or
missing required args) is now rejected with a specific message and a
real exit code -- unlike `emerge --pretend`, `ebuild` has no Python
reference implementation to contract-test against, since it has no
real behavior to keep in sync between two implementations; this file
is the only test surface for it.
"""

import ctypes
import getpass
import os
import shutil
import signal
import subprocess
import tarfile
from pathlib import Path
from conftest import (
    configroot_updates_dirs,
    fixtures_copytree_ignore,
    repos_pin_absolute,
    repos_pin_text,
    seed_updates_record,
    with_other_running_root,
    write_repo_categories,
)

import pytest

from pretend_preamble import strip_pretend_preamble, strip_zero_size_suffix

FIXTURES_ROOT = str(Path(__file__).resolve().parents[1] / "fixtures")


# Portage `_emerge/post_emerge.py` -> `util/_info_files.py::chk_updated_info_files`
# (backlog #176): after a merge that changed the vdb, with
# `/usr/bin/install-info` present and no info dir to regenerate, Portage prints
# a bare newline then ` * GNU info directory index is up-to-date.` on stdout
# (`_info_files.py:29-32`); `--quiet-build` does not suppress it. These are
# the only non-`>>>` lines the quiet-build pins below may see.
_POST_EMERGE_INFO_LINES = frozenset({"", " * GNU info directory index is up-to-date."})

# The merged `usr/share/penvbuildpkg/flags` file's expected content: the
# `penv-buildflags` env file's values (backlog #95 -- CC/CXX/AR/RUSTFLAGS
# are Portage's toolchain selectors the old BUILD_VARS filter dropped,
# ENV_UNSET is the incremental fold's observable value).
PENVBUILDPKG_FLAGS = (
    "CFLAGS=-Os -march=fixturepkgenv\n"
    "MAKEOPTS=-j7\n"
    "CC=fixture-cc\n"
    "CXX=fixture-cxx\n"
    "AR=fixture-ar\n"
    "RUSTFLAGS=-C target-cpu=fixturepkg\n"
    "ENV_UNSET=PENV_UNSET\n"
)


def _fixture_env():
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = FIXTURES_ROOT
    return env


def test_dispatch_via_symlink_emerge(portuale_binary, tmp_path):
    """Exercises Portage's `emerge --pretend` resolution (see
    test_emerge_pretend_contract.py for full coverage of the outcomes);
    here the point is that the symlink-dispatched binary reaches it at
    all. Direct invocation cannot enter the suite's repos.conf filter
    namespace, so the repo set is pinned via `PORTAGE_REPOSITORIES`
    (the bypass-plus-pin shape from the title tests) -- otherwise the
    host repo set joins the run and its unrecorded updates files fire
    the global-updates block here."""
    emerge_link = tmp_path / "emerge"
    emerge_link.symlink_to(portuale_binary)
    env = _fixture_env()
    env["PORTAGE_REPOSITORIES"] = repos_pin_text(env["PORTAGE_CONFIGROOT"])
    result = subprocess.run(
        [str(emerge_link), "--pretend", "dev-libs/newpkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert strip_pretend_preamble(result.stdout).strip() == f'[ebuild  N     ] dev-libs/newpkg-1.0 to {FIXTURES_ROOT}'


RPM_REFUSAL = (
    "ebuild: rpm is not supported by portuale (no rpmbuild integration); "
    "use \"package\" for a binary package\n"
)


def test_dispatch_via_symlink_ebuild(portuale_binary, tmp_path):
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(portuale_binary)
    result = subprocess.run(
        [str(ebuild_link), "foo-1.0.ebuild", "rpm"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == RPM_REFUSAL


def test_dispatch_via_path_lookup_by_bare_name(portuale_binary, tmp_path):
    """The real-world usage pattern: PATH contains a directory of applet
    symlinks, and the applet is invoked by bare name. Proves the binary is
    a drop-in for tooling that calls `emerge`/`ebuild` directly."""
    (tmp_path / "emerge").symlink_to(portuale_binary)
    (tmp_path / "ebuild").symlink_to(portuale_binary)
    env = _fixture_env()
    env["PATH"] = f"{tmp_path}{os.pathsep}{env.get('PATH', '')}"
    # Direct invocation cannot enter the filter namespace: pin the repo
    # set (see the symlink test above), or the host updates fire here.
    env["PORTAGE_REPOSITORIES"] = repos_pin_text(env["PORTAGE_CONFIGROOT"])

    result = subprocess.run(
        ["emerge", "--pretend", "dev-libs/newpkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert strip_pretend_preamble(result.stdout).strip() == f'[ebuild  N     ] dev-libs/newpkg-1.0 to {FIXTURES_ROOT}'


def test_explicit_arg_fallback_dispatch(portuale_binary):
    """Invoked under its own name (no symlink), the binary still dispatches
    via an explicit first argument, busybox-style, so it's testable and
    usable without setting up symlinks."""
    result = subprocess.run(
        [str(portuale_binary), "ebuild", "foo-1.0.ebuild", "rpm"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == RPM_REFUSAL


def test_no_applet_prints_the_applet_list(portuale_binary):
    """A bare `portuale` (no symlink, no applet name) lists the applets
    and exits 0 -- busybox-style -- rather than erroring."""
    result = subprocess.run(
        [str(portuale_binary)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout.startswith("portuale: a multicall binary")
    assert "Applets:" in result.stdout
    stripped = [line.strip() for line in result.stdout.splitlines()]
    for name in ("emerge", "ebuild", "mrg"):
        row = next(line for line in stripped if line.startswith(name + " "))
        description = row.split(None, 1)[1]
        assert len(description) < 120, (name, len(description))


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_flag_prints_the_applet_list(portuale_binary, flag):
    result = subprocess.run(
        [str(portuale_binary), flag], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert result.stdout.startswith("portuale: a multicall binary")
    assert "   emerge   " in result.stdout
    assert "   ebuild   " in result.stdout
    assert "   mrg      " in result.stdout


def test_unrecognized_applet_fails_clearly(portuale_binary):
    result = subprocess.run(
        [str(portuale_binary), "frobnicate"], capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert 'unrecognized applet "frobnicate"' in result.stderr


def test_mrg_dispatch_via_symlink(mrg_binary, fixture_env):
    """`mrg` dispatches through the same symlink machinery as
    `emerge`/`ebuild`, then hands its parsed/translated argv to portuale's
    own emerge codepath: `--pretend dev-libs/newpkg` resolves and prints
    the exact `[ebuild  N     ] ...` line Portage pretend emits."""
    result = subprocess.run(
        [str(mrg_binary), "--pretend", "dev-libs/newpkg"],
        capture_output=True,
        text=True,
        check=True,
        env=fixture_env,
    )
    assert result.returncode == 0
    assert "[ebuild  N     ] dev-libs/newpkg-1.0" in result.stdout


def test_mrg_runs_the_emerge_codepath(mrg_binary, emerge_binary, fixture_env):
    """A real muddle-style invocation (bundled flag, value option,
    repeatable exclude, atom) is byte-identical through the `mrg` and
    `emerge` applets: clap translates to canonical long-form argv, the
    emerge codepath resolves, and the two cannot drift."""
    args = [
        "-k",
        "--jobs=4",
        "--color",
        "n",
        "--exclude",
        "cat/a",
        "--exclude",
        "cat/b",
        "-p",
        "dev-libs/newpkg",
    ]
    mrg = subprocess.run(
        [str(mrg_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    emerge = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert mrg.returncode == emerge.returncode == 0
    assert mrg.stdout == emerge.stdout
    assert "[ebuild  N     ] dev-libs/newpkg-1.0" in mrg.stdout


def test_mrg_forwards_rebuild_and_usepkg_exclude(mrg_binary, emerge_binary, fixture_env):
    """Plan #347 S8 (347-MRG): `mrg` accepts `--rebuild-exclude`,
    `--rebuild-ignore` and `--usepkg-exclude` (repeatable atom lists,
    `action: "append"` in Portage `_emerge/main.py`) and forwards one
    `--long=<value>` per occurrence to the emerge codepath, so the run
    is byte-identical through both applets (exit code included)."""
    args = [
        "--rebuild-exclude",
        "cat/a",
        "--rebuild-ignore",
        "cat/b",
        "--usepkg-exclude",
        "cat/c",
        "-p",
        "dev-libs/newpkg",
    ]
    mrg = subprocess.run(
        [str(mrg_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    emerge = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert mrg.returncode == emerge.returncode == 0
    assert mrg.stdout == emerge.stdout
    assert "[ebuild  N     ] dev-libs/newpkg-1.0" in mrg.stdout


def test_mrg_solver_selects_the_resolution_backend(mrg_binary, emerge_binary, fixture_env):
    """`--solver=` is portuale-only (Portage emerge has none): `mrg` parses
    exactly portage/pubgrub and forwards `--solver=<value>` to the
    emerge codepath, which resolves with that backend. Both agree on
    the trivial fixture; anything else is a clap usage error (exit 2)."""
    for solver in ("portage", "pubgrub"):
        args = ["--pretend", f"--solver={solver}", "dev-libs/newpkg"]
        mrg = subprocess.run(
            [str(mrg_binary), *args],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        emerge = subprocess.run(
            [str(emerge_binary), *args],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        assert mrg.returncode == emerge.returncode == 0, solver
        assert mrg.stdout == emerge.stdout, solver
        assert "[ebuild  N     ] dev-libs/newpkg-1.0" in mrg.stdout, solver
    bad = subprocess.run(
        [str(mrg_binary), "--pretend", "--solver=sat", "dev-libs/newpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert bad.returncode == 2


def test_solver_backends_share_the_visibility_filter(emerge_binary, fixture_env):
    """The PubGrub bridge resolves from the same visibility-filtered
    pool as the backtracking walk: `dev-libs/maskedpkg` is `~amd64`-only
    (invisible under the fixture's `ACCEPT_KEYWORDS=amd64`), so every
    backend refuses it with no `[ebuild` line, while a visible package
    still resolves everywhere."""
    for solver in ("portage", "pubgrub"):
        masked = subprocess.run(
            [str(emerge_binary), "--pretend", f"--solver={solver}", "dev-libs/maskedpkg"],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        assert masked.returncode != 0, solver
        assert "[ebuild" not in masked.stdout, solver
        visible = subprocess.run(
            [str(emerge_binary), "--pretend", f"--solver={solver}", "dev-libs/newpkg"],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        assert visible.returncode == 0, solver
        assert "[ebuild  N     ] dev-libs/newpkg-1.0" in visible.stdout, solver


def test_solver_backends_report_engine_native_conflicts(emerge_binary, fixture_env):
    """H.15a (engine-native failure text): an unsatisfiable target under
    `--solver=pubgrub` renders the walk's own slot-conflict report --
    backlog #434: when the walk fails too, its report stands in for the
    engine text, so pubgrub prints Portage's slot-conflict block and merge
    rows byte-identically to the default path. The removed resolvo backend
    had its own conflict text; it died with the engine. Both remaining
    paths name the conflicted packages and exit 1."""
    pubgrub = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=pubgrub", "dev-libs/slotconfgroup"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert pubgrub.returncode == 1
    # Backlog #434: when the walk fails too, its report stands in for the engine text, so
    # `--solver=pubgrub` prints Portage's slot-conflict block and merge rows.
    portage = subprocess.run(
        [str(emerge_binary), "--pretend", "dev-libs/slotconfgroup"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert portage.returncode == 1
    assert "dev-libs/slotconflicttarget" in pubgrub.stdout + pubgrub.stderr
    assert pubgrub.stdout == portage.stdout
    assert pubgrub.stderr == portage.stderr


def test_solver_backends_report_matched_blockers(emerge_binary, fixture_env):
    """H.15c (blockers): blocker atoms met in a solved bridge plan are
    matched by the shared walk-path `resolve_blockers` and rendered
    byte-identically to the walk. A weak merge-vs-merge block (`B`, rc 1
    since #68 S2) and a strong block against installed `samepkg` that no
    walked node pulls in (`b`, rc 0 since #68 S3; Portage 3.0.82.2 oracle
    2026-09-16)."""
    portage_graph = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=portage", "dev-libs/graphblockerparent"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    pubgrub_graph = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=pubgrub", "dev-libs/graphblockerparent"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert portage_graph.returncode == 1
    assert pubgrub_graph.returncode == 1
    assert pubgrub_graph.stdout == portage_graph.stdout
    assert (
        '[blocks B      ] dev-libs/blockerpartnerpkg ("dev-libs/blockerpartnerpkg"'
        " is soft blocking dev-libs/weakblockerpkg-1.0)" in pubgrub_graph.stdout
    )

    # The `!!` removal is only allowed off the running root (#1183).
    fixture_env = with_other_running_root(fixture_env)
    for solver in ("portage", "pubgrub"):
        result = subprocess.run(
            [str(emerge_binary), "--pretend", f"--solver={solver}", "dev-libs/blockerpkg"],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        # Satisfied (no walked graph node pulls samepkg in, so Portage
        # uninstalls it): the walk and the engine print the satisfied
        # `b` line and exit 0 -- #68 S2/S3, Portage 3.0.82.2 oracle.
        assert result.returncode == 0, solver
        assert (
            '[blocks b      ] dev-libs/samepkg ("dev-libs/samepkg"'
            " is hard blocking dev-libs/blockerpkg-1.0)" in result.stdout
        ), solver
        assert "installed at the same time" not in result.stderr, solver
    portage_err = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=portage", "dev-libs/blockerpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    result = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=pubgrub", "dev-libs/blockerpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert result.stdout == portage_err.stdout
    assert result.stderr == portage_err.stderr


def _slotbind_root(tmp_path):
    """A test-local ROOT: dev-libs/slotbindtarget-1.0 installed at
    SLOT="2" (sub-slot 2), plus two := consumers -- slotbindconsumer,
    bound to the stale "dev-libs/slotbindtarget:2/2=", and slotbindfresh,
    already bound to "dev-libs/slotbindtarget:2/9=" (what -2.0 provides).
    Both consumers are in @world so the slot-operator-rebuild scan's
    reachability gate can see them. PORTAGE_CONFIGROOT stays at the shared
    fixtures so slotbindtarget-2.0 (SLOT="2/9") is visible."""
    for name, files in {
        "slotbindtarget-1.0": {"CATEGORY": "dev-libs\n", "SLOT": "2\n", "repository": "testrepo\n"},
        "slotbindconsumer-1.0": {
            "CATEGORY": "dev-libs\n",
            "SLOT": "0\n",
            "repository": "testrepo\n",
            "RDEPEND": "dev-libs/slotbindtarget:2/2=\n",
        },
        "slotbindfresh-1.0": {
            "CATEGORY": "dev-libs\n",
            "SLOT": "0\n",
            "repository": "testrepo\n",
            "RDEPEND": "dev-libs/slotbindtarget:2/9=\n",
        },
    }.items():
        d = tmp_path / "var" / "db" / "pkg" / "dev-libs" / name
        d.mkdir(parents=True)
        for fn, content in files.items():
            (d / fn).write_text(content)
    world = tmp_path / "var" / "lib" / "portage" / "world"
    world.parent.mkdir(parents=True)
    world.write_text("dev-libs/slotbindconsumer\ndev-libs/slotbindfresh\n")
    return tmp_path


def test_solver_backends_schedule_stale_equals_consumer_reinstalls(
    emerge_binary, fixture_env, tmp_path
):
    """H.15 (ABI rebuilds, last slice): upgrading slotbindtarget across
    its sub-slot (2 -> 2/9) reschedules the stale := consumer for
    reinstall (`[ebuild rR]`) plus the "causing rebuilds" block, via the
    walk's own fixpoint -- byte-identical between the walk and pubgrub.
    The fresh (`:2/9=`) consumer is never rebuilt."""
    env = dict(fixture_env)
    env["ROOT"] = str(_slotbind_root(tmp_path))
    # Same record state for every compared solver: the first run on this
    # fresh ROOT would otherwise apply the fixture updates and print the
    # block (as Portage does on a fresh root) while later runs stay
    # silent, breaking the comparison.
    seed_updates_record(env["ROOT"])
    portage = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=portage", "dev-libs/slotbindtarget"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    pubgrub = subprocess.run(
        [str(emerge_binary), "--pretend", "--solver=pubgrub", "dev-libs/slotbindtarget"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert pubgrub.returncode == 0
    # The bridge solver reports no backtrack restarts in the preamble, so
    # only the rows are shared.
    assert strip_pretend_preamble(pubgrub.stdout) == strip_pretend_preamble(portage.stdout)
    assert "[ebuild  rR    ] dev-libs/slotbindconsumer-1.0" in pubgrub.stdout
    assert "slotbindfresh" not in pubgrub.stdout
    assert "The following packages are causing rebuilds:" in pubgrub.stdout


def test_solver_backends_share_the_walk_merge_order(emerge_binary, fixture_env):
    """H.15b (merge-order fidelity): bridge plans used to display in raw
    engine install order (pubgrub printed shared-b before shared-a for
    `dev-libs/diamond`). Bridge entries now carry Portage `deps` edges and
    run through the same `serialize_merge_order` sort as the walk, so both
    backends print one identical dependency-first merge list."""
    outputs = []
    for solver in ("portage", "pubgrub"):
        result = subprocess.run(
            [str(emerge_binary), "--pretend", f"--solver={solver}", "dev-libs/diamond"],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        assert result.returncode == 0, solver
        outputs.append(result.stdout)
    assert outputs[0] == outputs[1]
    assert [line.rstrip() for line in strip_pretend_preamble(outputs[0]).splitlines()] == [
        f'[ebuild  N     ] dev-libs/common-1.0 to {fixture_env["ROOT"]}',
        f'[ebuild  N     ] dev-libs/shared-a-1.0 to {fixture_env["ROOT"]}',
        f'[ebuild  N     ] dev-libs/shared-b-1.0 to {fixture_env["ROOT"]}',
        f'[ebuild  N     ] dev-libs/diamond-1.0 to {fixture_env["ROOT"]}',
    ]


def test_solver_backends_render_forced_flag_markers(emerge_binary, fixture_env):
    """`--solver=` forced-flag markers (backlog Tier 1): bridge entries
    used to build their USE display with an empty forced set, dropping
    Portage `pkg_use_display`'s `( )` wraps for profile-forced/masked
    flags. The bridge now calls the walk's own `forced_or_masked_flags`,
    so `-pv` of `dev-libs/pkgusemaskforcepkg` matches the walk-path
    contract byte for byte (`USE="(forceflag) (-maskflag) -specflag"`)."""
    expected = (
        f'[ebuild  N     ] dev-libs/pkgusemaskforcepkg-1.0::testrepo to {fixture_env["ROOT"]} USE="(forceflag) (-maskflag) -specflag" \n'
        "\nTotal: 1 package (1 new), Size of downloads: 0 KiB\n"
    )
    for solver in ("portage", "pubgrub"):
        result = subprocess.run(
            [str(emerge_binary), "--pretend", "-v", f"--solver={solver}", "dev-libs/pkgusemaskforcepkg"],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        assert result.returncode == 0, solver
        assert strip_zero_size_suffix(strip_pretend_preamble(result.stdout)) == expected, solver


def test_solver_pubgrub_reports_the_unbreakable_build_time_cycle(emerge_binary, fixture_env):
    """`--solver=` notice fields (backlog Tier 1): the bridge rebuilds
    the walk's own hard/soft edge-kind map over its entry `deps` edges
    and reports the shortest unbreakable build-time cycle, so pubgrub on
    `dev-libs/hardcyclea` prints the merge list plus the fatal
    `* Error: circular dependencies:` block (exit 1) as the walk-path
    contract pins. Since
    Slice 4 the `--solver=portage` path renders the stuck remainder only
    (no separate re-display); the pubgrub bridge result stays `Complete`
    by construction (no walk/backtrack to abandon -- Slice 2), so it
    keeps the legacy list-plus-redisplay. Since backlog #206 both paths
    print Portage's `Package.__str__` node text with Portage's three leading
    newlines, and the `--solver=portage` path renders the stuck remainder
    as Portage's forced `--verbose --tree` display (same bytes as the walk
    path); the pubgrub stdout shape is unchanged. Backlog #278: both
    paths start the printed cycle at `hardcycleb` (Portage's
    `shortest_cycle[0]` under the single-root rendering)."""
    legacy_stdout = (
        f'[ebuild  N     ] dev-libs/hardcyclea-1.0 to {fixture_env["ROOT"]}\n'
        f'[ebuild  N     ] dev-libs/hardcycleb-1.0 to {fixture_env["ROOT"]}\n'
        "\n"
        f'[ebuild  N     ] dev-libs/hardcyclea-1.0 to {fixture_env["ROOT"]}\n'
        f'[ebuild  N     ] dev-libs/hardcycleb-1.0 to {fixture_env["ROOT"]}\n'
    )
    partial_stdout = (
        "\nThese are the packages that would be merged, in order:\n"
        "\nCalculating dependencies ... done!\n"
        "Dependency resolution took 0.00 s (backtrack: 1/20).\n"
        "\n"
        f'[nomerge       ] dev-libs/hardcyclea-1.0::testrepo to {fixture_env["ROOT"]}\n'
        f'[ebuild  N     ]  dev-libs/hardcycleb-1.0::testrepo to {fixture_env["ROOT"]} 0 KiB\n'
        f'[ebuild  N     ]   dev-libs/hardcyclea-1.0::testrepo to {fixture_env["ROOT"]} 0 KiB\n'
        "\n"
        "Total: 2 packages (2 new), Size of downloads: 0 KiB\n"
    )
    expected_stderr = (
        "\n\n\n * Error: circular dependencies:\n"
        "\n"
        "(dev-libs/hardcycleb-1.0:0/0::testrepo, ebuild scheduled for merge) depends on\n"
        " (dev-libs/hardcyclea-1.0:0/0::testrepo, ebuild scheduled for merge) (buildtime)\n"
        "  (dev-libs/hardcycleb-1.0:0/0::testrepo, ebuild scheduled for merge) (buildtime)\n"
        "\n"
        " * Note that circular dependencies can often be avoided by temporarily\n"
        " * disabling USE flags that trigger optional dependencies.\n"
    )
    # Backlog #434: when both solvers fail, the walk's report (the partial list with the
    # stuck remainder re-displayed) stands in for the bridge's legacy list.
    for solver, expected_stdout in (
        ("portage", partial_stdout),
        ("pubgrub", partial_stdout),
    ):
        result = subprocess.run(
            [str(emerge_binary), "--pretend", f"--solver={solver}", "dev-libs/hardcyclea"],
            capture_output=True,
            text=True,
            check=False,
            env=fixture_env,
        )
        assert result.returncode == 1, solver
        assert result.stdout == expected_stdout, solver
        assert result.stderr == expected_stderr, solver


def _free_loopback_port():
    """An unused 127.0.0.1 TCP port for the fixture sshd (TOCTOU-racy by
    nature, fine for a test fixture)."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def loopback_sshd(tmp_path_factory):
    """A throwaway OpenSSH server on 127.0.0.1 as the remote-merge
    "client": fresh ed25519 client + host keys, an empty client ROOT
    with `var/db/pkg`, `StrictModes no` (the tmp dir lives under
    world-writable `/tmp`). Skip-gated on ssh/sshd/ssh-keygen presence.
    Yields a dict with the mrg argv fragment + paths. The daemon runs in
    the foreground and dies with its parent via a parent-death signal."""
    for tool in ("ssh", "sshd", "ssh-keygen"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} not available for the loopback-sshd fixture")
    sshd_bin = shutil.which("sshd")
    import time as _time

    work = tmp_path_factory.mktemp("loopback-sshd")
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(work / "client"), "-q"],
        check=True,
    )
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(work / "host"), "-q"],
        check=True,
    )
    shutil.copy(work / "client.pub", work / "auth")
    root = work / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    port = _free_loopback_port()
    cfg = work / "sshd_config"
    cfg.write_text(
        f"Port {port}\n"
        f"HostKey {work / 'host'}\n"
        f"PidFile {work / 'pid'}\n"
        f"AuthorizedKeysFile {work / 'auth'}\n"
        "PasswordAuthentication no\n"
        "PubkeyAuthentication yes\n"
        "UsePAM no\n"
        "StrictModes no\n"
    )
    # NOTE: this OpenSSH build refuses a PATH-resolved launch
    # ("sshd requires execution with an absolute path").
    def _set_pdeathsig():
        """Set parent-death signal on Linux so the daemon dies with pytest."""
        try:
            ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM, 0, 0, 0)
        except Exception:
            # Ignore prctl failures (e.g., on non-Linux systems).
            pass

    daemon = subprocess.Popen(
        [sshd_bin, "-D", "-f", str(cfg), "-E", str(work / "log")],
        preexec_fn=_set_pdeathsig,
    )
    try:
        deadline = _time.time() + 15
        # NOTE: the probe uses its own throwaway known-hosts file, so the
        # test file stays fresh -- the first mrg run is then a genuine
        # trust-on-first-use (both ssh's "Permanently added" and mrg's
        # own "added new host key" receipt must appear).
        while _time.time() < deadline:
            probe = subprocess.run(
                ["ssh", "-p", str(port), "-i", str(work / "client"),
                 "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
                 "-o", f"UserKnownHostsFile={work / 'probe_known_hosts'}",
                 "127.0.0.1", "true"],
                capture_output=True,
            )
            if probe.returncode == 0:
                break
            _time.sleep(0.2)
        else:
            pytest.skip("loopback sshd never accepted a connection")
        yield {
            "host": "127.0.0.1",
            "port": str(port),
            "key": str(work / "client"),
            "user": getpass.getuser(),
            "root": str(root),
            "work": str(work / "client-workdir"),
            "home": str(work / "home"),
            "known_hosts": str(work / "known_hosts"),
        }
    finally:
        daemon.terminate()
        try:
            daemon.wait(timeout=10)
        except subprocess.TimeoutExpired:
            daemon.kill()
            daemon.wait()


def _remote_base(sshd_client, extra=(), port=None):
    """Shared `mrg --remote-*` argv: hermetic known-hosts file (never
    touches the developer's `~/.ssh`) plus an isolated HOME (multiplex
    sockets stay inside the tmp dir). Dash-led values use the `=` form
    (clap never swallows a flag-looking token as a spaced value)."""
    return [
        "--remote-hostname", sshd_client["host"],
        "--remote-port", port or sshd_client["port"],
        "--remote-key-file", sshd_client["key"],
        "--remote-user", sshd_client["user"],
        f"--remote-ssh-args=-o UserKnownHostsFile={sshd_client['known_hosts']}",
        *extra,
    ]


def _remote_env(fixture_env, sshd_client):
    env = dict(fixture_env)
    home = sshd_client["home"]
    os.makedirs(home, exist_ok=True)
    env["HOME"] = home
    # Backlog #564: the loopback ssh client checks ownership of the
    # system ssh config files, which show as `nobody`-owned inside the
    # filter's user namespace ("Bad owner or permissions"), so these
    # tests bypass the filter. The pins are behavioral (preflight lines,
    # trust lines, merge file outcomes on fixture-only packages), not
    # repo-set-sensitive.
    env["PMTEST_REPOS_FILTER"] = "off"
    # The bypass shows the host repos.conf again, so pin the repo set. The
    # locations are absolute: the config root is a pulled copy.
    env["PORTAGE_REPOSITORIES"] = repos_pin_absolute(FIXTURES_ROOT)
    return env


def test_mrg_remote_preflight_ok_against_loopback_sshd(
    mrg_binary, fixture_env, loopback_sshd
):
    """Slice-1 remote transport over a real loopback sshd: preflight
    passes (bash ≥ 5.3, tools, writable ROOT, vdb present, clocks agree),
    exit 0, with ssh's own trust-on-first-use line proving the key was
    freshly accepted."""
    result = subprocess.run(
        [str(mrg_binary), *_remote_base(loopback_sshd, [
            "--remote-root", loopback_sshd["root"],
            "--remote-workdir", loopback_sshd["work"],
        ])],
        capture_output=True,
        text=True,
        check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote preflight 127.0.0.1: ok" in result.stdout
    assert "Permanently added" in result.stdout
    assert "mrg: added new host key for 127.0.0.1:" in result.stdout


def test_mrg_remote_preflight_known_host_stays_quiet(
    mrg_binary, fixture_env, loopback_sshd
):
    """Second run against the same client: the key is already known, so
    no trust-on-first-use output appears, and preflight still passes."""
    args = _remote_base(loopback_sshd, [
        "--remote-root", loopback_sshd["root"],
        "--remote-workdir", loopback_sshd["work"],
    ])
    first = subprocess.run(
        [str(mrg_binary), *args],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert first.returncode == 0, first.stderr
    second = subprocess.run(
        [str(mrg_binary), *args],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert second.returncode == 0, second.stderr
    assert ">>> Remote preflight 127.0.0.1: ok" in second.stdout
    assert "Permanently added" not in second.stdout


def test_mrg_remote_unreachable_client_is_exit_255(mrg_binary, fixture_env, loopback_sshd):
    """A closed port is a *transport* failure (ansible's rc-255 rule):
    exit 255 with an `unreachable` message, never a traceback."""
    closed = _remote_base(loopback_sshd, port="1")
    result = subprocess.run(
        [str(mrg_binary), *closed],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert result.returncode == 255
    assert "unreachable" in result.stderr


def test_mrg_remote_unwritable_root_fails_preflight(
    mrg_binary, fixture_env, loopback_sshd
):
    """Preflight gates run before any mutation: an unwritable ROOT
    (`/proc` is never writable) fails with exit 1 and names the gate."""
    result = subprocess.run(
        [str(mrg_binary), *_remote_base(loopback_sshd, ["--remote-root", "/proc"])],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert result.returncode == 1
    assert "not writable" in result.stderr


def _remote_resolve_env(fixture_env, root, config_root):
    """Resolve-against-this-config env: fresh client ROOT, config root
    override left to the RAII guard (PORTAGE_CONFIGROOT initial value is
    irrelevant, but keep it sane). The client repos resolve to the
    fixture paths, so the scratch ROOT gets the steady-state record --
    otherwise the run applies the fixture updates there (as Portage does
    on a fresh root) and prints the block."""
    env = dict(fixture_env)
    env["ROOT"] = str(root)
    env["PORTAGE_OVERRIDE_EPREFIX"] = str(root)  # binrepo default location
    env["PORTAGE_CONFIGROOT"] = str(config_root)
    seed_updates_record(root)
    return env


def _write_tmp_binhost(tmp_path):
    """A `file://` binhost serving the hook-ordering fixture binary, with
    a minimal `Packages` index (mirrors the on-disk format the
    `refresh_binhost_indexes` test serves over HTTP). Returns
    (binhost_dir, size)."""
    import hashlib
    import shutil as _shutil

    binhost = tmp_path / "binhost"
    (binhost / "dev-libs").mkdir(parents=True)
    src = (
        Path(FIXTURES_ROOT)
        / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"
    )
    _shutil.copy(src, binhost / "dev-libs/binpkgrmpkg-1.0.tbz2")
    size = (binhost / "dev-libs/binpkgrmpkg-1.0.tbz2").stat().st_size
    (binhost / "Packages").write_text(
        "TIMESTAMP: 0\n"
        "VERSION: 0\n"
        "PACKAGES: 1\n"
        "\n"
        "BUILD_ID: 1\n"
        "CPV: dev-libs/binpkgrmpkg-1.0\n"
        "DEFINED_PHASES: -\n"
        "EAPI: 8\n"
        "KEYWORDS: amd64\n"
        "PATH: dev-libs/binpkgrmpkg-1.0.tbz2\n"
        "REPO: testrepo\n"
        f"SIZE: {size}\n"
        # Portage 3.0.83-r1 refuses a remote binary without size and checksum (#501).
        f"MD5: {hashlib.md5((binhost / 'dev-libs/binpkgrmpkg-1.0.tbz2').read_bytes()).hexdigest()}\n"
        "SLOT: 0\n"
        "USE:\n"
    )
    return binhost


def _write_tmp_clientetc(tmp_path, binhost=None, name="clientetc"):
    """A client `/etc/portage` copy of the fixture config, repointed at
    the tmp binhost when one is given (absolute repo locations so the
    copy resolves anywhere). Returns the config-root dir."""
    import shutil as _shutil

    clientetc = tmp_path / name
    _shutil.copytree(
        Path(FIXTURES_ROOT) / "etc/portage",
        clientetc / "etc/portage",
        symlinks=True,
    )
    # The copied tree keeps `make.profile` as a relative symlink into the
    # fixture repo -- repoint it absolutely so the copy resolves anywhere.
    profile_link = clientetc / "etc/portage/make.profile"
    profile_link.unlink(missing_ok=True)
    profile_link.symlink_to(Path(FIXTURES_ROOT) / "repo/profiles/default")
    if binhost is not None:
        (clientetc / "etc/portage/binrepos.conf").write_text(
            "[tmpbinhost]\n"
            f"sync-uri = file://{binhost}\n"
            "priority = 1\n"
            # Unsigned test binhost (backlog #511): opt out of the verifying
            # default so the `.tbz2` entry is served.
            "verify-signature = false\n"
        )
    repos_conf = clientetc / "etc/portage/repos.conf"
    for conf in repos_conf.iterdir():
        if not conf.is_file():
            continue
        lines = []
        for line in conf.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith("location") and "=" in line:
                _, _, value = line.partition("=")
                value = value.strip()
                if value and not value.startswith("/"):
                    line = line.replace(value, str(Path(FIXTURES_ROOT) / value))
            lines.append(line)
        conf.write_text("\n".join(lines) + "\n")
    return clientetc


def _client_etc_args(tmp_path):
    """`--remote-etc-portage` argv that points the client config at a tmp
    copy of the fixture config. Without it `mrg` pulls `client:/etc/portage`,
    the machine's own tree, which a host with a root-only directory in it
    makes `tar` fail on (backlog #661)."""
    clientetc = _write_tmp_clientetc(tmp_path, name="clientetc-pulled")
    return ["--remote-etc-portage", f"client:{clientetc / 'etc/portage'}"]


def test_mrg_remote_resolve_merges_a_binhost_binary(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-5 resolve path over local transport: `--getbinpkgonly`
    resolves the hook-ordering fixture against a tmp `file://` binhost
    (server-side `/etc/portage` placement), then the unit ships and
    merges into a fresh client ROOT. Both ledgers record the install."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote merged dev-libs/binpkgrmpkg-1.0" in result.stdout
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0/CONTENTS").is_file()
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
    )
    client_ledger = (root / "var/db/remote-repos").read_text()
    assert "dev-libs/binpkgrmpkg-1.0" in client_ledger
    server_ledger = (
        clientetc / "pkgdir/remote-ledger/localtest"
    ).read_text()
    assert "dev-libs/binpkgrmpkg-1.0" in server_ledger
    assert "testrepo" in server_ledger


def test_mrg_remote_resolve_without_a_phase_runtime_fails_at_the_gate(
    mrg_binary, fixture_env, tmp_path
):
    """portuale #322: the resolve path ships the vendored phase runtime
    (`bin/`) with every unit, so a binary that cannot find it must say so
    after the read-only preflight and before any unit ships -- one message naming `PORTUALE_BIN_DIR`, exit 1, no
    panic/abort (the release profile aborts on panic; the old failure was
    `Aborted (core dumped)` after the plan printed) and nothing written to
    the client ROOT or its ledgers. `PORTUALE_BIN_DIR` pointing at nothing
    stands in for a binary run outside its build tree."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    env = _remote_resolve_env(fixture_env, root, clientetc)
    env["PORTUALE_BIN_DIR"] = str(tmp_path / "no-such-runtime")
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    both = result.stdout + result.stderr
    assert result.returncode == 1, both
    assert "PORTUALE_BIN_DIR" in result.stderr and "ebuild.sh" in result.stderr
    for bad in ("panicked", "backtrace", "RUST_BACKTRACE"):
        assert bad not in both
    # The read-only client preflight (plan stage 2) runs before the
    # resolve; no unit may have started after it.
    assert ">>> Remote bundle" not in result.stdout, "no unit may start"
    assert ">>> Remote merged" not in result.stdout
    assert not (root / "usr").exists()
    assert not (root / "var/db/pkg/dev-libs").exists()
    assert not (clientetc / "pkgdir/remote-ledger").exists()


def test_mrg_remote_client_etc_placement_pulls_before_resolving(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-5 `client:` placement over local transport: the same
    `/etc/portage` tree served from a client path is pulled once, then
    the resolve + merge behave exactly like the `server:` twin (same
    merge marker, same hook order, same dual ledgers)."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    client_portage = clientetc / "etc/portage"
    root = tmp_path / "croot"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "cwork"),
         "--remote-etc-portage", f"client:{client_portage}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote merged dev-libs/binpkgrmpkg-1.0" in result.stdout
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
    )
    assert "dev-libs/binpkgrmpkg-1.0" in (root / "var/db/remote-repos").read_text()
    # The server ledger for a `client:` run lives under the pulled copy's
    # PKGDIR (a pid-stamped $TMPDIR dir), so only the client ledger is
    # pinned here -- exit 0 plus the merge above already prove the pull
    # fed the resolve.


def test_mrg_remote_without_getbinpkgonly_is_usage_error(mrg_binary, fixture_env):
    """Remote resolve without `--getbinpkgonly` exits 2 before any
    connection: no source build on the client, enforced at the CLI."""
    result = subprocess.run(
        [str(mrg_binary),
         "--remote-hostname", "client.invalid",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 2
    assert "--getbinpkgonly" in result.stderr


def test_mrg_remote_with_buildpkgonly_is_usage_error(mrg_binary, fixture_env):
    """Remote runs install, not build."""
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly", "--buildpkgonly",
         "--remote-hostname", "client.invalid",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 2
    assert "--buildpkgonly" in result.stderr


def _write_tmp_keep_binhost(tmp_path):
    """A `file://` binhost serving the keep-going chain
    (`dev-libs/rmkga/b/c-1.0`, built by portuale itself into
    `fixtures/pkgdir`): B's record carries `RDEPEND: dev-libs/rmkga`,
    and A's record carries a forged SIZE (+100) so its download fails.
    Returns (binhost_dir, sizes) with real sizes for B and C."""
    import hashlib
    import shutil as _shutil

    binhost = tmp_path / "binhost"
    (binhost / "dev-libs").mkdir(parents=True)
    sizes = {}
    for pkg in ("rmkga", "rmkgb", "rmkgc"):
        src = Path(FIXTURES_ROOT) / f"pkgdir/dev-libs/{pkg}-1.0.tbz2"
        _shutil.copy(src, binhost / f"dev-libs/{pkg}-1.0.tbz2")
        sizes[pkg] = (binhost / f"dev-libs/{pkg}-1.0.tbz2").stat().st_size
    records = []
    for pkg, size in (
        ("rmkga", sizes["rmkga"] + 100),
        ("rmkgb", sizes["rmkgb"]),
        ("rmkgc", sizes["rmkgc"]),
    ):
        record = (
            "BUILD_ID: 1\n"
            f"CPV: dev-libs/{pkg}-1.0\n"
            "DEFINED_PHASES: install\n"
            "EAPI: 8\n"
            "KEYWORDS: amd64\n"
            f"PATH: dev-libs/{pkg}-1.0.tbz2\n"
        )
        if pkg == "rmkgb":
            record += "RDEPEND: dev-libs/rmkga\n"
        record += (
            "REPO: testrepo\n"
            f"SIZE: {size}\n"
            f"MD5: {hashlib.md5((binhost / f'dev-libs/{pkg}-1.0.tbz2').read_bytes()).hexdigest()}\n"
            "SLOT: 0\n"
            "USE:\n"
        )
        records.append(record)
    (binhost / "Packages").write_text(
        "TIMESTAMP: 0\nVERSION: 0\nPACKAGES: 3\n\n" + "\n".join(records)
    )
    return binhost


def _remote_keep_args(mrg_binary, root, work, clientetc, *extra):
    """Shared resolve-mode argv for the keep-going chain (server-side
    `/etc/portage` placement), caller-appends atoms."""
    return (
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(work),
         "--remote-etc-portage", f"server:{clientetc}",
         *extra]
    )


def test_mrg_remote_keep_going_merges_rest_and_skips_dependents(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-6 keep-going over local transport: A's forged SIZE fails its
    download, B (RDEPEND A) is skipped with culprit attribution, C still
    merges. Trailers + summary print; exit 1 carries the combined
    failed+skipped report."""
    binhost = _write_tmp_keep_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        _remote_keep_args(
            mrg_binary, root, tmp_path / "work", clientetc,
            "--keep-going",
            "dev-libs/rmkga", "dev-libs/rmkgb", "dev-libs/rmkgc",
        ),
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 1, result.stderr
    assert "!!! Remote dev-libs/rmkga-1.0: failed:" in result.stdout
    assert "downloaded size" in result.stdout
    assert (
        ">>> Remote dev-libs/rmkgb-1.0: skipped (dev-libs/rmkga-1.0 failed)"
        in result.stdout
    )
    assert ">>> Remote merged dev-libs/rmkgc-1.0" in result.stdout
    assert ">>> Remote summary: 1 merged, 1 failed, 1 skipped" in result.stdout
    assert "Remote plan finished with 1 failed unit(s)" in result.stderr
    assert "dependent package(s) not merged" in result.stderr
    assert (root / "usr/share/rmkgc/payload.txt").is_file()
    assert (root / "var/db/pkg/dev-libs/rmkgc-1.0/CONTENTS").is_file()
    assert not (root / "usr/share/rmkgb").exists()
    assert not (root / "usr/share/rmkga").exists()


def test_mrg_remote_keep_going_skips_a_dependent_pulled_in_as_a_dependency(
    mrg_binary, fixture_env, tmp_path
):
    """Only the dependent is asked for: the failed unit is pulled in by its
    `RDEPEND`, so the skip edge comes from the resolved plan, not from the
    command line."""
    binhost = _write_tmp_keep_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        _remote_keep_args(
            mrg_binary, root, tmp_path / "work", clientetc,
            "--keep-going", "dev-libs/rmkgb",
        ),
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 1, result.stderr
    assert "!!! Remote dev-libs/rmkga-1.0: failed:" in result.stdout
    assert (
        ">>> Remote dev-libs/rmkgb-1.0: skipped (dev-libs/rmkga-1.0 failed)"
        in result.stdout
    ), result.stdout
    assert not (root / "usr/share/rmkgb").exists()


def test_mrg_remote_without_keep_going_aborts_on_first_failure(
    mrg_binary, fixture_env, tmp_path
):
    """Same broken chain without `--keep-going`: A's download failure
    aborts the plan -- no summary, no skip trailers, exit 1."""
    binhost = _write_tmp_keep_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        _remote_keep_args(
            mrg_binary, root, tmp_path / "work", clientetc,
            "dev-libs/rmkga", "dev-libs/rmkgb", "dev-libs/rmkgc",
        ),
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 1, result.stderr
    assert "downloaded size" in result.stderr
    assert "Remote summary" not in result.stdout
    assert "skipped (" not in result.stdout


def test_mrg_remote_stateless_vdb_merges_without_old_hooks(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-6 stateless degrade (`--remote-vdb server:`): the client
    merges files with no vdb entry, no old hooks, and the `STATUS=merged`
    protocol trailer -- all `skip:stateless-no-vdb`."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    srvvdb = tmp_path / "srvvdb"
    srvvdb.mkdir()
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "--remote-vdb", f"server:{srvvdb}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "run stateless" in result.stdout
    assert "MERGE_PRERM=skip:stateless-no-vdb" in result.stdout
    assert "MERGE_VDB=skip:stateless-no-vdb" in result.stdout
    assert "MERGE_REMOVE=skip:stateless-no-vdb" in result.stdout
    assert "MERGE_POSTRM=skip:stateless-no-vdb" in result.stdout
    assert "STATUS=merged" in result.stdout
    assert ">>> Remote summary: 1 merged, 0 failed, 0 skipped" in result.stdout
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()
    # Stateless keeps no installed-db: no vdb entry for the merged package.
    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
    )


def test_mrg_remote_stateless_collision_is_fail_closed(
    mrg_binary, fixture_env, tmp_path
):
    """Stateless with a foreign file at the payload path: the merge
    refuses (`stateless refusing to overwrite`), the file is untouched,
    and the `STATUS=failed:collision` trailer surfaces."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    payload = root / "usr/share/binpkgrmpkg/payload-1.0.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("foreign content\n")
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    srvvdb = tmp_path / "srvvdb"
    srvvdb.mkdir()
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "--remote-vdb", f"server:{srvvdb}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 1, result.stderr
    assert "stateless refusing to overwrite" in result.stdout
    assert "STATUS=failed:collision" in result.stdout
    assert "!!! Remote dev-libs/binpkgrmpkg-1.0: failed:" in result.stdout
    assert payload.read_text() == "foreign content\n"


def test_mrg_remote_shadow_prefails_a_foreign_owned_unit(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-6 shadow pre-check: the client vdb records another package
    owning the payload path, so the unit fails with `not shipping`
    before its tarball streams -- no bundle line, zero client writes."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    vdb_other = root / "var/db/pkg/dev-libs/rmother-1.0"
    vdb_other.mkdir(parents=True)
    (vdb_other / "CONTENTS").write_text(
        "obj /usr/share/binpkgrmpkg/payload-1.0.txt d41d8cd98f00b204e9800998ecf8427e 1\n"
    )
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 1, result.stderr
    assert "not shipping dev-libs/binpkgrmpkg-1.0" in result.stderr
    assert "owned by dev-libs/rmother-1.0 (vdb shadow)" in result.stderr
    assert ">>> Remote bundle" not in result.stdout
    assert not (root / "usr/share/binpkgrmpkg").exists()


def test_mrg_remote_ledger_dir_override(mrg_binary, fixture_env, tmp_path):
    """`--remote-ledger-dir` moves the server ledger out of the placed
    PKGDIR; the default location stays absent."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    ledgers = tmp_path / "ledgers"
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "--remote-ledger-dir", str(ledgers),
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "dev-libs/binpkgrmpkg-1.0" in (ledgers / "localtest").read_text()
    assert not (clientetc / "pkgdir/remote-ledger").exists()


def test_mrg_remote_require_ledger_match_aborts_on_mismatch(
    mrg_binary, fixture_env, tmp_path
):
    """Strict-mode ledger provenance (`--remote-require-ledger-match`):
    a client whose ledger records provenance the server never shipped
    aborts before anything merges, exit 1, with both lines shown."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    (root / "var" / "db" / "remote-repos").parent.mkdir(parents=True, exist_ok=True)
    (root / "var" / "db" / "remote-repos").write_text(
        "1700000000 otherrepo deadbeef dev-libs/ghost-9.9\n"
    )
    env = _remote_resolve_env(fixture_env, root, clientetc)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{clientetc}",
         "--remote-require-ledger-match",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 1, result.stderr
    assert "--remote-require-ledger-match" in result.stderr
    assert "client: 1700000000 otherrepo deadbeef dev-libs/ghost-9.9" in result.stderr
    assert "server: (no ledger)" in result.stderr
    assert not (root / "usr/share/binpkgrmpkg").exists()
    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()


def test_mrg_remote_require_ledger_match_passes_when_records_agree(
    mrg_binary, fixture_env, tmp_path
):
    """Strict-mode passes when the client's and server's newest ledger
    line agree -- both byte-identical (a server-known provenance) and a
    fresh client + fresh server record (both absent)."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)

    def run(root):
        (root / "var" / "db" / "pkg").mkdir(parents=True)
        env = _remote_resolve_env(fixture_env, root, clientetc)
        return subprocess.run(
            [str(mrg_binary),
             "--getbinpkgonly",
             "--remote-hostname", "localtest",
             "--remote-transport", "local",
             "--remote-root", str(root),
             "--remote-workdir", str(root.parent / f"work-{root.name}"),
             "--remote-etc-portage", f"server:{clientetc}",
             "--remote-require-ledger-match",
             "dev-libs/binpkgrmpkg"],
            capture_output=True, text=True, check=False,
            env=env,
        )

    # Both absent: a fresh client still merges under strict mode.
    fresh = run(tmp_path / "fresh")
    assert fresh.returncode == 0, fresh.stderr
    assert (tmp_path / "fresh/usr/share/binpkgrmpkg/payload-1.0.txt").is_file()

    # Both identical: the client's recorded provenance is one this server
    # shipped, so the merge proceeds.
    line = "1700000000 testrepo 0123456789abcdef dev-libs/binpkgrmpkg-1.0\n"
    root = tmp_path / "agreed"
    server_ledger = clientetc / "pkgdir/remote-ledger/localtest"
    server_ledger.parent.mkdir(parents=True, exist_ok=True)
    server_ledger.write_text(line)
    (root / "var" / "db").mkdir(parents=True, exist_ok=True)
    (root / "var" / "db" / "remote-repos").write_text(line)
    agreed = run(root)
    assert agreed.returncode == 0, agreed.stderr
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()


def test_mrg_remote_config_protect_comes_from_the_placed_config(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-6 PROTECT derivation: the placed config's
    `CONFIG_PROTECT=/usr/share` diverts a colliding payload file to a
    `._cfgNNNN` sibling (original kept); without it the same run dies
    on collision -- the merge protects what the client config protects,
    not the flag defaults."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    with (clientetc / "etc/portage/make.conf").open("a") as conf:
        conf.write('\nCONFIG_PROTECT="/usr/share"\n')

    def run(root, work):
        payload = root / "usr/share/binpkgrmpkg/payload-1.0.txt"
        payload.parent.mkdir(parents=True, exist_ok=True)
        payload.write_text("locally modified\n")
        (root / "var" / "db" / "pkg").mkdir(parents=True, exist_ok=True)
        env = _remote_resolve_env(fixture_env, root, clientetc)
        return subprocess.run(
            [str(mrg_binary),
             "--getbinpkgonly",
             "--remote-hostname", "localtest",
             "--remote-transport", "local",
             "--remote-root", str(root),
             "--remote-workdir", str(work),
             "--remote-etc-portage", f"server:{clientetc}",
             "dev-libs/binpkgrmpkg"],
            capture_output=True, text=True, check=False,
            env=env,
        ), payload

    result, payload = run(tmp_path / "derived", tmp_path / "work-derived")
    assert result.returncode == 0, result.stderr
    assert payload.read_text() == "locally modified\n"
    diverted = sorted(payload.parent.glob("._cfg????_payload-1.0.txt"))
    assert len(diverted) == 1, [p.name for p in payload.parent.iterdir()]
    assert "payload 1.0" in diverted[0].read_text()

    # Control: the same tree without the placed CONFIG_PROTECT clobbers
    # the unowned file instead (no divert without protection).
    plainetc = _write_tmp_clientetc(tmp_path, binhost, name="plainetc")
    env = _remote_resolve_env(fixture_env, tmp_path / "control", plainetc)
    root = tmp_path / "control"
    payload = root / "usr/share/binpkgrmpkg/payload-1.0.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("locally modified\n")
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work-control"),
         "--remote-etc-portage", f"server:{plainetc}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "payload 1.0" in payload.read_text()
    assert list(payload.parent.glob("._cfg????_payload-1.0.txt")) == []


def test_mrg_remote_option_without_hostname_is_usage_error(mrg_binary, fixture_env):
    """Any `--remote-*` companion without `--remote-hostname` exits 2
    without touching the network."""
    result = subprocess.run(
        [str(mrg_binary), "--remote-user", "root"],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 2
    assert "--remote-user requires --remote-hostname" in result.stderr


def _remote_binpkg_args(sshd_client, binpkg):
    """`--remote-binpkg` trial argv over the loopback client."""
    return _remote_base(sshd_client, [
        "--remote-root", sshd_client["root"],
        "--remote-workdir", sshd_client["work"],
        "--remote-binpkg", binpkg,
    ])


def test_mrg_remote_bundle_unpacks_over_loopback_ssh(
    mrg_binary, fixture_env, loopback_sshd, tmp_path, fixtures_root
):
    """Slice-2 wire, ssh transport: the fixture tbz2 is bundled
    server-side, streamed over stdin, unpacked and verified client-side
    (byte-count gate, member + manifest sanity). Exit 0 with the unpack
    report; the unit dir holds image/, build-info/, environment and the
    manifest, and the streamed tarball is removed afterwards."""
    binpkg = str(fixtures_root / "pkgdir/dev-libs/packagepkg-1.0.tbz2")
    result = subprocess.run(
        [str(mrg_binary), *_remote_binpkg_args(loopback_sshd, binpkg),
         *_client_etc_args(tmp_path)],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote bundle dev-libs/packagepkg-1.0: unpacked" in result.stdout
    unit = Path(loopback_sshd["work"]) / "packagepkg-1.0"
    assert (unit / "image").is_dir()
    assert (unit / "build-info").is_dir()
    assert (unit / "environment").is_file()
    manifest = (unit / "remote-manifest").read_text()
    assert "CPV=dev-libs/packagepkg-1.0" in manifest
    assert not (unit / "bundle.tar").exists()


def test_mrg_remote_bundle_unpacks_over_local_transport(
    mrg_binary, fixture_env, tmp_path
):
    """Same unpack through `--remote-transport local`: the identical
    generated driver runs against local paths, no sshd involved (offline
    debugging story and SSH-free driver coverage)."""
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    work = tmp_path / "work"
    binpkg = (
        Path(fixture_env["PORTAGE_CONFIGROOT"])
        / "pkgdir/dev-libs/packagepkg-1.0.tbz2"
    )
    result = subprocess.run(
        [str(mrg_binary),
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(work),
         *_client_etc_args(tmp_path),
         "--remote-binpkg", str(binpkg)],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote bundle dev-libs/packagepkg-1.0: unpacked" in result.stdout
    unit = work / "packagepkg-1.0"
    assert (unit / "image").is_dir()
    assert "CPV=dev-libs/packagepkg-1.0" in (unit / "remote-manifest").read_text()


def _remote_rmpkg_args(sshd_client):
    """`--remote-binpkg` trial argv for the hook-ordering fixture."""
    return _remote_binpkg_args(
        sshd_client,
        str(Path(FIXTURES_ROOT) / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"),
    )


def test_mrg_remote_phases_run_setup_then_preinst_on_the_client(
    mrg_binary, fixture_env, loopback_sshd, tmp_path
):
    """Slice-3 hooks over loopback ssh, now followed by the slice-4
    merge: the fixture's pkg_setup + pkg_preinst run on the client in
    order, then postinst after the merge (its log reads exactly
    `setup-1.0\\npreinst-1.0\\npostinst-1.0\\n`), DEFINED_PHASES-gated,
    exit 0 with the phase report."""
    result = subprocess.run(
        [str(mrg_binary), *_remote_rmpkg_args(loopback_sshd),
         *_client_etc_args(tmp_path)],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote phases dev-libs/binpkgrmpkg-1.0: setup ok, preinst ok" \
        in result.stdout
    log = Path(loopback_sshd["root"]) / "var/lib/binpkgrmpkg.log"
    assert log.read_text() == "setup-1.0\npreinst-1.0\npostinst-1.0\n"


def test_mrg_remote_phases_run_over_local_transport(
    mrg_binary, fixture_env, tmp_path
):
    """Same hook order through `--remote-transport local` (no sshd)."""
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    binpkg = (
        Path(fixture_env["PORTAGE_CONFIGROOT"])
        / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"
    )
    result = subprocess.run(
        [str(mrg_binary),
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         *_client_etc_args(tmp_path),
         "--remote-binpkg", str(binpkg)],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote phases dev-libs/binpkgrmpkg-1.0: setup ok, preinst ok" \
        in result.stdout
    assert ">>> Remote merged dev-libs/binpkgrmpkg-1.0" in result.stdout
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
    )


def test_mrg_remote_merge_installs_a_fresh_package(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-4 fresh merge over local transport: image copied to ROOT,
    real CONTENTS + vdb entry written, no replace (nothing installed),
    postinst ran (non-fatal rule needs no failure here)."""
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    binpkg = (
        Path(fixture_env["PORTAGE_CONFIGROOT"])
        / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"
    )
    result = subprocess.run(
        [str(mrg_binary),
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         *_client_etc_args(tmp_path),
         "--remote-binpkg", str(binpkg)],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote merged dev-libs/binpkgrmpkg-1.0" in result.stdout
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()
    contents = (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0/CONTENTS").read_text()
    assert "obj /usr/share/binpkgrmpkg/payload-1.0.txt " in contents
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
    )


def test_a_real_merge_leaves_a_healthy_installed_state(
    mrg_binary, fixture_env, tmp_path
):
    """Properties 1 and 4 on the root a real merge leaves behind
    (`health_checker.check_installed`, written from the PMS, not from Portage).
    The empty root before the merge is the baseline, so only what the merge
    introduced can fail."""
    import health_checker

    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    before = health_checker.check_installed(root)
    binpkg = (
        Path(fixture_env["PORTAGE_CONFIGROOT"])
        / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"
    )
    result = subprocess.run(
        [str(mrg_binary),
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         *_client_etc_args(tmp_path),
         "--remote-binpkg", str(binpkg)],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 0, result.stderr
    baseline = frozenset(health_checker.finding_key(f) for f in before)
    after = health_checker.check_installed(root, baseline)
    assert [f for f in after if f.is_failure and not f.pre_existing] == []
    # The check looked at something: the merged package is in the state it read.
    assert "dev-libs/binpkgrmpkg-1.0" in {
        p.cpv for p in health_checker.installed_plan(root / "var/db/pkg").kept}
    # Not vacuous: break the merged entry and the same check must now fail.
    entry = root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0"
    (entry / "RDEPEND").write_text("dev-libs/not-installed\n")
    broken = health_checker.check_installed(root, baseline)
    assert [(f.property, f.atom) for f in broken if f.is_failure] == [
        ("runtime-deps", "dev-libs/not-installed")]


def test_mrg_remote_merge_replaces_a_same_slot_version(
    mrg_binary, fixture_env, tmp_path
):
    """Slice-4 replace over local transport: merge 1.0, then 2.0. The
    old hooks run from the old vdb env in Portage interleave order
    (setup/preinst new, prerm/postrm old, postinst new), the old payload
    and vdb entry are gone, and only 2.0 remains installed."""
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    pkgdir = Path(fixture_env["PORTAGE_CONFIGROOT"]) / "pkgdir/dev-libs"
    base = [str(mrg_binary),
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            *_client_etc_args(tmp_path)]
    first = subprocess.run(
        [*base, "--remote-workdir", str(tmp_path / "work1"),
         "--remote-binpkg", str(pkgdir / "binpkgrmpkg-1.0.tbz2")],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert first.returncode == 0, first.stderr
    second = subprocess.run(
        [*base, "--remote-workdir", str(tmp_path / "work2"),
         "--remote-binpkg", str(pkgdir / "binpkgrmpkg-2.0.tbz2")],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert second.returncode == 0, second.stderr
    assert ">>> Remote merged dev-libs/binpkgrmpkg-2.0" in second.stdout
    assert "MERGE_PRERM=ok binpkgrmpkg-1.0" in second.stdout
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
        "setup-2.0\npreinst-2.0\nprerm-1.0\npostrm-1.0\npostinst-2.0\n"
    )

def test_mrg_remote_merge_installs_over_loopback_ssh(
    mrg_binary, fixture_env, loopback_sshd, tmp_path
):
    """Slice-4 fresh merge over real SSH (light: unpack + phases + merge
    + vdb, no replace)."""
    binpkg = str(Path(FIXTURES_ROOT) / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2")
    result = subprocess.run(
        [str(mrg_binary), *_remote_binpkg_args(loopback_sshd, binpkg),
         *_client_etc_args(tmp_path)],
        capture_output=True, text=True, check=False,
        env=_remote_env(fixture_env, loopback_sshd),
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote merged dev-libs/binpkgrmpkg-1.0" in result.stdout
    root = Path(loopback_sshd["root"])
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0/CONTENTS").is_file()


def test_mrg_remote_bundle_missing_file_is_exit_1(mrg_binary, fixture_env, tmp_path):
    """Fail-early: a nonexistent `--remote-binpkg` fails after preflight
    setup but before any streaming, exit 1 with the path named."""
    root = tmp_path / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    result = subprocess.run(
        [str(mrg_binary),
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-binpkg", str(tmp_path / "nope.tbz2")],
        capture_output=True, text=True, check=False,
        env=fixture_env,
    )
    assert result.returncode == 1
    assert "not found" in result.stderr


def test_mrg_bare_deep_keeps_the_atom(mrg_binary, fixture_env):
    """Bare `-D` followed by an atom: Portage emerge's insert_optional_args
    does NOT swallow the atom (`cat/a` isn't a valid int), so `-D` stays
    bare (Portage inserted default `True`) and `cat/a` is forwarded as the
    target atom -- portuale's emerge then reports no ebuild for it."""
    result = subprocess.run(
        [str(mrg_binary), "-D", "cat/a"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert result.returncode == 1
    assert 'there are no ebuilds to satisfy "cat/a"' in result.stderr


def test_mrg_deep_consumes_a_space_separated_integer(mrg_binary, fixture_env):
    """`-D 2` is the Portage separate-valid-value spelling Portage emerge's
    insert_optional_args consumes (`2` is a valid int), joined into the
    explicit form before clap sees it and forwarded as `--deep=2`."""
    result = subprocess.run(
        [str(mrg_binary), "-D", "2", "-p", "dev-libs/newpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=fixture_env,
    )
    assert result.returncode == 0
    assert "[ebuild  N     ] dev-libs/newpkg-1.0" in result.stdout


def test_mrg_rejects_an_unrecognized_short_option(mrg_binary):
    result = subprocess.run(
        [str(mrg_binary), "-I"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 2
    assert "unexpected argument '-I' found" in result.stderr


def test_mrg_rejects_a_missing_required_value(mrg_binary):
    result = subprocess.run(
        [str(mrg_binary), "--color"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 2
    assert "a value is required for '--color <color>'" in result.stderr


def test_mrg_help_exits_zero(mrg_binary):
    """clap's own `-h`/`--help` are the Portage emerge spellings, render the
    whole for-real option surface, and exit 0."""
    for flag in ("-h", "--help"):
        result = subprocess.run(
            [str(mrg_binary), flag], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0
        assert "Usage:" in result.stdout
        assert "--pretend" in result.stdout
        assert "--unmerge" in result.stdout


def test_ebuild_install_phase_sees_config_derived_use(ebuild_binary, tmp_path):
    """A standalone `ebuild <file> <phase>` has no resolved graph entry,
    but Portage `doebuild_environment()` still exports the package's
    effective `USE` from the resolved config -- so `bin/ebuild.sh`'s
    `use()` works there too. `dev-libs/usebuildpkg` has
    `IUSE="buildflag"` (enabled for it in
    `fixtures/etc/portage/package.use`); a standalone `install` must see
    it on (its `src_install` records `use buildflag` into `${T}/state`).
    Before this the phase env left `USE=""` and recorded `off`. The
    `depend` phase deliberately keeps `USE=""` (metadata extraction must
    stay config-independent -- see `phase_default_use`)."""
    ebuild_path = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/usebuildpkg/usebuildpkg-1.0.ebuild"
    )
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    portage_tmpdir = tmp_path / "portage-tmpdir"
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)
    env["DISTDIR"] = str(tmp_path / "distdir")
    (tmp_path / "distdir").mkdir()
    # Env-layer flags: resolve_config folds the process env in, so the
    # standalone phase env carries them like a merge build's would.
    env["CFLAGS"] = "-O9 -pipe-standalone"
    env["MAKEOPTS"] = "-j9"

    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    state = portage_tmpdir / "portage/dev-libs/usebuildpkg-1.0/temp/state"
    assert state.read_text().strip() == "on"
    flags = portage_tmpdir / "portage/dev-libs/usebuildpkg-1.0/temp/flags"
    assert flags.read_text() == "CFLAGS=-O9 -pipe-standalone\nMAKEOPTS=-j9\n"


def test_ebuild_refuses_the_whole_list_when_one_command_is_refused(ebuild_binary, tmp_path):
    """One refused command in a list refuses the whole list before anything
    runs (portuale design; Portage's bin/ebuild would run `compile` first
    and fail later): rpm is refused by name and `compile` leaves no build
    directory behind."""
    portage_tmpdir = tmp_path / "tmp"
    portage_tmpdir.mkdir()
    result = subprocess.run(
        [str(ebuild_binary), "foo-1.0.ebuild", "compile", "rpm"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PORTAGE_TMPDIR": str(portage_tmpdir)},
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == RPM_REFUSAL
    assert list(portage_tmpdir.iterdir()) == []


def test_ebuild_accepts_a_real_value_option_without_misreading_its_value(ebuild_binary):
    """--color is a real ebuild option that takes a value (see
    bin/ebuild's own argparse setup) -- its value ("y") must not be
    misinterpreted as the ebuild file or an extra command."""
    result = subprocess.run(
        [str(ebuild_binary), "--color", "y", "foo-1.0.ebuild", "rpm"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == RPM_REFUSAL


def test_ebuild_accepts_the_inline_equals_form_of_a_value_option(ebuild_binary):
    result = subprocess.run(
        [str(ebuild_binary), "--color=y", "foo-1.0.ebuild", "rpm"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == RPM_REFUSAL


def test_ebuild_rejects_an_unrecognized_option(ebuild_binary):
    """Distinct from a real-but-unimplemented option: a token that isn't
    in bin/ebuild's own option surface at all is rejected immediately
    and specifically, unlike Portage bin/ebuild's own argparse (which uses
    parse_known_args and would silently swallow it into the positional
    args instead -- see ebuild.rs's doc comment for why portuale
    deviates)."""
    result = subprocess.run(
        [str(ebuild_binary), "--not-a-real-option", "foo-1.0.ebuild", "clean"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.strip() == 'ebuild: unrecognized option "--not-a-real-option"'


def test_ebuild_rejects_a_filename_not_ending_in_dot_ebuild(ebuild_binary):
    result = subprocess.run(
        [str(ebuild_binary), "foo-1.0.tar.gz", "clean"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.strip() == 'ebuild: "foo-1.0.tar.gz": does not end with ".ebuild"'


def test_ebuild_rejects_an_unrecognized_command(ebuild_binary):
    """"not-a-real-phase" isn't in doebuild()'s own validcommands list,
    so it must be rejected the same way Portage doebuild() itself would
    (exit 1), not silently accepted as if it were a real, merely
    unimplemented phase."""
    result = subprocess.run(
        [str(ebuild_binary), "foo-1.0.ebuild", "not-a-real-phase"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert (
        result.stderr.strip()
        == 'ebuild: "not-a-real-phase" is not one of the valid ebuild commands'
    )


def test_ebuild_rejects_missing_required_args(ebuild_binary):
    """Mirrors Portage bin/ebuild's own argparse parser.error() exit code
    (2) for "missing required args", distinct from the exit-1 "invalid
    input" cases above."""
    no_args = subprocess.run(
        [str(ebuild_binary)], capture_output=True, text=True, check=False
    )
    assert no_args.returncode == 2
    assert no_args.stderr.strip() == "ebuild: missing required args"

    no_command = subprocess.run(
        [str(ebuild_binary), "foo-1.0.ebuild"], capture_output=True, text=True, check=False
    )
    assert no_command.returncode == 2
    assert no_command.stderr.strip() == "ebuild: missing required args"


def test_ebuild_help_is_implemented(ebuild_binary):
    """-h/--help are real and implemented now (Portage bin/ebuild's own
    argparse auto-adds them) -- previously neither was even in
    ebuild_options.rs's own OPTIONS table at all, so a bare "--help"
    invocation used to be rejected as an unrecognized option instead of
    printing help and exiting 0."""
    result = subprocess.run(
        [str(ebuild_binary), "--help"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout.startswith(
        "ebuild: command-line interface to the Portuale package manager"
    )


def test_ebuild_short_help_alias_is_implemented(ebuild_binary):
    result = subprocess.run(
        [str(ebuild_binary), "-h"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert result.stdout.startswith(
        "ebuild: command-line interface to the Portuale package manager"
    )


def test_ebuild_help_wins_unconditionally_regardless_of_position_or_other_args(
    ebuild_binary,
):
    """Matches Portage bin/ebuild's own behavior: argparse's own -h/--help
    action is checked during parsing itself, so it wins no matter where
    it appears or what else (valid or not) accompanies it -- same
    precedent emerge's own --help already set."""
    for args in (
        ["foo-1.0.ebuild", "clean", "--help"],
        ["--not-a-real-option", "--help"],
        ["-h", "foo-1.0.ebuild"],
    ):
        result = subprocess.run(
            [str(ebuild_binary), *args], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, args
        assert result.stdout.startswith(
            "ebuild: command-line interface to the Portuale package manager"
        ), args


def test_ebuild_version_is_refused_by_name(ebuild_binary):
    """--version is recognized and refused by name: portuale's ebuild has
    no Portage version to report (rc 1, nothing on stdout)."""
    result = subprocess.run(
        [str(ebuild_binary), "--version", "foo-1.0.ebuild", "clean"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == (
        "ebuild: --version is not supported: portuale ebuild reports no Portage version\n"
    )


def test_ebuild_debug_flag_enables_real_set_x_tracing(ebuild_binary, tmp_path):
    """`--debug` is real, not a no-op: unlike every other `Kind::Boolean`
    ebuild option (still a pure no-op -- see the module docstring above),
    ebuild.rs sets Portage's `PORTAGE_DEBUG=1` in the phase environment, which
    triggers Portage `bin/ebuild.sh`'s own `set -x` guard (`bin/ebuild.sh`
    lines 479/680, `bin/phase-functions.sh`'s own phase-dispatch case
    branches) during real phase execution (task #54). This exercises
    task #54's real `pretend` phase (a fast, side-effect-free real phase)
    against the `mergepkg` fixture, not the dry-run stub -- so unlike
    every other test in this file, it needs its own writable ROOT/
    PORTAGE_TMPDIR rather than the shared, read-only fixture ROOT."""
    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/mergepkg/mergepkg-1.0.ebuild"
    )
    env = dict(os.environ)
    env["ROOT"] = str(tmp_path / "root")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    without_debug = subprocess.run(
        [str(ebuild_binary), ebuild_path, "pretend"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert not any(
        line.startswith("+") and ".sh:" in line.split(" ", 1)[0]
        for line in without_debug.stderr.splitlines()
    )

    # A fresh builddir for the second leg: since #351 S5 a stamped phase
    # prints Portage's skip pair instead of spawning (S0 cell
    # `s02-unpack-again`), so re-running `pretend` here would trace
    # nothing on either side — the `+ ` lines only exist when the phase
    # body actually spawns.
    debug_env = dict(env)
    debug_env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir-debug")
    with_debug = subprocess.run(
        [str(ebuild_binary), "--debug", ebuild_path, "pretend"],
        capture_output=True,
        text=True,
        check=True,
        env=debug_env,
    )
    # Since #351 S6 bash's stderr rides stdout through the foreground tee
    # (Portage S0 cells m01/m02), so the set-x trace shows up there.
    assert any(
        line.startswith("+") and ".sh:" in line.split(" ", 1)[0]
        for line in with_debug.stdout.splitlines()
    )


def _real_build_env(tmp_path):
    """`ROOT` stays the real, read-only fixture tree (`run_package`'s own
    real chain never writes under `ROOT` at all -- only `${D}`/`PKGDIR`,
    both `tmp_path`-relative here), matching how portuale's own manual
    verification of `ebuild <file> package` and `emerge --buildpkgonly`
    already proved this is safe. `PORTAGE_TMPDIR` gets a private dir
    like every other real-op helper (backlog #266): the default
    `/var/tmp/portage` is shared with the host system's Portage,
    whose root runs recreate category dirs as `portage:portage` and then
    the pre-clean dies with `Permission denied` for this user."""
    env = _fixture_env()
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    return env


def _gzip_make_conf_env(tmp_path, env):
    """Point `env` at a private copy of the fixture config root whose
    `make.conf` sets `BINPKG_COMPRESS="gzip"` (backlog Q6 of
    `batch-2026-09-26.md`). Portage never exports `BINPKG_COMPRESS`
    into a phase environment (`special_env_vars.environ_filter`), and
    the gpkg image is compressed by `bin/gpkg-helper.py`, which rebuilds
    `portage.settings` from that filtered env plus the config files -- so
    only a config-file value reaches the gpkg compressor; a calling-env
    one does not. The value keeps these tests off `zstd` (the Portage
    `make.globals` default) so they don't need it installed."""
    cfg = tmp_path / "cfg-gzip"
    if not cfg.exists():
        shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
        with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
            fh.write('\nBINPKG_COMPRESS="gzip"\n')
    # The configroot copy carries the fixture repo (with its
    # `profiles/updates` file) under a scratch path: runs with
    # ROOT=fixtures compare scratch-pathed record keys, so seed them
    # into the fixtures record (steady state), or the first run applies
    # the updates to the shared tree and prints the block.
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env.pop("BINPKG_COMPRESS", None)
    return env


def test_emerge_buildpkgonly_without_pretend_really_builds_a_binary_package(
    emerge_binary, tmp_path
):
    """The feature this whole slice is about: `emerge --buildpkgonly
    <atom>` -- deliberately WITHOUT `--pretend` -- is the one real,
    non-dry-run execution path portuale implements for `emerge`
    itself (see emerge_build.rs's own module doc comment). `packagepkg`
    RDEPENDs on `samepkg`, which the shared fixture ROOT already has an
    installed vdb entry for, so --buildpkgonly's own Portage depgraph gate
    (see the dry-run contract tests) has nothing to object to. With no
    `BINPKG_FORMAT` anywhere, the artefact is a `.gpkg.tar` -- Portage
    `cnf/make.globals:43`'s own default (backlog #173; the pre-#173 pin
    expected the old xpak `.tbz2` here). Backlog #185: a Portage non-`--pretend` run without `--ask`/`--tree`/`--verbose` shows no
    merge list (Portage `_emerge/actions.py:464-469`; m185 container probe,
    `emerge --oneshot --usepkgonly probe/probe-a` in six shapes) -- only
    the resolution-phase display (`Calculating dependencies ... done!`
    + the timing line) before the first `>>>`."""
    env = _real_build_env(tmp_path)
    env.pop("BINPKG_FORMAT", None)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert "[ebuild" not in result.stdout
    assert "Calculating dependencies ... done!" in result.stdout
    # Backlog #177: Portage `MergeListItem._start` prints
    # `Emerging (N of M) cpv::repo` (here `ROOT` is the fixture tree
    # itself); no `Installing`/`Completed` follows under `--buildpkgonly`
    # (Portage `PackageMerge._should_show_status`).
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout
    assert ">>> Installing" not in result.stdout

    gpkg = Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.gpkg.tar"
    assert gpkg.is_file()
    assert not (Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.tbz2").exists()

    with tarfile.open(gpkg, "r") as container:
        names = {Path(n).name for n in container.getnames()}
    assert "gpkg-1" in names
    assert "Manifest" in names

    packages = (Path(env["PKGDIR"]) / "Packages").read_text()
    assert "CPV: dev-libs/packagepkg-1.0" in packages
    assert "RDEPEND: dev-libs/samepkg" in packages
    assert "PATH: dev-libs/packagepkg-1.0.gpkg.tar" in packages


def test_emerge_buildpkgonly_packages_stanza_matches_portage_slot_and_digest_rules(
    emerge_binary, tmp_path
):
    """Backlog #188: a portuale-written `Packages` stanza follows Portage's
    stanza rules on the S0 shapes. Portage `bintree._pkgindex_entry`
    (`3rdparty/portage/lib/portage/dbapi/bintree.py:2289-2313`) plus
    `PackageIndex.write`
    (`3rdparty/portage/lib/portage/getbinpkg.py:153-177`): `SLOT` is
    omitted when it is the default `"0"` (`_pkgindex_default_pkg_data`,
    `bintree.py:609-629`; restored on read by `readBody`'s `setdefault`)
    and written verbatim otherwise, and the digest keys are the fixed
    `_pkgindex_hashes = ["MD5", "SHA1"]` (`bintree.py:548`), independent
    of `PORTAGE_CHECKSUM_FILTER`. Probed against Portage in
    `localhost/test-portuale:latest`: `l32/dep-a` (`SLOT="0"`, default
    config) has no `SLOT` line, `l32/slotpkg` (`SLOT="1"`) has
    `SLOT: 1`, and a `PORTAGE_CHECKSUM_FILTER='-SHA1'` rebuild of
    `dep-a` still writes both digests. `dev-libs/packagepkg` is the
    `SLOT="0"` shape here; the `SLOT="1"` shape is pinned by portuale's
    own `stanza_bytes_for_nondefault_slot_write_it_between_size_and_use`
    Rust unit test (no buildable non-default-`SLOT` fixture exists).
    Backlog #203: the same probe's `--buildpkg` stanza carries
    `REPO_REVISIONS: {}` (sync-less overlay: `_setup_repo_revisions`
    records an empty dict, `phase-functions.sh` still writes it), so
    the portuale stanza must too -- pinned below, not just in the
    `stanza_bytes_for_default_slot_omit_slot_and_keep_both_digests`
    Rust unit test, to prove the whole real-execution chain (phase env
    `PORTAGE_REPO_REVISIONS` -> Portage build-info writer -> archive ->
    index) end to end."""
    env = _real_build_env(tmp_path)
    env.pop("BINPKG_FORMAT", None)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout

    packages = (Path(env["PKGDIR"]) / "Packages").read_text()
    assert not any(
        line.startswith("SLOT:") for line in packages.splitlines()
    ), f"default SLOT must be omitted like Portage's:\n{packages}"
    assert any(
        line.startswith("MD5: ") for line in packages.splitlines()
    ), f"fixed MD5 digest missing:\n{packages}"
    assert any(
        line.startswith("SHA1: ") for line in packages.splitlines()
    ), f"fixed SHA1 digest missing:\n{packages}"
    assert any(
        line == "REPO_REVISIONS: {}" for line in packages.splitlines()
    ), f"sync-less REPO_REVISIONS must be carried like Portage's:\n{packages}"

    env["PORTAGE_CHECKSUM_FILTER"] = "-SHA1"
    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    packages = (Path(env["PKGDIR"]) / "Packages").read_text()
    assert any(
        line.startswith("MD5: ") for line in packages.splitlines()
    ), f"MD5 must survive the checksum filter:\n{packages}"
    assert any(
        line.startswith("SHA1: ") for line in packages.splitlines()
    ), f"SHA1 must survive the checksum filter like Portage's:\n{packages}"


def test_emerge_buildpkgonly_with_binpkg_format_gpkg_builds_a_real_gpkg_tar(
    emerge_binary, tmp_path
):
    """`BINPKG_FORMAT=gpkg` routes real, unmodified `bin/misc-functions.sh
    __dyn_package` to real, unmodified `bin/gpkg-helper.py compress`
    (Portage `portage.gpkg.gpkg().compress()`) instead of the xpak
    `xpak-helper.py` path -- producing a genuine `<cat>/<pf>.gpkg.tar`
    (an outer tar of `gpkg-1` / `metadata.tar.<comp>` / `image.tar.<comp>`
    / `Manifest`). `BINPKG_COMPRESS=gzip` keeps this off `zstd` (the real
    default) so the test doesn't need it installed."""
    env = _real_build_env(tmp_path)
    env["BINPKG_FORMAT"] = "gpkg"
    env = _gzip_make_conf_env(tmp_path, env)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout

    gpkg = Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.gpkg.tar"
    assert gpkg.is_file()
    assert not (Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.tbz2").exists()

    with tarfile.open(gpkg, "r") as container:
        names = {Path(n).name for n in container.getnames()}
    assert "gpkg-1" in names
    assert "metadata.tar.gz" in names
    assert "image.tar.gz" in names
    assert "Manifest" in names

    packages = (Path(env["PKGDIR"]) / "Packages").read_text()
    assert "CPV: dev-libs/packagepkg-1.0" in packages
    assert "PATH: dev-libs/packagepkg-1.0.gpkg.tar" in packages


def test_emerge_buildpkgonly_make_conf_binpkg_format_xpak_is_obeyed(
    emerge_binary, tmp_path
):
    """Backlog #173: `BINPKG_FORMAT` follows the full config chain --
    calling env over `make.conf` over profile over `make.globals`
    (Portage `config` precedence). Hermetically: copy the configroot and
    put `BINPKG_FORMAT="xpak"` in the copy's `make.conf` (no calling-env
    value). The build then names the old xpak `.tbz2` with Portage
    `XPAKPACK` bytes; setting the calling env to `gpkg` on top flips
    that same config back to `.gpkg.tar`, proving the env beats
    `make.conf`. No new fixture ebuild: `packagepkg` is reused, so no
    md5-cache entry is needed."""
    import shutil

    cfg = tmp_path / "cfg173"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write('\nBINPKG_FORMAT="xpak"\n')
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))

    env = _real_build_env(tmp_path)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env.pop("BINPKG_FORMAT", None)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout
    tbz2 = Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.tbz2"
    assert tbz2.is_file()
    assert b"XPAKPACK" in tbz2.read_bytes()
    assert not (Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.gpkg.tar").exists()

    env["BINPKG_FORMAT"] = "gpkg"
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout
    assert (Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.gpkg.tar").is_file()


def test_emerge_buildpkgonly_make_conf_binpkg_chain_is_obeyed(
    emerge_binary, tmp_path
):
    """Backlog #180: `PKGDIR` and `BINPKG_COMPRESS` follow the full
    config chain -- calling env over `make.conf` over profile over
    `make.globals` (Portage `config` precedence) -- for `xpak` runs, with
    the Q6 carve-out for `gpkg` runs: Portage's `environ_filter`
    (`special_env_vars.py:280-281`) keeps a calling-environment
    `BINPKG_COMPRESS` out of the phase env, and `bin/gpkg-helper.py`
    rebuilds `portage.settings` from that filtered env plus the config
    files (pmtest `bf0692f`: env-only `gzip` still compresses `zst`,
    `make.conf` `gzip` compresses `.gz`), so for `gpkg` only a
    config-file value reaches the compressor. Hermetically: copy the
    configroot; the copy's `make.conf` sets `PKGDIR` (a tmp dir),
    `BINPKG_FORMAT="xpak"` and `BINPKG_COMPRESS="gzip"`, with no
    calling-env values. The build then lands the old xpak `.tbz2` with
    gzip magic (`1f 8b`) under the configured dir -- proving both
    `make.conf` values are read, not ignored. Setting the calling env
    to another `PKGDIR` plus `BINPKG_COMPRESS="bzip2"` on top flips
    that same config to bzip2 bytes (`BZh`) under the env dir --
    proving the env beats `make.conf` for `xpak`. Finally, calling-env
    `BINPKG_FORMAT="gpkg"` (which beats the `make.conf` `xpak` per
    #173) with the calling-env `bzip2` still standing builds a
    `.gpkg.tar` whose members are `metadata.tar.gz`/`image.tar.gz` --
    proving the env `BINPKG_COMPRESS` does *not* beat `make.conf` for
    `gpkg`. No new fixture ebuild: `packagepkg` is reused, so no
    md5-cache entry is needed."""
    import shutil

    cfg = tmp_path / "cfg180"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    pkgdir_conf = tmp_path / "pkgdir-conf"
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write(f'\nPKGDIR="{pkgdir_conf}"\n')
        fh.write('\nBINPKG_FORMAT="xpak"\n')
        fh.write('\nBINPKG_COMPRESS="gzip"\n')
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))

    env = _real_build_env(tmp_path)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env.pop("PKGDIR", None)
    env.pop("BINPKG_FORMAT", None)
    env.pop("BINPKG_COMPRESS", None)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout
    tbz2 = pkgdir_conf / "dev-libs/packagepkg-1.0.tbz2"
    assert tbz2.is_file(), sorted(p.name for p in pkgdir_conf.rglob("*"))
    assert tbz2.read_bytes()[:2] == b"\x1f\x8b", (
        "the make.conf BINPKG_COMPRESS=gzip must reach the xpak pipe"
    )

    # Calling env over the same make.conf: another PKGDIR, bzip2 wins.
    pkgdir_env = tmp_path / "pkgdir-env"
    env["PKGDIR"] = str(pkgdir_env)
    env["BINPKG_COMPRESS"] = "bzip2"
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    tbz2 = pkgdir_env / "dev-libs/packagepkg-1.0.tbz2"
    assert tbz2.is_file(), sorted(p.name for p in pkgdir_env.rglob("*"))
    assert tbz2.read_bytes()[:3] == b"BZh", (
        "the calling-env BINPKG_COMPRESS=bzip2 must beat make.conf gzip for xpak"
    )

    # Q6: the same calling-env bzip2 loses to make.conf gzip for gpkg.
    env["BINPKG_FORMAT"] = "gpkg"
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    gpkg = pkgdir_env / "dev-libs/packagepkg-1.0.gpkg.tar"
    assert gpkg.is_file(), sorted(p.name for p in pkgdir_env.rglob("*"))
    with tarfile.open(gpkg, "r") as container:
        names = {Path(n).name for n in container.getnames()}
    assert "metadata.tar.gz" in names, (
        "the make.conf BINPKG_COMPRESS=gzip must beat the calling-env "
        f"bzip2 for gpkg, got {sorted(names)}"
    )
    assert "image.tar.gz" in names


def test_emerge_buildpkgonly_make_conf_bzip2_command_is_obeyed(
    emerge_binary, tmp_path
):
    """Backlog #180: `PORTAGE_BZIP2_COMMAND` follows the full chain too
    -- calling env over `make.conf`/profile/`make.globals` (Portage
    `cnf/make.globals:105` defaults it to `bzip2`) -- for *both*
    formats, since the key is whitelisted into the phase env, never
    `environ_filter`ed (`special_env_vars.py:143`, absent from `:257`).
    Hermetically: copy the configroot; the copy's `make.conf` sets
    `BINPKG_FORMAT="xpak"`, `BINPKG_COMPRESS="bzip2"` and a bogus
    `PORTAGE_BZIP2_COMMAND`. The build then fails (no
    `PORTAGE_COMPRESSION_COMMAND` reaches Portage `__dyn_package`, which
    dies on its own guard) -- proving the `make.conf` value is read.
    Setting the calling env to the real `bzip2` on top succeeds with
    `BZh` bytes -- proving the env beats `make.conf`. `packagepkg` is
    reused, so no md5-cache entry is needed."""
    import shutil

    cfg = tmp_path / "cfg180bzip2"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write('\nBINPKG_FORMAT="xpak"\n')
        fh.write('\nBINPKG_COMPRESS="bzip2"\n')
        fh.write('\nPORTAGE_BZIP2_COMMAND="definitely-not-a-compressor-180"\n')
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))

    env = _real_build_env(tmp_path)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env.pop("BINPKG_FORMAT", None)
    env.pop("BINPKG_COMPRESS", None)
    env.pop("PORTAGE_BZIP2_COMMAND", None)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode != 0, (result.stdout, result.stderr)
    assert not (Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.tbz2").exists()

    env["PORTAGE_BZIP2_COMMAND"] = "bzip2"
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    tbz2 = Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.tbz2"
    assert tbz2.is_file()
    assert tbz2.read_bytes()[:3] == b"BZh"


def test_emerge_buildpkgonly_per_entry_binpkg_compress_from_package_env(
    emerge_binary, tmp_path
):
    """Portage `--buildpkgonly` reads `BINPKG_COMPRESS` from the package's
    own settings (`doebuild.py:697`, reached through its `package.env`
    match) for the xpak pipe -- backlog #147 S2, oracle S0 B-xpak:
    Portage writes a gzip artefact for the matched package (magic
    `1f 8b`) and the run-wide fallback for its neighbour. The gpkg
    half is deliberately not pinned here: Portage's `gpkg-helper.py`
    reads the *run-wide* settings (`bin/gpkg-helper.py:49`), so
    per-entry compression is xpak-only by Portage's own rule (S0
    B-gpkg). The run-wide value is deliberately left unset (no
    calling-env `BINPKG_COMPRESS`): Portage lets the calling
    environment beat `package.env` for a scalar (#101's
    `[run-wide, pkg, calling-env]` order), so a calling-env value
    would mask the match on both sides -- the unmatched neighbour
    pins the `bzip2` fallback both sides compute with no
    `BINPKG_COMPRESS` anywhere (Portage's own `.get` default,
    `doebuild.py:697`; fixture roots carry no `make.globals`
    layer). Both artefacts stay on the single-instance layout: S2
    moves no layout (that is the STOPPED S1 arm, not this slice).
    `dev-libs/penvcmppkg` is the twin fixture that isolates the
    compressor (its ebuild records nothing); `dev-libs/packagepkg`
    is the unmatched neighbour (its RDEPEND is vdb-satisfied like
    the other `--buildpkgonly` pins)."""
    env = _real_build_env(tmp_path)
    env["BINPKG_FORMAT"] = "xpak"
    for atom in ("dev-libs/penvcmppkg", "dev-libs/packagepkg"):
        result = subprocess.run(
            [str(emerge_binary), "--buildpkgonly", atom],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        assert f">>> Emerging (1 of 1) {atom}-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout

    def magic(path):
        data = Path(path).read_bytes()[:4]
        assert len(data) == 4, f"{path} should hold a real archive"
        return data

    matched = Path(env["PKGDIR"]) / "dev-libs/penvcmppkg-1.0.tbz2"
    assert matched.is_file()
    assert magic(matched) == b"\x1f\x8b\x08\x00", (
        "the package.env BINPKG_COMPRESS=gzip match must reach the "
        "xpak pipe for this package only"
    )
    neighbour = Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.tbz2"
    assert neighbour.is_file()
    # Portage's make.globals default is BINPKG_COMPRESS="zstd" (embedded, #384).
    assert magic(neighbour) == b"\x28\xb5\x2f\xfd", (
        "the unmatched neighbour keeps the run-wide zstd default bytes"
    )


def test_emerge_buildpkg_layout_stays_run_wide_with_per_entry_build_id(
    emerge_binary, tmp_path
):
    """Backlog #147 S1 ruling (i): the binpkg layout is run-wide-only
    (Portage's bintree binds its allocator once, `bintree.py:529-531`),
    while `BUILD_ID` follows the entry's own token (Portage
    `EbuildBinpkg.py:47-48`) -- oracle S0 A2/D2. An overlay config
    (copytree precedent:
    `test_standalone_ebuild_setup_sees_the_per_package_features`)
    negates the token for `dev-libs/packagepkg` only, with the
    overlay `make.conf` putting run-wide multi-instance ON for
    both sides: both packages take the multi path (the
    negation moves no layout), the unnegated twin's index stanza
    carries `BUILD_ID`, the negated neighbour's omits it. `EMERGE
    -b` exercises the merge-side `package_after_install` call
    (the `--buildpkgonly` twin shape is Rust-pinned); both merges
    land rc 0 in a throwaway ROOT. Layering note: run-wide ON comes
    from the overlay `make.conf` (config layer), and the calling
    `FEATURES` carries only `buildpkg` -- a calling-env token
    would re-add what `package.env` removes on both sides (#101
    order, probed live in S1 D4: negation + calling token still
    exports `BUILD_ID`)."""
    import shutil

    cfg = tmp_path / "cfg147s1"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    (cfg / "etc" / "portage" / "env" / "penv-nomulti").write_text(
        'FEATURES="-binpkg-multi-instance"\n'
    )
    with (cfg / "etc" / "portage" / "package.env").open("a") as fh:
        fh.write("dev-libs/packagepkg penv-nomulti\n")
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write('FEATURES="${FEATURES} binpkg-multi-instance"\n')
    root = tmp_path / "root147s1"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    pkgdir = tmp_path / "pkgdir147s1"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt147s1")
    env["PKGDIR"] = str(pkgdir)
    env["FEATURES"] = "buildpkg"
    env.pop("BINPKG_COMPRESS", None)
    env.pop("BINPKG_FORMAT", None)
    # Steady state for this scratch ROOT (the copied configroot's repos
    # resolve under scratch paths): without their keys the run applies
    # the fixture updates here, as Portage does on a fresh root.
    seed_updates_record(root, configroot_updates_dirs(cfg))
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/penvcmppkg", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr

    # Backlog #173: no `BINPKG_FORMAT` configured here, so the Portage
    # `make.globals` default (`gpkg`) names the multi-instance
    # artefacts -- the pre-#173 pin expected the old xpak `.xpak` here.
    twin = pkgdir / "dev-libs/penvcmppkg/penvcmppkg-1.0-1.gpkg.tar"
    assert twin.is_file(), "run-wide multi layout for the unnegated twin"
    negated = pkgdir / "dev-libs/packagepkg/packagepkg-1.0-1.gpkg.tar"
    assert negated.is_file(), "run-wide multi layout despite the negation"

    stanzas = (pkgdir / "Packages").read_text().split("\n\n")

    def stanza(cpv):
        return next(b for b in stanzas if f"CPV: {cpv}\n" in b)

    assert any(
        line.startswith("BUILD_ID: ")
        for line in stanza("dev-libs/penvcmppkg-1.0").splitlines()
    ), "the unnegated twin exports its BUILD_ID"
    assert all(
        not line.startswith("BUILD_ID")
        for line in stanza("dev-libs/packagepkg-1.0").splitlines()
    ), "the negated neighbour exports none"


# Portage's own committed GnuPG test keyring
# (`3rdparty/portage/lib/portage/tests/.gnupg` -- the same keys Portage's
# own `test_gpkg_gpg.py` signs with): trusted `0x5D90EA06352177F6`,
# untrusted `0x8812797DDF1DD192`, both with passphrase `GentooTest`.
_GNUPG_FIXTURE_HOME = (
    Path(FIXTURES_ROOT).parent / "3rdparty/portage/lib/portage/tests/.gnupg"
)
_GPG_TRUSTED_KEY = "0x5D90EA06352177F6"


def _copy_gnupg_home(dest):
    """A writable copy of the committed test keyring (`gpg` refuses a
    homedir it doesn't own outright, and signs/verifies with lock files
    inside it -- the committed tree itself must stay read-only)."""
    shutil.copytree(_GNUPG_FIXTURE_HOME, dest)
    os.chmod(dest, 0o700)


def _kill_gpg_agent(home):
    """Best-effort `gpg-agent` shutdown (a signing `gpg` daemonizes its
    agent, which would otherwise outlive the test session -- Portage's own `conftest.py` does the same)."""
    subprocess.run(
        ["gpgconf", "--homedir", str(home), "--kill", "all"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def _signing_env(env, home):
    """Portage `BINPKG_GPG_SIGNING_*` configuration against a test keyring
    (mirroring Portage's own `ResolverPlayground` test setup, minus the
    `flock` wrapper -- no `/run/lock` dependency)."""
    gpg = shutil.which("gpg") or "/usr/bin/gpg"
    env["BINPKG_GPG_SIGNING_BASE_COMMAND"] = (
        f"{gpg} --sign --armor --batch --no-tty --yes "
        "--pinentry-mode loopback --passphrase GentooTest [PORTAGE_CONFIG]"
    )
    env["BINPKG_GPG_SIGNING_DIGEST"] = "SHA512"
    env["BINPKG_GPG_SIGNING_GPG_HOME"] = str(home)
    env["BINPKG_GPG_SIGNING_KEY"] = _GPG_TRUSTED_KEY
    return env


def test_emerge_buildpkgonly_with_binpkg_signing_builds_a_signed_gpkg(
    emerge_binary, tmp_path
):
    """Portage `FEATURES=binpkg-signing` (`gpkg.gpkg.create_signature`,
    `gpkg.py:790`): the real, unmodified `bin/gpkg-helper.py compress`
    signs the `metadata.tar`/`image.tar` members (detached `.sig`
    sidecars) and clear-signs the `Manifest` itself, configured via the
    real `BINPKG_GPG_SIGNING_*` env passthrough
    (`ebuild_package::invoke_dyn_package`). `BINPKG_COMPRESS=gzip` keeps
    this off `zstd` like the unsigned gpkg test above."""
    if shutil.which("gpg") is None:
        pytest.skip("gpg not available")
    home = tmp_path / "gnupg"
    _copy_gnupg_home(home)
    try:
        env = _real_build_env(tmp_path)
        env["BINPKG_FORMAT"] = "gpkg"
        env = _gzip_make_conf_env(tmp_path, env)
        env["FEATURES"] = "binpkg-signing"
        _signing_env(env, home)
        result = subprocess.run(
            [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout

        gpkg = Path(env["PKGDIR"]) / "dev-libs/packagepkg-1.0.gpkg.tar"
        assert gpkg.is_file()
        with tarfile.open(gpkg, "r") as container:
            names = {Path(n).name for n in container.getnames()}
            assert "metadata.tar.gz.sig" in names
            assert "image.tar.gz.sig" in names
            manifest = container.extractfile("packagepkg-1.0/Manifest").read()
        assert b"-----BEGIN PGP SIGNED MESSAGE-----" in manifest
        assert b"DATA metadata.tar.gz " in manifest
    finally:
        _kill_gpg_agent(home)


def test_emerge_buildpkgonly_with_binpkg_signing_but_no_key_is_rejected(
    emerge_binary, tmp_path
):
    """Portage `_emerge/actions.py:623-646`'s own pre-build gate: with
    `FEATURES=binpkg-signing` but no `BINPKG_GPG_SIGNING_GPG_HOME`/`KEY`
    configured, Portage prints `!!! {var} is not set` and exits 1 *before*
    building anything."""
    env = _real_build_env(tmp_path)
    env["BINPKG_FORMAT"] = "gpkg"
    env = _gzip_make_conf_env(tmp_path, env)
    env["FEATURES"] = "binpkg-signing"
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode != 0
    assert "!!! BINPKG_GPG_SIGNING_GPG_HOME is not set" in (
        result.stderr + result.stdout
    )
    assert not (Path(env["PKGDIR"]) / "dev-libs").exists()


def _signed_binhost_env(tmp_path, home):
    """An ad-hoc config: a `file://` binhost serving the committed
    *signed* `gpgsignedpkg` fixture (copied in with a matching `Packages`
    index entry, mirroring the `remotebinpkg` fixture entry's shape),
    and a tmp `ROOT` to merge into. Returns the env dict."""
    import hashlib

    cfg = tmp_path / "cfg"
    repo = tmp_path / "repo"
    binhost = tmp_path / "binhost"
    pkgdir = tmp_path / "pkgdir"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("main\n")
    (repo / "profiles/make.defaults").write_text('ACCEPT_KEYWORDS="amd64"\n')
    (cfg / "etc/portage/repos.conf").write_text(
        "[DEFAULT]\nmain-repo = main\n\n[main]\nlocation = " + str(repo) + "\n"
    )
    (cfg / "etc/portage/binrepos.conf").write_text(
        "[signedhost]\nsync-uri = file://" + str(binhost) + "\npriority = 1\n"
    )
    (cfg / "etc/portage/make.conf").write_text('PKGDIR="' + str(pkgdir) + '"\n')
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles")

    src = Path(FIXTURES_ROOT) / "pkgdir/dev-libs/gpgsignedpkg-1.0.gpkg.tar"
    (binhost / "dev-libs").mkdir(parents=True)
    shutil.copy(src, binhost / "dev-libs/gpgsignedpkg-1.0.gpkg.tar")
    body = (binhost / "dev-libs/gpgsignedpkg-1.0.gpkg.tar").read_bytes()
    (binhost / "Packages").write_text(
        "TIMESTAMP: 0\nVERSION: 0\n\n"
        "CPV: dev-libs/gpgsignedpkg-1.0\n"
        "DEFINED_PHASES: -\n"
        "DESCRIPTION: signed test package\n"
        "EAPI: 8\n"
        "IUSE:\n"
        "KEYWORDS: amd64\n"
        "REPO: gentoo\n"
        f"SIZE: {len(body)}\n"
        f"MD5: {hashlib.md5(body).hexdigest()}\n"
        "SLOT: 0\n"
        "USE:\n"
        "PATH: dev-libs/gpgsignedpkg-1.0.gpkg.tar\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_OVERRIDE_EPREFIX"] = str(root)  # binrepo default location
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    # `PKGDIR` follows the full chain at portuale's CLI boundary
    # (backlog #180: calling env over `make.conf`/profile/
    # `make.globals`) -- the env value here wins over the identical
    # `make.conf` one, so the download still lands in this dir.
    env["PKGDIR"] = str(pkgdir)
    env["BINPKG_GPG_VERIFY_GPG_HOME"] = str(home)
    write_repo_categories(repo)
    return env


def test_emerge_getbinpkgonly_merges_a_signed_gpkg_after_verifying(
    emerge_binary, tmp_path
):
    """The full round trip: a `file://` binhost serves the committed
    signed fixture; `emerge --getbinpkgonly` (no `--pretend`)
    downloads it, verifies the Manifest clear-sign + detached `.sig`
    sidecars against the test keyring (Portage `_verify_binpkg`'s own GPG
    layer), and merges it -- image file under `ROOT`, real vdb entry."""
    if shutil.which("gpg") is None:
        pytest.skip("gpg not available")
    home = tmp_path / "gnupg"
    _copy_gnupg_home(home)
    env = _signed_binhost_env(tmp_path, home)
    result = subprocess.run(
        [str(emerge_binary), "--getbinpkgonly", "dev-libs/gpgsignedpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    # Backlog #177: Portage `MergeListItem._start`'s binary arm prints
    # `Emerging binary (N of M) cpv::repo` (`REPO: gentoo` is the
    # fixture `Packages` index's own claim); `Installing`/`Completed`
    # follow from Portage `PackageMerge`.
    assert f">>> Emerging binary (1 of 1) dev-libs/gpgsignedpkg-1.0::gentoo for {env['ROOT']}" in result.stdout
    assert f">>> Installing (1 of 1) dev-libs/gpgsignedpkg-1.0::gentoo to {env['ROOT']}" in result.stdout
    assert f">>> Completed (1 of 1) dev-libs/gpgsignedpkg-1.0::gentoo to {env['ROOT']}" in result.stdout
    root = Path(env["ROOT"])
    assert (root / "hello.txt").is_file()
    assert "signed hello" in (root / "hello.txt").read_text()
    assert (root / "var/db/pkg/dev-libs/gpgsignedpkg-1.0/CONTENTS").is_file()


def test_emerge_getbinpkgonly_rejects_a_signed_gpkg_from_an_unknown_key(
    emerge_binary, tmp_path
):
    """Same round trip, but the verify keyring is empty: no `GOODSIG`
    from a trusted key is possible, so the merge fails with Portage's own
    "signed with at least one unknown key" failure -- and nothing is
    merged. Proves verification is enforced, not merely attempted."""
    if shutil.which("gpg") is None:
        pytest.skip("gpg not available")
    home = tmp_path / "gnupg-empty"
    home.mkdir()
    os.chmod(home, 0o700)
    try:
        env = _signed_binhost_env(tmp_path, home)
        result = subprocess.run(
            [str(emerge_binary), "--getbinpkgonly", "dev-libs/gpgsignedpkg"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert result.returncode != 0
        assert "GnuPG verification failed" in (result.stderr + result.stdout)
        assert "unknown key" in (result.stderr + result.stdout)
        root = Path(env["ROOT"])
        assert not (root / "var/db/pkg/dev-libs/gpgsignedpkg-1.0").exists()
        assert not (root / "hello.txt").exists()
    finally:
        _kill_gpg_agent(home)


def test_emerge_buildpkgonly_multi_instance_gpkg_exports_a_real_build_id(
    emerge_binary, tmp_path
):
    """Portage `EbuildBinpkg._start`'s own condition, exactly: `if
    "binpkg-multi-instance" in self.settings.features: self.settings[
    "BUILD_ID"] = str(build_id)` (`EbuildBinpkg.py:47-48`). Previously
    `BUILD_ID` was never exported to the `package` phase at all, so the
    archive itself never got a real `build-info/BUILD_ID` file (only the
    `$PKGDIR/Packages` *index* entry carried it) -- `invoke_dyn_package`
    now exports it whenever one is allocated. `FEATURES=packdebug
    splitdebug` is added here too: Portage `__generate_packdebug` needs
    that same `BUILD_ID` and was consequently dead code regardless of
    what was requested; with no compiled binaries to strip in this
    fixture its own early-return guard is a clean no-op, but the whole
    build must still succeed with the feature turned on."""
    env = _real_build_env(tmp_path)
    env["BINPKG_FORMAT"] = "gpkg"
    env = _gzip_make_conf_env(tmp_path, env)
    env["FEATURES"] = "binpkg-multi-instance packdebug splitdebug"
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {FIXTURES_ROOT}" in result.stdout

    # Portage `bintree._allocate_filename_multi`: `<cat>/<pn>/<pf>-<build_id>.gpkg.tar`.
    gpkg = Path(env["PKGDIR"]) / "dev-libs/packagepkg/packagepkg-1.0-1.gpkg.tar"
    assert gpkg.is_file()

    with tarfile.open(gpkg, "r") as container:
        with tarfile.open(
            fileobj=container.extractfile("packagepkg-1.0-1/metadata.tar.gz"), mode="r"
        ) as metadata:
            build_id = metadata.extractfile("metadata/BUILD_ID").read().decode().strip()
    assert build_id == "1"

    packages = (Path(env["PKGDIR"]) / "Packages").read_text()
    assert "BUILD_ID: 1" in packages
    assert "PATH: dev-libs/packagepkg/packagepkg-1.0-1.gpkg.tar" in packages


def test_emerge_buildpkgonly_with_pretend_stays_dry_run(emerge_binary, tmp_path):
    """The exact same atom as the real-build test above, but with
    `--pretend` also given -- must stay a pure dry-run report, matching
    Portage's own `--pretend` always suppressing every real action
    regardless of what else is requested alongside it."""
    env = _real_build_env(tmp_path)
    result = subprocess.run(
        [str(emerge_binary), "--pretend", "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert strip_pretend_preamble(result.stdout).strip() == f'[ebuild  N     ] dev-libs/packagepkg-1.0 to {FIXTURES_ROOT}'
    assert "Building binary" not in result.stdout
    assert not (Path(env["PKGDIR"]) / "dev-libs").exists()


def test_emerge_regen_regenerates_md5_cache_from_the_depend_phase(
    emerge_binary, tmp_path
):
    """`emerge --regen` (Portage action_regen -> MetadataRegen): run every
    ebuild's `depend` phase and (re)write `metadata/md5-cache/<cat>/<pf>`
    in Portage's `portage.cache.flat_hash` format -- sorted keys, empty values
    omitted, `_md5_=<md5 of the ebuild>` last. Exercised on a tiny
    standalone repo so it stays fast. Then a resolve against the freshly
    generated cache must work."""
    import hashlib

    repo = tmp_path / "repo"
    (repo / "dev-libs" / "regenpkg").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("regentest\n")
    (repo / "profiles" / "categories").write_text("dev-libs\n")
    ebuild = repo / "dev-libs" / "regenpkg" / "regenpkg-1.0.ebuild"
    ebuild_text = (
        'EAPI=8\n'
        'DESCRIPTION="regen test"\n'
        'SLOT="0"\n'
        'KEYWORDS="amd64"\n'
        'IUSE="foo"\n'
        'RDEPEND="dev-libs/other"\n'
    )
    ebuild.write_text(ebuild_text)

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = regentest\n\n[regentest]\nlocation = {repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    result = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "Regenerating cache entries..." in result.stdout
    assert "Processing dev-libs/regenpkg" in result.stdout
    assert result.stdout.rstrip().endswith("done!")

    entry = repo / "metadata" / "md5-cache" / "dev-libs" / "regenpkg-1.0"
    md5 = hashlib.md5(ebuild_text.encode()).hexdigest()
    assert entry.read_text() == (
        "DEFINED_PHASES=-\n"
        "DESCRIPTION=regen test\n"
        "EAPI=8\n"
        "IUSE=foo\n"
        "KEYWORDS=amd64\n"
        "RDEPEND=dev-libs/other\n"
        "SLOT=0\n"
        f"_md5_={md5}\n"
    )

    # `--pretend` is rejected outright (Portage actions.py:4106).
    rej = subprocess.run(
        [str(emerge_binary), "-p", "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert rej.returncode == 1
    profile_warning = (
        f"!!! No profile is selected: {cfg / 'etc/portage/make.profile'} does not exist.\n"
        "!!! Most merges will fail. Make it a symlink to a profile in\n"
        f"!!! {repo / 'profiles'}/ (\"eselect profile list\" shows them)."
    )
    assert rej.stderr.strip() == (
        profile_warning
        + "\nemerge: The 'regen' action does not support '--pretend'."
    )


def test_cache_less_repo_metadata_falls_back_to_the_depend_phase(
    emerge_binary, tmp_path
):
    """#41 C2: a repo with no `metadata/md5-cache` resolves through the
    registered depend-phase metadata provider -- Portage `porttree.py`'s
    ebuild fallback (`_pull_valid_cache` miss -> `doobuild(mydo="depend")`,
    C0's oracle: `emerge -p porttest/docs` resolves to
    `[ebuild  N] porttest/docs-1.0`). The provider is registered by the
    binary's `main` (`portage_repo::register_aux_metadata_provider`), so
    this runs the production path end to end. Rust-only (D2); the C3
    slice adds the `depcachedir` write-back on top."""
    import shutil

    repo_root = Path(__file__).resolve().parents[1]
    overlay = repo_root / "differential-test-bed" / "images" / "overlay" / "porttest"
    repo = tmp_path / "porttest-repo"
    shutil.copytree(overlay, repo)
    # The staged copy stands alone: its `masters = gentoo` layout has no
    # matching repo in this config root, and no profile is needed for
    # these dependency-free fixtures.
    layout = repo / "metadata" / "layout.conf"
    if "masters" in layout.read_text():
        layout.write_text(
            "\n".join(
                ln
                for ln in layout.read_text().splitlines()
                if not ln.startswith("masters")
            )
            + "\n"
        )
    cache = repo / "metadata" / "md5-cache"
    assert cache.is_dir()
    shutil.rmtree(cache)

    cfg = tmp_path / "cfg"
    # `symlinks=True`: the fixtures config root's `make.profile` is a
    # relative symlink into `repo/profiles/default`; copying it as a
    # directory would break its own `parent` resolution.
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "repos.conf" / "repos.conf").open("a") as fh:
        fh.write(f"\n[porttest]\nlocation = {repo}\n")
    # Steady state for the copied configroot's repo paths: ROOT and the
    # running root are the fixtures, so without the scratch-pathed keys
    # the run would apply the fixture updates to the shared tree (as
    # Portage does on a fresh root) and print the block.
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = FIXTURES_ROOT
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    result = subprocess.run(
        [str(emerge_binary), "--pretend", "porttest/docs"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert strip_pretend_preamble(result.stdout).splitlines() == [f'[ebuild  N     ] porttest/docs-1.0 to {FIXTURES_ROOT}']
    # The cache really was absent (the resolution above is the fallback).
    assert not cache.exists()

    # Concurrent resolutions share the builddir (`PORTAGE_TMPDIR`) but not
    # the depend phase's metadata hand-off: Portage reads it from a private
    # pipe. A fixed file name there let one process delete another's
    # metadata and report "no ebuilds" (found by the corpus replay,
    # docs/second_python_copy_removal.md §9).
    procs = [
        subprocess.Popen(
            [str(emerge_binary), "--pretend", "porttest/docs"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for _ in range(16)
    ]
    outputs = [p.communicate() + (p.returncode,) for p in procs]
    assert all(
        rc == 0 and strip_pretend_preamble(out).splitlines() == [f'[ebuild  N     ] porttest/docs-1.0 to {FIXTURES_ROOT}']
        for out, _, rc in outputs
    ), outputs

    # Control: with the committed cache restored, the same resolve works
    # from the cache path (no provider needed), byte-identical output.
    shutil.copytree(overlay / "metadata" / "md5-cache", cache)
    again = subprocess.run(
        [str(emerge_binary), "--pretend", "porttest/docs"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert again.returncode == 0, (again.stdout, again.stderr)
    assert again.stdout == result.stdout


def test_cache_less_repo_metadata_is_written_to_the_depcache(emerge_binary, tmp_path):
    """#41 C3: Portage keeps a regenerated `depend`-phase metadata dict in the
    writable `depcachedir` in its flat `md5-dict` layout
    (`<depcachedir>/<repo path without the leading '/'>/<cat>/<pf>`,
    `cache/flat_hash.py:20-22`, C0's oracle) and `_pull_valid_cache`
    reads it back before re-running the phase; an ebuild whose content
    no longer matches the entry's `_md5_` invalidates it. Rust-only
    (D2); the same staged cache-less overlay as the C2 test, with
    `PORTAGE_DEPCACHEDIR` under `tmp_path` so the write-back is
    observable."""
    import hashlib
    import shutil

    repo_root = Path(__file__).resolve().parents[1]
    overlay = repo_root / "differential-test-bed" / "images" / "overlay" / "porttest"
    repo = tmp_path / "porttest-repo"
    shutil.copytree(overlay, repo)
    layout = repo / "metadata" / "layout.conf"
    if "masters" in layout.read_text():
        layout.write_text(
            "\n".join(
                ln
                for ln in layout.read_text().splitlines()
                if not ln.startswith("masters")
            )
            + "\n"
        )
    shutil.rmtree(repo / "metadata" / "md5-cache")

    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "repos.conf" / "repos.conf").open("a") as fh:
        fh.write(f"\n[porttest]\nlocation = {repo}\n")
    # Steady state for the copied configroot's repo paths (ROOT and the
    # running root are the fixtures): without the scratch-pathed keys
    # the run would apply the fixture updates to the shared tree, as
    # Portage does on a fresh root, and print the block.
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))

    depcache = tmp_path / "depcache"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = FIXTURES_ROOT
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["PORTAGE_DEPCACHEDIR"] = str(depcache)

    def resolve():
        return subprocess.run(
            [str(emerge_binary), "--pretend", "porttest/docs"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )

    ebuild = repo / "porttest" / "docs" / "docs-1.0.ebuild"
    entry = depcache / str(repo).lstrip("/") / "porttest" / "docs-1.0"
    builddir = tmp_path / "pt" / "portage" / "porttest" / "docs-1.0"

    # First run: no repo cache, no depcache -> the depend phase runs and
    # the result is written back. Real flat_hash `_setitem`: sorted keys,
    # empty values skipped, the synthetic `_md5_` last (0x5F sorts after
    # every uppercase letter).
    first = resolve()
    assert first.returncode == 0, (first.stdout, first.stderr)
    assert strip_pretend_preamble(first.stdout).splitlines() == [f'[ebuild  N     ] porttest/docs-1.0 to {FIXTURES_ROOT}']
    assert entry.is_file(), list(depcache.rglob("*"))
    body = entry.read_text()
    assert body.splitlines() == sorted(body.splitlines()), body
    assert f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}" in body
    assert "SLOT=0\n" in body
    assert "EAPI=8\n" in body

    # Second run: the depcache entry satisfies `_pull_valid_cache`, so the
    # depend phase must not run at all. The phase is the only thing that
    # creates the builddir (`run_depend_phase` -> `create_directories`);
    # deleting it after the first run and asserting it stays gone is the
    # process-free "no phase" signal.
    assert builddir.is_dir(), builddir
    shutil.rmtree(builddir)
    second = resolve()
    assert second.returncode == 0, (second.stdout, second.stderr)
    assert second.stdout == first.stdout
    assert not builddir.exists(), "second run re-ran the depend phase"
    assert entry.read_text() == body

    # Third: content change -> `_md5_` mismatch -> phase re-runs and the
    # entry is rewritten.
    ebuild.write_text(ebuild.read_text() + "\n# cache-less bump\n")
    third = resolve()
    assert third.returncode == 0, (third.stdout, third.stderr)
    assert third.stdout == first.stdout
    assert builddir.is_dir(), "changed ebuild must re-run the depend phase"
    rewritten = entry.read_text()
    assert f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}" in rewritten
    assert rewritten != body


# -- #46 S3: a present-but-stale metadata/md5-cache entry is validated
# in the read path (Portage `_pull_valid_cache`) -- C0's P6/P7/P8 and S0's
# cells (a)/(d)/(f). Rust-only (E7).


def _stage_md5_validation_repo(emerge_binary, tmp_path, ebuild_text, *,
                               cache_text=None, eclass=None, cache_formats=None):
    """A one-package `md5test` repo (optionally with an eclass, a
    committed `metadata/md5-cache` entry, and a `metadata/layout.conf`
    `cache-formats` value), the fixtures configroot plus a `[md5test]`
    section, and a tmp `PORTAGE_DEPCACHEDIR`. Returns
    `(repo, ebuild, entry, env, resolve)`."""
    import hashlib
    import shutil

    assert hashlib  # documented dependency of the callers

    repo = tmp_path / "md5test-repo"
    pkg = repo / "dev-libs" / "md5pkg"
    pkg.mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("md5test\n")
    if cache_formats is not None:
        (repo / "metadata").mkdir(parents=True)
        (repo / "metadata" / "layout.conf").write_text(
            f"cache-formats = {cache_formats}\n"
        )
    if eclass is not None:
        (repo / "eclass").mkdir(parents=True)
        (repo / "eclass" / "md5eclass.eclass").write_text(eclass)
    ebuild = pkg / "md5pkg-1.0.ebuild"
    ebuild.write_text(ebuild_text)
    if cache_text is not None:
        cache_dir = repo / "metadata" / "md5-cache" / "dev-libs"
        cache_dir.mkdir(parents=True)
        (cache_dir / "md5pkg-1.0").write_text(cache_text)
    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "repos.conf" / "repos.conf").open("a") as fh:
        fh.write(f"\n[md5test]\nlocation = {repo}\n")
    # Steady state for the copied configroot's repo paths (ROOT and the
    # running root are the fixtures): without the scratch-pathed keys
    # the run would apply the fixture updates to the shared tree, as
    # Portage does on a fresh root, and print the block.
    seed_updates_record(FIXTURES_ROOT, configroot_updates_dirs(cfg))
    depcache = tmp_path / "depcache"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = FIXTURES_ROOT
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["PORTAGE_DEPCACHEDIR"] = str(depcache)
    entry = depcache / str(repo).lstrip("/") / "dev-libs" / "md5pkg-1.0"

    def resolve():
        return subprocess.run(
            [str(emerge_binary), "--pretend", "dev-libs/md5pkg"],
            capture_output=True, text=True, check=False, env=env,
        )

    return repo, ebuild, entry, env, resolve


def test_stale_md5_cache_entry_is_regenerated_from_the_ebuild(emerge_binary, tmp_path):
    """#46 S3, cell (f) of the S0 oracle: the committed cache says
    `KEYWORDS=~amd64` with a placeholder `_md5_`, the ebuild says
    `amd64` -- Portage ignores the stale entry, runs the depend phase and
    resolves per the *ebuild* (C0's P8 shape with a visible
    consequence). Portuale must not resolve the `~amd64` mask."""
    import hashlib

    ebuild_text = 'EAPI=8\nDESCRIPTION="s3 stale"\nSLOT="0"\nKEYWORDS="amd64"\n'
    _, ebuild, entry, _, resolve = _stage_md5_validation_repo(
        emerge_binary, tmp_path, ebuild_text,
        cache_text="EAPI=8\nKEYWORDS=~amd64\nSLOT=0\n"
                   "_md5_=00000000000000000000000000000000\n",
    )

    result = resolve()
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert strip_pretend_preamble(result.stdout).splitlines() == [f'[ebuild  N     ] dev-libs/md5pkg-1.0 to {FIXTURES_ROOT}']
    body = entry.read_text()
    assert f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}" in body
    assert "KEYWORDS=amd64\n" in body
    assert "~amd64" not in body


def test_valid_md5_cache_entry_is_trusted_even_when_the_ebuild_differs(
    emerge_binary, tmp_path
):
    """#46 S3, C0's P6/P7: a *valid* entry (`_md5_` matches the ebuild) is
    trusted as-is -- content and `touch`ed mtime alike. Here the entry's
    `KEYWORDS=~amd64` differs from the ebuild's `amd64`, and the package
    is masked, proving the cache won and the depend phase never ran
    (nothing is written to the depcachedir)."""
    import hashlib

    ebuild_text = 'EAPI=8\nDESCRIPTION="s3 trusted"\nSLOT="0"\nKEYWORDS="amd64"\n'
    _, ebuild, entry, _, resolve = _stage_md5_validation_repo(
        emerge_binary, tmp_path, ebuild_text,
        cache_text=f"EAPI=8\nKEYWORDS=~amd64\nSLOT=0\n"
                   f"_md5_={hashlib.md5(ebuild_text.encode()).hexdigest()}\n",
    )
    # P7: mtime alone never invalidates.
    os.utime(ebuild, None)

    result = resolve()
    assert result.returncode == 1
    assert "masked by: ~amd64 keyword" in result.stderr, (result.stdout, result.stderr)
    assert "[ebuild" not in result.stdout
    assert not entry.exists(), "a valid entry must not trigger the depend phase"


def test_eclass_change_invalidates_the_md5_cache_entry(emerge_binary, tmp_path):
    """#46 S3, cell (a) of the S0 oracle: the entry validates against the
    old eclass, the eclass content changes, and Portage re-runs the depend
    phase. The depcachedir write-back carries the *depcache* format
    (`name\tdir\tmd5` triples, S0's `mtime_md5_database` shape)."""
    import hashlib

    eclass_text = "# probe eclass\n"
    ebuild_text = (
        'EAPI=8\ninherit md5eclass\nDESCRIPTION="s3 eclass"\n'
        'SLOT="0"\nKEYWORDS="amd64"\n'
    )
    repo, _, entry, _, resolve = _stage_md5_validation_repo(
        emerge_binary, tmp_path, ebuild_text, eclass=eclass_text,
        cache_text=f"EAPI=8\nINHERIT=md5eclass\nSLOT=0\nKEYWORDS=amd64\n"
                   f"_eclasses_=md5eclass\t{hashlib.md5(eclass_text.encode()).hexdigest()}\n"
                   f"_md5_={hashlib.md5(ebuild_text.encode()).hexdigest()}\n",
    )
    eclass = repo / "eclass" / "md5eclass.eclass"
    eclass.write_text("# changed\n")

    result = resolve()
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert strip_pretend_preamble(result.stdout).splitlines() == [f'[ebuild  N     ] dev-libs/md5pkg-1.0 to {FIXTURES_ROOT}']
    body = entry.read_text()
    new_md5 = hashlib.md5(b"# changed\n").hexdigest()
    assert f"_eclasses_=md5eclass\t{eclass.parent}\t{new_md5}\n" in body, body


def test_stale_entry_whose_depend_phase_fails_is_not_a_candidate(emerge_binary, tmp_path):
    """#46 S3, cell (d) of the S0 oracle: a stale entry whose ebuild
    fails the depend phase (a backquoted `DESCRIPTION` is command
    substitution) is treated as a miss that cannot be replaced -- never
    a fall-back to the stale data (E5). Portage prints the phase's ERROR
    block and reports `masked by: corruption`; portuale drops the
    candidate and reports Portage's no-ebuilds-to-satisfy shape, exit 1
    (documented narrowing), and writes nothing to the depcachedir."""
    ebuild_text = 'EAPI=8\nDESCRIPTION="clean at write time"\nSLOT="0"\nKEYWORDS="amd64"\n'
    _, ebuild, entry, _, resolve = _stage_md5_validation_repo(
        emerge_binary, tmp_path, ebuild_text,
        cache_text="EAPI=8\nSLOT=0\nKEYWORDS=amd64\n"
                   "_md5_=00000000000000000000000000000000\n",
    )
    ebuild.write_text('EAPI=8\nDESCRIPTION="`flag` boom"\nSLOT="0"\nKEYWORDS="amd64"\n')

    result = resolve()
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert 'emerge: there are no ebuilds to satisfy "dev-libs/md5pkg".' in result.stderr
    assert "[ebuild" not in result.stdout
    assert not entry.exists(), "a failed phase must not fall back to the stale entry"


def test_pms_first_cache_formats_ignores_a_valid_md5_cache_entry(
    emerge_binary, tmp_path
):
    """#55 S2, S0 cells c/e: `cache-formats = pms` makes the repo's first
    known pregen format `metadata/cache` (`iter_pregenerated_caches`;
    `get_pregenerated_cache` keeps only the first yield), so a *valid*
    md5-cache entry -- `_md5_` matches the ebuild -- must still be
    ignored: portuale has no `pms` reader (L1), so every read falls to
    the depcachedir/depend provider and the ebuild's own `KEYWORDS=amd64`
    wins. With `cache-formats = md5-dict pms` the same entry is the
    pregen rung again and its masking `~amd64` hides the package. The
    depend-phase fallback makes this Rust-only (same rule as C2/C3)."""
    import hashlib

    ebuild_text = 'EAPI=8\nDESCRIPTION="#55 cells c/e"\nSLOT="0"\nKEYWORDS="amd64"\n'
    cache_text = (
        "EAPI=8\nKEYWORDS=~amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(ebuild_text.encode()).hexdigest()}\n"
    )
    repo, _, entry, _, resolve = _stage_md5_validation_repo(
        emerge_binary, tmp_path, ebuild_text,
        cache_text=cache_text, cache_formats="pms",
    )

    # Cell c: the entry is not the pregen rung -> the depend phase runs
    # and its metadata is written back to the depcachedir.
    result = resolve()
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert strip_pretend_preamble(result.stdout).splitlines() == [f'[ebuild  N     ] dev-libs/md5pkg-1.0 to {FIXTURES_ROOT}'], result.stdout
    assert entry.is_file(), list(entry.parent.rglob("*"))
    assert "KEYWORDS=amd64\n" in entry.read_text()

    # Cell e: `md5-dict` first -> the same valid entry is trusted and its
    # `~amd64` masks the package, with no depcache rewrite.
    entry.unlink()
    (repo / "metadata" / "layout.conf").write_text("cache-formats = md5-dict pms\n")
    second = resolve()
    assert second.returncode == 1, (second.stdout, second.stderr)
    assert "masked by: ~amd64 keyword" in second.stderr, (second.stdout, second.stderr)
    assert "[ebuild" not in second.stdout
    assert not entry.exists(), "the pregen rung hit must not run the depend phase"


def test_metadata_transfer_features_ignores_a_valid_md5_cache_entry(
    emerge_binary, tmp_path
):
    """#55 S2, S0 cell g: Portage `porttree.py:322` skips
    `_create_pregen_cache` when `FEATURES` names `metadata-transfer`, so
    a valid md5-cache entry with masking `KEYWORDS` is ignored and the
    ebuild's metadata (depend phase, written back to the depcachedir)
    resolves the package. The token rides the calling env, Portage's
    highest-priority `env` layer. Rust-only (the fallback needs the
    phase)."""
    import hashlib

    ebuild_text = 'EAPI=8\nDESCRIPTION="#55 cell g"\nSLOT="0"\nKEYWORDS="amd64"\n'
    _, _, entry, env, resolve = _stage_md5_validation_repo(
        emerge_binary, tmp_path, ebuild_text,
        cache_text=(
            "EAPI=8\nKEYWORDS=~amd64\nSLOT=0\n"
            f"_md5_={hashlib.md5(ebuild_text.encode()).hexdigest()}\n"
        ),
        cache_formats="md5-dict",
    )
    env["FEATURES"] = "metadata-transfer"

    result = resolve()
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert strip_pretend_preamble(result.stdout).splitlines() == [f'[ebuild  N     ] dev-libs/md5pkg-1.0 to {FIXTURES_ROOT}'], result.stdout
    assert entry.is_file(), list(entry.parent.rglob("*"))
    assert "KEYWORDS=amd64\n" in entry.read_text()


def test_emerge_regen_skips_a_repo_whose_cache_formats_have_no_md5_dict(
    emerge_binary, tmp_path
):
    """#55 S2 (L3), S0 cell h1: Portage `egencache --update` writes
    `metadata/cache` for `cache-formats = pms` and never touches
    `metadata/md5-cache`; portuale has no pms writer, so `--regen` skips
    the repo with a message and exit 1 instead of writing the wrong
    directory."""
    repo = tmp_path / "repo"
    (repo / "dev-libs" / "pmsregenpkg").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("pmsregen\n")
    (repo / "profiles" / "categories").write_text("dev-libs\n")
    (repo / "metadata").mkdir(parents=True)
    (repo / "metadata" / "layout.conf").write_text("cache-formats = pms\n")
    (repo / "dev-libs" / "pmsregenpkg" / "pmsregenpkg-1.0.ebuild").write_text(
        'EAPI=8\nSLOT="0"\nKEYWORDS="amd64"\n'
    )

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = pmsregen\n\n[pmsregen]\nlocation = {repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    result = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "cache-formats = 'pms' has no md5-dict format" in result.stderr, result.stderr
    assert "Regenerating cache entries..." not in result.stdout
    assert not (repo / "metadata" / "md5-cache").exists()


def test_emerge_regen_prunes_a_stale_cache_entry(emerge_binary, tmp_path):
    """Portage `MetadataRegen._cleanup`'s "global cleanse"
    (`MetadataRegen.py:142-189`): a plain, unfiltered `--regen` diffs the
    on-disk `metadata/md5-cache` against every ebuild actually found this
    run and deletes any entry whose ebuild has since vanished. Build a
    cache entry, remove its ebuild, regen again -- the stale entry must
    be gone, and a still-live sibling package's own entry must survive."""
    repo = tmp_path / "repo"
    (repo / "dev-libs" / "keeperpkg").mkdir(parents=True)
    (repo / "dev-libs" / "goneppkg").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("regentest\n")
    (repo / "profiles" / "categories").write_text("dev-libs\n")
    keeper = repo / "dev-libs" / "keeperpkg" / "keeperpkg-1.0.ebuild"
    keeper.write_text('EAPI=8\nSLOT="0"\nKEYWORDS="amd64"\n')
    gone = repo / "dev-libs" / "goneppkg" / "goneppkg-1.0.ebuild"
    gone.write_text('EAPI=8\nSLOT="0"\nKEYWORDS="amd64"\n')

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = regentest\n\n[regentest]\nlocation = {repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    first = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert first.returncode == 0, first.stderr
    keeper_entry = repo / "metadata" / "md5-cache" / "dev-libs" / "keeperpkg-1.0"
    gone_entry = repo / "metadata" / "md5-cache" / "dev-libs" / "goneppkg-1.0"
    assert keeper_entry.exists()
    assert gone_entry.exists()

    gone.unlink()
    second = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert second.returncode == 0, second.stderr
    assert keeper_entry.exists()
    assert not gone_entry.exists()


def test_emerge_regen_finds_an_inherited_eclass_across_the_masters_chain(
    emerge_binary, tmp_path
):
    """Portage `eclass_cache.cache.update_eclasses` walks a repo's own
    masters chain (`repository/config.py:1267-1276`: masters first, in
    declared order, then the repo itself), not just the repo's own
    `eclass/` dir. An ebuild in an overlay that inherits an eclass which
    only exists in the overlay's master must still get a real `md5`
    for it in `_eclasses_`, instead of the field being silently dropped
    (Portage `_eclasses_` is only absent when nothing was inherited at
    all)."""
    import hashlib

    master_repo = tmp_path / "masterrepo"
    (master_repo / "eclass").mkdir(parents=True)
    (master_repo / "profiles").mkdir(parents=True)
    (master_repo / "profiles" / "repo_name").write_text("mastertest\n")
    (master_repo / "profiles" / "categories").write_text("dev-libs\n")
    eclass_text = "# fixture eclass, lives only in the master repo\n"
    (master_repo / "eclass" / "regenclass.eclass").write_text(eclass_text)

    overlay_repo = tmp_path / "repo"
    (overlay_repo / "dev-libs" / "inheritspkg").mkdir(parents=True)
    (overlay_repo / "profiles").mkdir(parents=True)
    (overlay_repo / "profiles" / "repo_name").write_text("regentest\n")
    (overlay_repo / "profiles" / "categories").write_text("dev-libs\n")
    ebuild = overlay_repo / "dev-libs" / "inheritspkg" / "inheritspkg-1.0.ebuild"
    ebuild_text = (
        'EAPI=8\n'
        'inherit regenclass\n'
        'DESCRIPTION="inherits an eclass only present in the master"\n'
        'SLOT="0"\n'
        'KEYWORDS="amd64"\n'
    )
    ebuild.write_text(ebuild_text)

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        "[DEFAULT]\nmain-repo = regentest\n\n"
        f"[regentest]\nlocation = {overlay_repo}\nmasters = mastertest\n\n"
        f"[mastertest]\nlocation = {master_repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    result = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr

    entry = overlay_repo / "metadata" / "md5-cache" / "dev-libs" / "inheritspkg-1.0"
    eclass_md5 = hashlib.md5(eclass_text.encode()).hexdigest()
    lines = entry.read_text().splitlines()
    assert f"_eclasses_=regenclass\t{eclass_md5}" in lines
    # Portage `EbuildMetadataPhase._async_start` pops the phase-env
    # `INHERITED` before the cache write and records `INHERIT` +
    # `_eclasses_` instead; the writer must not emit `INHERITED`.
    assert "INHERIT=regenclass" in lines
    assert "INHERITED=regenclass" not in lines


def test_emerge_regen_jobs_parallel_matches_serial_cache_bytes(emerge_binary, tmp_path):
    """`emerge --regen --jobs` (Portage `action_regen` -> `MetadataRegen`'s
    `AsyncScheduler`: up to `--jobs` `depend` phases concurrently, the
    `--load-average` gate holding off additional ones): only wall-clock
    time changes -- the cache *content* is byte-identical to a serial
    run, and so is stdout (deterministic `Processing` order + ordered
    failure report, no completion-order interleaving). Regen serially,
    snapshot every cache file's bytes, wipe the cache, regen with
    `--jobs=4` (plus a `--load-average` no real load can reach, which
    must never throttle), and diff both the bytes and stdout. A
    `--jobs=0` run (Portage `main.py`: CPU count) must also succeed with
    identical bytes."""
    repo = tmp_path / "repo"
    (repo / "dev-libs" / "regenpkg").mkdir(parents=True)
    (repo / "dev-libs" / "otherpkg").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("regentest\n")
    (repo / "profiles" / "categories").write_text("dev-libs\n")
    (repo / "dev-libs" / "regenpkg" / "regenpkg-1.0.ebuild").write_text(
        'EAPI=8\nDESCRIPTION="regen test"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    (repo / "dev-libs" / "regenpkg" / "regenpkg-2.0.ebuild").write_text(
        'EAPI=8\nDESCRIPTION="regen test two"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    (repo / "dev-libs" / "otherpkg" / "otherpkg-1.0.ebuild").write_text(
        'EAPI=8\nDESCRIPTION="other"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = regentest\n\n[regentest]\nlocation = {repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    def snapshot():
        out = {}
        cache = repo / "metadata" / "md5-cache"
        for path in sorted(cache.rglob("*")):
            if path.is_file():
                out[str(path.relative_to(cache))] = path.read_bytes()
        return out

    serial = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert serial.returncode == 0, serial.stderr
    assert "Regenerating cache entries..." in serial.stdout
    assert "Processing dev-libs/regenpkg" in serial.stdout
    assert "Processing dev-libs/otherpkg" in serial.stdout
    assert serial.stdout.rstrip().endswith("done!")
    serial_bytes = snapshot()
    assert len(serial_bytes) == 3

    shutil.rmtree(repo / "metadata" / "md5-cache")
    parallel = subprocess.run(
        [str(emerge_binary), "--regen", "--jobs=4", "--load-average=1000000"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert parallel.returncode == 0, parallel.stderr
    assert parallel.stdout == serial.stdout
    assert snapshot() == serial_bytes

    shutil.rmtree(repo / "metadata" / "md5-cache")
    zero = subprocess.run(
        [str(emerge_binary), "--regen", "--jobs=0"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert zero.returncode == 0, zero.stderr
    assert zero.stdout == serial.stdout
    assert snapshot() == serial_bytes


def test_emerge_regen_skips_the_depend_phase_when_the_cache_entry_is_valid(
    emerge_binary, tmp_path
):
    """Portage `MetadataRegen._iter_metadata_processes`'s
    `portdb._pull_valid_cache(cpv, ebuild_path, repo_path)` shortcut
    (`porttree.py:603-658` + `cache/template.py::validate_entry`):
    when the on-disk `metadata/md5-cache/<cat>/<pf>` entry is already
    valid -- `_md5_` matches the ebuild, `EAPI` supported, every
    `_eclasses_` md5 still matching -- the `depend` phase is skipped
    (perf only, content-identical). A stale `_md5_`, a changed ebuild,
    or a changed eclass must still rewrite."""
    import hashlib
    import time

    repo = tmp_path / "repo"
    (repo / "dev-libs" / "regenpkg").mkdir(parents=True)
    (repo / "dev-libs" / "inheritspkg").mkdir(parents=True)
    (repo / "eclass").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("regentest\n")
    (repo / "profiles" / "categories").write_text("dev-libs\n")
    eclass_text = "# fixture eclass\n"
    (repo / "eclass" / "regenclass.eclass").write_text(eclass_text)
    ebuild = repo / "dev-libs" / "regenpkg" / "regenpkg-1.0.ebuild"
    ebuild_text = 'EAPI=8\nDESCRIPTION="regen test"\nSLOT="0"\nKEYWORDS="amd64"\n'
    ebuild.write_text(ebuild_text)
    iebuild = repo / "dev-libs" / "inheritspkg" / "inheritspkg-1.0.ebuild"
    iebuild_text = (
        'EAPI=8\ninherit regenclass\nDESCRIPTION="inherits"\n'
        'SLOT="0"\nKEYWORDS="amd64"\n'
    )
    iebuild.write_text(iebuild_text)

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = regentest\n\n[regentest]\nlocation = {repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    def run_regen():
        return subprocess.run(
            [str(emerge_binary), "--regen"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )

    first = run_regen()
    assert first.returncode == 0, first.stderr
    entry = repo / "metadata" / "md5-cache" / "dev-libs" / "regenpkg-1.0"
    ientry = repo / "metadata" / "md5-cache" / "dev-libs" / "inheritspkg-1.0"
    assert entry.exists() and ientry.exists()
    first_bytes = entry.read_bytes()
    first_ibytes = ientry.read_bytes()

    # Backdate both entries: a skip leaves the file untouched (same
    # bytes *and* same mtime), a rewrite would stamp "now".
    old = time.time() - 100
    os.utime(entry, (old, old))
    os.utime(ientry, (old, old))

    second = run_regen()
    assert second.returncode == 0, second.stderr
    assert second.stdout == first.stdout
    assert entry.read_bytes() == first_bytes
    assert ientry.read_bytes() == first_ibytes
    assert abs(entry.stat().st_mtime - old) < 2
    assert abs(ientry.stat().st_mtime - old) < 2

    # A changed ebuild invalidates (stale `_md5_`): the entry is
    # rewritten with the new content.
    ebuild.write_text(ebuild_text.replace("regen test", "regen test two"))
    third = run_regen()
    assert third.returncode == 0, third.stderr
    assert entry.read_bytes() != first_bytes
    assert b"regen test two" in entry.read_bytes()
    assert (
        hashlib.md5(ebuild.read_bytes()).hexdigest()
        in entry.read_text().split("_md5_=")[1]
    )

    # A changed eclass invalidates via `_eclasses_` (Portage
    # `eclass_cache.validate_and_rewrite_cache`): the inherited
    # entry's `_eclasses_` md5 follows the eclass file.
    (repo / "eclass" / "regenclass.eclass").write_text("# fixture eclass v2\n")
    fourth = run_regen()
    assert fourth.returncode == 0, fourth.stderr
    new_eclass_md5 = hashlib.md5(b"# fixture eclass v2\n").hexdigest()
    assert f"regenclass\t{new_eclass_md5}" in ientry.read_text()


def test_emerge_regen_retries_a_cp_on_an_unexpected_returncode(
    emerge_binary, tmp_path
):
    """Portage `metadata_regen_retry` (`MetadataRegen.py:15-52`) + `_task_exit`
    (`MetadataRegen.py:199-212`): a `depend` phase that dies with an
    *unexpected* returncode (anything but 1) re-runs its whole cp, up to
    3 passes total (Portage `max_tries=3`); a returncode-1 ("expected")
    failure never retries. A finally-failed cpv is dropped from the
    valid set before pruning (Portage `_task_exit`'s `_valid_pkgs.discard`),
    so a failed ebuild never leaves a (stale) cache entry behind."""
    repo = tmp_path / "repo"
    (repo / "dev-libs" / "goodpkg").mkdir(parents=True)
    (repo / "dev-libs" / "expfailpkg").mkdir(parents=True)
    (repo / "dev-libs" / "retryfailpkg").mkdir(parents=True)
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("regentest\n")
    (repo / "profiles" / "categories").write_text("dev-libs\n")
    (repo / "dev-libs" / "goodpkg" / "goodpkg-1.0.ebuild").write_text(
        'EAPI=8\nDESCRIPTION="good"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    # Missing eclass: the phase `die`s with exit 1 (expected failure).
    (repo / "dev-libs" / "expfailpkg" / "expfailpkg-1.0.ebuild").write_text(
        'EAPI=8\ninherit nosucheclass\nSLOT="0"\n'
    )
    # Top-level `exit 2`: an unexpected returncode (like Portage's sandbox
    # hit, which reports 2), so this whole cp is re-run.
    (repo / "dev-libs" / "retryfailpkg" / "retryfailpkg-1.0.ebuild").write_text(
        'EAPI=8\nexit 2\nSLOT="0"\n'
    )
    # A stale on-disk entry for the expected-failure ebuild: the failure
    # drops it from the valid set, so the global cleanse deletes it.
    stale_dir = repo / "metadata" / "md5-cache" / "dev-libs"
    stale_dir.mkdir(parents=True)
    stale = stale_dir / "expfailpkg-1.0"
    stale.write_text("EAPI=8\nSLOT=0\n_md5_=00000000000000000000000000000000\n")

    cfg = tmp_path / "cfg"
    (cfg / "etc" / "portage").mkdir(parents=True)
    (cfg / "etc" / "portage" / "repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = regentest\n\n[regentest]\nlocation = {repo}\n"
    )

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_RUNNING_ROOT"] = "/"
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    result = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 1
    # Three passes total: the initial full run plus two retries of the
    # unexpectedly-failed cp, each reprinting the header and its
    # `Processing` line (one `MetadataRegen` instance per pass in Portage).
    assert result.stdout.count("Regenerating cache entries...") == 3
    assert result.stdout.count("Processing dev-libs/retryfailpkg") == 3
    # The expected-failure cp and the good cp run exactly once.
    assert result.stdout.count("Processing dev-libs/expfailpkg") == 1
    assert result.stdout.count("Processing dev-libs/goodpkg") == 1
    assert result.stdout.rstrip().endswith("done!")
    # Both failures are reported with their real returncodes.
    assert "depend phase failed for dev-libs/expfailpkg-1.0 (exit 1)" in result.stderr
    assert "depend phase failed for dev-libs/retryfailpkg-1.0 (exit 2)" in result.stderr
    # The good entry is written; the failed ebuilds leave nothing
    # behind (the stale expected-failure entry is pruned).
    assert (stale_dir / "goodpkg-1.0").is_file()
    assert not stale.exists()
    assert not (stale_dir / "retryfailpkg-1.0").exists()


def test_emerge_buildpkgonly_refuses_a_real_src_uri_with_no_manifest_entry(
    emerge_binary, tmp_path
):
    """`fetchpkg` has a real, nonempty `SRC_URI` but no `Manifest` entry
    at all -- refused before any network access is even attempted (see
    `crate::fetch::fetch_src_uri`'s own doc comment: unverifiable
    content is worse than a loud failure)."""
    env = _real_build_env(tmp_path)
    result = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/fetchpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 1
    assert "dev-libs/fetchpkg-1.0" in result.stderr
    assert "no Manifest entry" in result.stderr
    assert not (Path(env["PKGDIR"]) / "dev-libs").exists()


def test_emerge_atom_without_pretend_really_builds_and_merges_from_source(
    emerge_binary, tmp_path
):
    """A plain `emerge <atom>` (no --pretend, no --buildpkgonly/-G) is the
    portuale's first real source build-and-merge for `emerge` itself
    (emerge_build::run_source_merge): resolve the graph, then for each New
    source entry run the full `install` phase chain + the vdb merge
    (ebuild_merge::run_merge). `dev-libs/packagepkg` RDEPENDs on
    `samepkg`, already in the fixture vdb, so the graph resolves cleanly;
    its `src_install` writes `/usr/share/packagepkg/hello.txt`."""
    root = tmp_path / "root"
    # A writable ROOT that still has the fixture vdb (so `samepkg` reads
    # as installed and the resolve doesn't try to pull it in).
    import shutil

    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    emerging = f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {root}"
    installing = f">>> Installing (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}"
    completed = f">>> Completed (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}"
    assert emerging in result.stdout
    assert installing in result.stdout
    assert completed in result.stdout
    # Backlog #177 review: Portage's `Installing` fires between the build
    # and the merge (successful `EbuildBuild` → `Scheduler._build_exit`
    # → `PackageMerge._start`, `Scheduler.py:1615-1621`), never before
    # the build phases run.
    assert result.stdout.index(emerging) < result.stdout.index(installing)
    assert result.stdout.index(installing) < result.stdout.index(completed)

    assert (root / "usr/share/packagepkg/hello.txt").read_text().strip() == (
        "hello from packagepkg"
    )
    vdb = root / "var/db/pkg/dev-libs/packagepkg-1.0"
    assert (vdb / "CONTENTS").is_file()
    assert "/usr/share/packagepkg/hello.txt" in (vdb / "CONTENTS").read_text()
    assert (vdb / "RDEPEND").read_text().strip() == "dev-libs/samepkg"

    # Portage Scheduler._world_atom: the target was recorded in the world
    # file (sorted, existing entries preserved; the RDEPEND `samepkg`,
    # only a dependency, is NOT added).
    assert ">>> Recording dev-libs/packagepkg in \"world\" favorites file..." in result.stdout
    world_lines = (root / "var/lib/portage/world").read_text().split()
    assert "dev-libs/packagepkg" in world_lines
    assert "dev-libs/samepkg" not in world_lines
    assert world_lines == sorted(world_lines)


def test_emerge_bare_name_target_is_recorded_in_world_with_its_category(
    emerge_binary, tmp_path
):
    """`emerge packagepkg` (no category) merges `dev-libs/packagepkg` and
    records `dev-libs/packagepkg` in `world`: the favorites record must see
    the package the resolver expanded the bare name to, not the raw word
    (PR #1). Source: Portage `depgraph.saveNomergeFavorites` records the
    expanded atom; the health property is that the user's request is not
    silently dropped from `world`, which `emerge --depclean` relies on."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    result = subprocess.run(
        [str(emerge_binary), "packagepkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0").is_dir()
    assert '>>> Recording dev-libs/packagepkg in "world" favorites file...' in result.stdout
    world_lines = (root / "var/lib/portage/world").read_text().split()
    assert "dev-libs/packagepkg" in world_lines
    assert "dev-libs/samepkg" not in world_lines


def test_emerge_failed_build_prints_emerging_but_no_installing_line(
    emerge_binary, tmp_path
):
    """Portage `Scheduler._build_exit` queues a `PackageMerge` (the task
    whose `_start` prints `>>> Installing (N of M)`, and whose
    `_install_exit` prints `>>> Completed`) only for a *successful*
    build (`Scheduler.py:1615-1621`); a failed build prints `Emerging`
    and nothing after it. Backlog #177 review: portuale's serial source
    merge used to print `Installing` before the build phases ran, so a
    failed build still showed it; the line now fires from the pre-merge
    hook inside `run_merge`, after the build (and `--buildpkg`
    packaging) succeed. The repo is built inline (no fixture touched):
    one ebuild whose `src_install` dies."""
    import hashlib

    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata/md5-cache/dev-libs").mkdir(parents=True)
    (repo / "dev-libs/failpkg").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("main\n")
    (repo / "metadata/layout.conf").write_text("thin-manifests = true\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (cfg / "etc/portage/repos.conf").write_text(
        "[DEFAULT]\nmain-repo = main\n\n[main]\nlocation = " + str(repo) + "\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    failpkg_ebuild = (
        'EAPI=8\nDESCRIPTION="x"\nSLOT="0"\nKEYWORDS="amd64"\n'
        '\nsrc_install() {\n\tdie "boom"\n}\n'
    )
    (repo / "dev-libs/failpkg/failpkg-1.0.ebuild").write_text(failpkg_ebuild)
    (repo / "metadata/md5-cache/dev-libs/failpkg-1.0").write_text(
        "DEFINED_PHASES=install\nDESCRIPTION=x\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(failpkg_ebuild.encode()).hexdigest()}\n"
    )

    root = tmp_path / "root"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    write_repo_categories(repo)
    result = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/failpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode != 0
    assert (
        f">>> Emerging (1 of 1) dev-libs/failpkg-1.0::main for {root}"
        in result.stdout
    )
    # The build died, so Portage queues no merge: neither follow-up line.
    assert ">>> Installing" not in result.stdout
    assert ">>> Completed" not in result.stdout
    # Portage's failure block on stdout (backlog #426); no portuale-only stderr line.
    assert (
        f"\n>>> Failed to emerge dev-libs/failpkg-1.0 for {root}/, Log file:\n\n>>>  '"
        in result.stdout
    )
    assert "temp/build.log'" in result.stdout
    assert result.stderr == (
        f"!!! No profile is selected: {cfg / 'etc/portage/make.profile'} does not lead to a profile.\n"
        "!!! Most merges will fail. Make it a symlink to a profile in\n"
        f"!!! {repo / 'profiles'}/ (\"eselect profile list\" shows them).\n"
    )


def test_emerge_thick_manifest_unlisted_file_aborts_before_setup(emerge_binary, tmp_path):
    """GLEP 74 rule 3 on the merge path (#947 S2): a source merge from a
    thick repository whose package directory holds a file the Manifest
    does not list fails with rc 1 before any build phase runs. The
    fixture is the dedicated thick repo (`fixtures/thickmanifest`,
    deliberately not thinned like every other fixture repo -- owner
    decision 2026-12-02): `dev-libs/treecheckabort` carries a
    post-digest `metadata.xml`, so the check fires on it. The resolver
    itself is unaffected (the shared CASES row pins the rc-0 pretend);
    only the merge aborts: `>>> Emerging` prints, `>>> Installing`
    never does, and no vdb entry lands."""
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    result = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/treecheckabort"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        f">>> Emerging (1 of 1) dev-libs/treecheckabort-1.0::thickmanifest for {root}"
        in result.stdout
    )
    # The build died in the tree check, so Portage queues no merge.
    assert ">>> Installing" not in result.stdout
    assert "not listed in the Manifest" in (result.stdout + result.stderr)
    assert "metadata.xml" in (result.stdout + result.stderr)
    assert not (root / "var/db/pkg/dev-libs/treecheckabort-1.0").exists()


def test_ebuild_features_digest_refreshes_a_stale_ebuild_before_setup(ebuild_binary, tmp_path):
    """#948: with FEATURES=digest a stale ebuild entry is rewritten from
    disk before the phase, so setup runs where it aborted without the
    feature. Host Portage 3.0.83 rewrites EBUILD/AUX/MISC entries from
    disk on the same hook, keeps a same-size stale DIST under
    assume-digests, and prints `>>> Creating Manifest` even when the
    rewrite is a no-op (LLM/evidence/02.948/README.md). The
    rewrite-then-verify order means the phase never uses an unverified
    file, which is what keeps the merged package the resolved one
    (charter property 1)."""
    repo, fixtures = _digest_scratch_repo(tmp_path, "profile-formats = portage-2\n")
    ebuild = repo / "dev-libs/p863digest/p863digest-1.0.ebuild"
    (tmp_path / "tmp").mkdir()
    env = {
        **os.environ,
        "PORTAGE_TMPDIR": str(tmp_path / "tmp"),
        "DISTDIR": str(tmp_path / "distdir"),
        "GENTOO_MIRRORS": str(fixtures / "distfiles"),
    }
    baseline = subprocess.run(
        [str(ebuild_binary), str(ebuild), "digest"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert baseline.returncode == 0, baseline.stderr
    manifest = ebuild.parent / "Manifest"
    before = manifest.read_bytes()
    ebuild.write_text(ebuild.read_text() + "# stale\n")
    off = subprocess.run(
        [str(ebuild_binary), str(ebuild), "setup"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert off.returncode == 1, off.stderr
    assert manifest.read_bytes() == before
    on = subprocess.run(
        [str(ebuild_binary), str(ebuild), "setup"],
        capture_output=True,
        text=True,
        check=False,
        env={**env, "FEATURES": "digest"},
    )
    assert on.returncode == 0, on.stderr
    assert ">>> Creating Manifest" in on.stdout
    assert manifest.read_bytes() != before
    assert "EBUILD p863digest-1.0.ebuild" in manifest.read_text()


def test_emerge_source_merge_writes_only_the_vdb_aux_files_with_values(
    emerge_binary, tmp_path
):
    """#160 real-execution pin: a vdb aux file the package itself `unset`
    in an earlier phase must not be written, while one it still has a
    value for must be.

    Portage `bin/phase-functions.sh`'s `__dyn_install` loop writes an aux
    file only when its value is non-empty, and Portage
    `config.environ()`'s `filter_calling_env`
    (`lib/portage/package/ebuild/config.py:3275-3305`, bug #189417) is
    what keeps `unset CFLAGS` -- `dev-build/ninja-1.13.2-r1`'s own
    `src_compile` shape, mirrored by the `unsetcflagspkg` fixture -- from
    leaking back into `src_install`. Before the fix portuale re-injected
    the config `CFLAGS` into every later phase, so `src_install` still saw
    it, `build-info/CFLAGS` existed, and the vdb carried a `CFLAGS` row
    Portage omits (l3-20260925T074707Z Class 4). `CXXFLAGS`, never unset in
    the ebuild, is the control: its row must stay. The whole shape is a
    merged-vdb set difference, so it only shows on a real merge -- a
    `--pretend` run never writes a vdb (this pin is therefore real
    execution, not a CASES/contract entry)."""
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    # The calling env's own values: both flags are resolved into the
    # config, so both reach the first phase. Only `src_compile`'s
    # `unset CFLAGS` distinguishes them from then on.
    env["CFLAGS"] = "-O2 -pipe"
    env["CXXFLAGS"] = "-O2 -pipe"

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/unsetcflagspkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 1) dev-libs/unsetcflagspkg-1.0::testrepo to {root}" in result.stdout

    # src_install's own view: the earlier `unset` stuck, the control flag
    # survived (the record is merged, not just written to ${T}).
    observed = root / "usr/share/unsetcflagspkg/unset-observed.txt"
    assert observed.read_text() == "CFLAGS=<unset>\nCXXFLAGS=-O2 -pipe\n"

    vdb = root / "var/db/pkg/dev-libs/unsetcflagspkg-1.0"
    assert not (vdb / "CFLAGS").exists(), (
        "#160: a value the ebuild unset in an earlier phase must not reach"
        " the vdb"
    )
    assert (vdb / "CXXFLAGS").read_text().strip() == "-O2 -pipe", (
        "a value the package still carries must stay in the vdb"
    )


def test_emerge_source_merge_of_a_sub_slot_equal_to_the_slot_has_no_slot_notice(
    emerge_binary, tmp_path
):
    """`SLOT="0/0"` (`net-libs/nghttp3`): no `Expected SLOT` notice.

    Portage `vartree.py` `treewalk` compares `build-info/SLOT` with
    `settings["SLOT"]`, and both are the ebuild's own string, `0/0`.
    """
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    result = subprocess.run(
        [str(emerge_binary), "=dev-libs/oldslotprov-1.0"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "Expected SLOT" not in result.stdout + result.stderr
    vdb = root / "var/db/pkg/dev-libs/oldslotprov-1.0"
    assert (vdb / "SLOT").read_text() == "0/0\n"


def test_emerge_atom_docompress_compresses_docs_and_repairs_symlinks(
    emerge_binary, tmp_path
):
    """#38 S1: the Portage `install_qa_check` `binpkg-docompress` gate
    (`misc-functions.sh:147-152`) runs Portage `bin/ecompress` over `${D}`
    when the phase env carries `PORTAGE_COMPRESS` plus the resolved
    `FEATURES` token. `dev-libs/doccompresspkg` installs a >128 B doc
    (`PORTAGE_DOCOMPRESS_SIZE_LIMIT`), a smaller one, and a symlink into
    the compressed doc: after the merge the big doc must be `BIG.txt.bz2`
    in both the merged tree and `CONTENTS`, the small one must stay
    plain, and the link must be repaired to `link-to-big.txt.bz2 ->
    BIG.txt.bz2`. `FEATURES`/`PORTAGE_COMPRESS` are set on the calling
    env, Portage's highest config layer (the fixture root ships no
    `make.globals`)."""
    if shutil.which("bzip2") is None:
        pytest.skip("bzip2 not available on the host")
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["PORTAGE_COMPRESS"] = "bzip2"
    env["FEATURES"] = "binpkg-docompress"

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/doccompresspkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 1) dev-libs/doccompresspkg-1.0::testrepo to {root}" in result.stdout

    docdir = root / "usr/share/doc/doccompresspkg-1.0"
    assert (docdir / "BIG.txt.bz2").is_file()
    assert not (docdir / "BIG.txt").exists()
    assert (docdir / "small.txt").is_file()
    assert (docdir / "link-to-big.txt.bz2").is_symlink()
    assert os.readlink(docdir / "link-to-big.txt.bz2") == "BIG.txt.bz2"

    vdb = root / "var/db/pkg/dev-libs/doccompresspkg-1.0"
    contents = (vdb / "CONTENTS").read_text()
    assert "/usr/share/doc/doccompresspkg-1.0/BIG.txt.bz2" in contents
    assert "/usr/share/doc/doccompresspkg-1.0/BIG.txt\n" not in contents


def test_emerge_instprep_compresses_at_merge_for_source_and_binary(
    emerge_binary, tmp_path
):
    """#38 S4: Portage `dblink.treewalk()` runs the `instprep` phase
    (`misc-functions.sh __dyn_instprep`) on every merge. Under
    `FEATURES=-binpkg-docompress` the `install_qa_check` gate is off, so
    the `--buildpkgonly` archive keeps a plain `BIG.txt` and the
    compression happens at merge time instead -- for a source merge and
    for a `-K` merge of that archive alike."""
    import tarfile

    if shutil.which("bzip2") is None:
        pytest.skip("bzip2 not available on the host")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["BINPKG_FORMAT"] = "gpkg"
    env["PORTAGE_COMPRESS"] = "bzip2"
    env["FEATURES"] = "-binpkg-docompress binpkg-dostrip"
    atom = "dev-libs/doccompresspkg"

    def merge(root, *args):
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        result = subprocess.run(
            [str(emerge_binary), *args, atom],
            capture_output=True,
            text=True,
            check=False,
            env={**env, "ROOT": str(root), "PORTAGE_TMPDIR": str(root) + "-tmpdir"},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result

    def assert_compressed_merge(root):
        docdir = root / "usr/share/doc/doccompresspkg-1.0"
        assert (docdir / "BIG.txt.bz2").is_file()
        assert not (docdir / "BIG.txt").exists()
        assert os.readlink(docdir / "link-to-big.txt.bz2") == "BIG.txt.bz2"
        contents = (root / "var/db/pkg/dev-libs/doccompresspkg-1.0/CONTENTS").read_text()
        assert "/usr/share/doc/doccompresspkg-1.0/BIG.txt.bz2 " in contents

    merge(tmp_path / "src-root")
    assert_compressed_merge(tmp_path / "src-root")

    merge(tmp_path / "build-root", "--buildpkgonly")
    (archive,) = (tmp_path / "pkgdir").rglob("*.gpkg.tar")
    with tarfile.open(archive) as outer:
        image = next(m for m in outer.getnames() if "/image.tar" in m)
        names = subprocess.run(
            ["tar", "-tf", "-"],
            input=_decompressed_member(outer, image),
            capture_output=True,
            check=True,
        ).stdout.decode()
    assert "image/usr/share/doc/doccompresspkg-1.0/BIG.txt\n" in names

    merge(tmp_path / "bin-root", "--usepkgonly")
    assert_compressed_merge(tmp_path / "bin-root")


def _decompressed_member(outer, name):
    raw = outer.extractfile(name).read()
    for tool, suffix in (("zstd", ".zst"), ("xz", ".xz"), ("bzip2", ".bz2"), ("gzip", ".gz")):
        if name.endswith(suffix):
            return subprocess.run(
                [tool, "-dc"], input=raw, capture_output=True, check=True
            ).stdout
    return raw


def test_emerge_emptytree_without_pretend_really_merges(emerge_binary, tmp_path):
    """`emerge -e/--emptytree` WITHOUT `--pretend` really merges now --
    the contract suite's old `-e without -p is still refused` probe dated
    from the dry-run pilot ("(this pilot never really merges)") and died
    with the other `requires --pretend` gates: `-e` behaves like a plain
    `emerge <atom>`. Hermetic like its sibling above: fixture `var`
    copied to a tmp ROOT, so the merges (newpkg New, deeppkg2/deeppkg
    Reinstall), the vdb entries and the world recording all land outside
    the read-only fixtures (that probe used fixture ROOT and really
    merged there, polluting every later test's resolve)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    result = subprocess.run(
        [str(emerge_binary), "-e", "dev-libs/deeppkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    for i, cpv in enumerate(("newpkg-1.0", "deeppkg2-1.0", "deeppkg-1.0")):
        assert f">>> Completed ({i + 1} of 3) dev-libs/{cpv}::testrepo to {root}" in result.stdout
        assert (root / "var/db/pkg/dev-libs" / cpv / "CONTENTS").is_file()
    assert '>>> Recording dev-libs/deeppkg in "world" favorites file...' in result.stdout
    assert "dev-libs/deeppkg" in (root / "var/lib/portage/world").read_text().split()


def test_emerge_debug_flag_enables_set_x_in_the_build_phases(emerge_binary, tmp_path):
    """`emerge --debug`/`-d` (Portage main.py:1235) sets PORTAGE_DEBUG=1 in
    every phase environment, so Portage bin/ebuild.sh's `set -x` guard fires
    during the source build -- the same real effect as `ebuild --debug`,
    now threaded through emerge's own MergeOptions. A plain `emerge
    <atom>` build emits no `+ ` trace lines; `emerge --debug <atom>`
    does. (`--pretend --debug` is separately verified to be a byte-for-
    byte no-op by the contract suite.)"""
    import shutil

    def _run(extra_args):
        root = tmp_path / ("root" + "".join(extra_args))
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / ("tmp" + "".join(extra_args)))
        return subprocess.run(
            [str(emerge_binary), *extra_args, "dev-libs/packagepkg"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )

    plain = _run([])
    assert plain.returncode == 0, plain.stderr
    assert not any(
        ln.startswith("+") and ".sh:" in ln.split(" ", 1)[0]
        for ln in plain.stderr.splitlines()
    )

    debug = _run(["--debug"])
    assert debug.returncode == 0, debug.stderr
    assert any(
        ln.startswith("+") and ".sh:" in ln.split(" ", 1)[0]
        for ln in debug.stderr.splitlines()
    )


def test_emerge_atom_source_build_sees_the_resolved_use_and_build_flags(
    emerge_binary, tmp_path
):
    """`emerge <atom>` (source) now passes the resolved `USE` and the
    resolved compiler/make flags into every ebuild phase
    (`MergeOptions::build_env` ← `build_config_env` + per-entry USE), so
    `bin/ebuild.sh`'s `use()` works and `${CFLAGS}`/`${MAKEOPTS}` are
    real. `dev-libs/usebuildpkg` has `IUSE="buildflag"` (enabled for it
    in `fixtures/etc/portage/package.use`); its `src_install` records
    `use buildflag` and the two flag vars into merged files. Before this
    the phase env left `USE=""`/`CFLAGS=""`."""
    root = tmp_path / "root"
    import shutil

    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    # The `env` USE_ORDER layer folds these into Config::other_vars,
    # which build_config_env reads.
    env["CFLAGS"] = "-O2 -pipe"
    env["MAKEOPTS"] = "-j3"

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/usebuildpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 1) dev-libs/usebuildpkg-1.0::testrepo to {root}" in result.stdout
    assert (root / "usr/share/usebuildpkg/state").read_text().strip() == "on"
    assert (root / "usr/share/usebuildpkg/flags").read_text() == (
        "CFLAGS=-O2 -pipe\nMAKEOPTS=-j3\n"
    )


def test_emerge_atom_source_build_package_env_overrides_the_build_flags(
    emerge_binary, tmp_path
):
    """The non-`USE` half of `package.env` (Portage `_grab_pkg_env` into
    `configdict["pkg"]`): `fixtures/etc/portage/package.env` maps
    `dev-libs/penvbuildpkg` to the env file `penv-buildflags`, which sets
    `CFLAGS`/`MAKEOPTS` plus Portage's toolchain selectors
    (`CC`/`CXX`/`AR`/`RUSTFLAGS`) and the `ENV_UNSET` incremental
    (backlog #95). Portage's `USE_ORDER` (`config.py:1031-1035`) puts the
    calling-environment `env` layer above the `pkg` layer, so a scalar
    the process carries wins over the env file (backlog #101, S0 cell
    A): with `CFLAGS`/`MAKEOPTS` in the process env the phase sees the
    process values, while the keys only the env file sets (`CC`/`CXX`/
    `AR`/`RUSTFLAGS`/`ENV_UNSET`) still arrive from it --
    `MergeOptions::package_env_vars` ← `Config::package_env_vars`, layered
    by `emerge_build::entry_package_env_vars` with the calling-env
    scalar drop. (The name keeps the pre-#101 wording; the corpus entry
    is nodeid-keyed.)"""
    root = tmp_path / "root"
    import shutil

    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    # The run-wide values -- the calling env wins over package.env for
    # these two keys (Portage's `env`-over-`pkg` layer order, #101 S0 A).
    env["CFLAGS"] = "-O2 -pipe"
    env["MAKEOPTS"] = "-j3"
    # Isolation: no other env-file key may leak in from the ambient
    # environment (this host itself carries a toolchain-env for #95's
    # live failure), or the per-key winner is not what the pin asserts.
    for key in ("CC", "CXX", "AR", "RUSTFLAGS", "ENV_UNSET"):
        env.pop(key, None)

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/penvbuildpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 1) dev-libs/penvbuildpkg-1.0::testrepo to {root}" in result.stdout
    assert (root / "usr/share/penvbuildpkg/flags").read_text() == (
        "CFLAGS=-O2 -pipe\n"
        "MAKEOPTS=-j3\n"
        "CC=fixture-cc\n"
        "CXX=fixture-cxx\n"
        "AR=fixture-ar\n"
        "RUSTFLAGS=-C target-cpu=fixturepkg\n"
        "ENV_UNSET=PENV_UNSET\n"
    )


def test_emerge_atom_source_build_package_env_applies_when_the_process_is_silent(
    emerge_binary, tmp_path
):
    """The negative twin of the #101 pin above: with the process carrying
    none of the env file's keys, the whole `penv-buildflags` set reaches
    the phase (`PENVBUILDPKG_FLAGS` verbatim). Together the two pins show
    the winner is per-key -- the calling env where set, the env file
    where it is not -- which is Portage's `env`-over-`pkg` layer order, not
    a run-wide clobber in either direction."""
    root = tmp_path / "root"
    import shutil

    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    for key in ("CFLAGS", "MAKEOPTS", "CC", "CXX", "AR", "RUSTFLAGS", "ENV_UNSET"):
        env.pop(key, None)

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/penvbuildpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 1) dev-libs/penvbuildpkg-1.0::testrepo to {root}" in result.stdout
    assert (root / "usr/share/penvbuildpkg/flags").read_text() == PENVBUILDPKG_FLAGS


def test_standalone_ebuild_setup_sees_the_full_resolved_config_env(
    ebuild_binary, tmp_path
):
    """Backlog #100 (S0 cell F): a standalone `ebuild <file> setup`
    exports Portage's full resolved config env (`config.environ()`), not
    the old narrow `BUILD_VARS` base. Hermetically: copy the configroot,
    put `CC="makeconf-cc"` in the copy's `make.conf` (no package.env
    entry), and the `dev-libs/envdumppkg` `pkg_setup` dump shows
    `CC=makeconf-cc`. Pre-#100 the phase saw `CC=`."""
    import shutil

    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write('\nCC="makeconf-cc"\n')

    portage_tmpdir = tmp_path / "portage-tmpdir"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(tmp_path / "root")
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)
    env.pop("CC", None)
    result = subprocess.run(
        [
            str(ebuild_binary),
            str(cfg / "repo/dev-libs/envdumppkg/envdumppkg-1.0.ebuild"),
            "setup",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    # Phase output lands on stdout (#351 S6: foreground tee, S0 cells m01/m02).
    assert "CC=makeconf-cc" in result.stdout


def _cfg_with_envdump_tmpdir(tmp_path, probe):
    """Hermetic configroot copy mapping `dev-libs/envdumppkg` to an env
    file setting `PORTAGE_TMPDIR` to `probe` (backlog #99 S0 cell D/E
    vehicle). The caller creates `probe` (cell D) or not (cell E)."""
    import shutil

    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    (cfg / "etc" / "portage" / "env" / "penv-tmpdir").write_text(
        f'PORTAGE_TMPDIR="{probe}"\n'
    )
    with (cfg / "etc" / "portage" / "package.env").open("a") as fh:
        fh.write("dev-libs/envdumppkg penv-tmpdir\n")
    return cfg


def test_standalone_ebuild_setup_sees_the_per_package_tmpdir(
    ebuild_binary, tmp_path
):
    """Backlog #99 (S0 cell D, standalone): an env file
    `PORTAGE_TMPDIR="<tmp>/probe-tmp"` (directory created) makes the
    phase report that `PORTAGE_TMPDIR` and a `PORTAGE_BUILDDIR` under
    it. The calling env carries no `PORTAGE_TMPDIR` here, so the `pkg`
    layer decides; with one set, the process value wins (#101
    precedence, asserted by the second leg)."""
    probe = tmp_path / "probe-tmp"
    probe.mkdir()
    cfg = _cfg_with_envdump_tmpdir(tmp_path, probe)

    def run(extra_env):
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = str(cfg)
        env["ROOT"] = str(tmp_path / "root")
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env.pop("PORTAGE_TMPDIR", None)
        env.update(extra_env)
        return subprocess.run(
            [
                str(ebuild_binary),
                str(cfg / "repo/dev-libs/envdumppkg/envdumppkg-1.0.ebuild"),
                "setup",
            ],
            capture_output=True, text=True, check=False, env=env,
        )

    r = run({})
    assert r.returncode == 0, r.stderr
    assert f"PORTAGE_TMPDIR={probe}" in r.stdout
    assert f"PORTAGE_BUILDDIR={probe}/portage/dev-libs/envdumppkg-1.0" in r.stdout

    # Precedence leg: a process PORTAGE_TMPDIR beats the env file's.
    other = tmp_path / "process-tmp"
    other.mkdir()
    r = run({"PORTAGE_TMPDIR": str(other)})
    assert r.returncode == 0, r.stderr
    assert f"PORTAGE_TMPDIR={other}" in r.stdout
    assert f"PORTAGE_BUILDDIR={other}/portage/dev-libs/envdumppkg-1.0" in r.stdout


def test_standalone_ebuild_setup_fails_for_a_missing_per_package_tmpdir(
    ebuild_binary, tmp_path
):
    """Backlog #99 (S0 cell E, standalone): the env file names a
    `PORTAGE_TMPDIR` that does not exist -- Portage fails with its exact
    `_check_temp_dir` text and exit 1, and so does portuale."""
    probe = tmp_path / "probe-tmp"  # deliberately not created
    cfg = _cfg_with_envdump_tmpdir(tmp_path, probe)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(tmp_path / "root")
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env.pop("PORTAGE_TMPDIR", None)
    r = subprocess.run(
        [
            str(ebuild_binary),
            str(cfg / "repo/dev-libs/envdumppkg/envdumppkg-1.0.ebuild"),
            "setup",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert (
        f"The directory specified in your PORTAGE_TMPDIR variable, '{probe}',\n"
        "does not exist." in r.stderr
    )


def test_emerge_atom_source_build_sees_the_per_package_tmpdir(
    emerge_binary, tmp_path
):
    """Backlog #99 (S0 cell D, merge scheduler): the same env file under
    `emerge dev-libs/envdumppkg` puts the build under the per-package
    tmpdir -- the pre-clean, the phase chain and the merge share one
    resolved root. The calling env carries no `PORTAGE_TMPDIR`."""
    import shutil

    probe = tmp_path / "probe-tmp"
    probe.mkdir()
    cfg = _cfg_with_envdump_tmpdir(tmp_path, probe)
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env.pop("PORTAGE_TMPDIR", None)
    result = subprocess.run(
        [str(emerge_binary), "dev-libs/envdumppkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 1) dev-libs/envdumppkg-1.0::testrepo to {root}" in result.stdout
    assert f"PORTAGE_BUILDDIR={probe}/portage/dev-libs/envdumppkg-1.0" in result.stdout


def test_emerge_atom_source_build_fails_for_a_missing_per_package_tmpdir(
    emerge_binary, tmp_path
):
    """Backlog #99 (S0 cell E, merge scheduler): the missing directory
    aborts the entry before anything runs, with Portage's text and exit 1."""
    import shutil

    probe = tmp_path / "probe-tmp"  # deliberately not created
    cfg = _cfg_with_envdump_tmpdir(tmp_path, probe)
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env.pop("PORTAGE_TMPDIR", None)
    result = subprocess.run(
        [str(emerge_binary), "dev-libs/envdumppkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "does not exist." in result.stdout + result.stderr


def _cfg_with_splitdebug_env(tmp_path, process_features):
    """Hermetic configroot copy mapping only `dev-libs/splitdbgpkg` to an
    env file with `FEATURES="splitdebug"` (backlog #98). The neighbour
    `dev-libs/splitdbgnbrpkg` has no entry. `process_features` is the
    calling env's `FEATURES` (`None` = unset)."""
    import shutil

    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    (cfg / "etc" / "portage" / "env" / "penv-splitdebug").write_text(
        'FEATURES="splitdebug"\n'
    )
    with (cfg / "etc" / "portage" / "package.env").open("a") as fh:
        fh.write("dev-libs/splitdbgpkg penv-splitdebug\n")
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env.pop("FEATURES", None)
    if process_features is not None:
        env["FEATURES"] = process_features
    return cfg, root, env


def _debug_trees(root):
    """Merged `.debug` files per probe binary (empty when estrip did not
    split). Layout-tolerant: Portage nests them under `usr/lib/debug/` with
    `.build-id` links beside them."""
    probe = sorted(
        str(p.relative_to(root))
        for p in (root / "usr/lib/debug").rglob("splitdbg-hello.debug")
    )
    neighbour = sorted(
        str(p.relative_to(root))
        for p in (root / "usr/lib/debug").rglob("splitnbr-hello.debug")
    )
    return probe, neighbour


def test_emerge_per_package_features_splitdebug_is_per_entry(
    emerge_binary, tmp_path
):
    """Backlog #98 (S0 cell C shape): a `FEATURES="splitdebug"` env file
    for `dev-libs/splitdbgpkg` splits *its* binary into a `.debug` tree
    while the neighbour built in the same run keeps an unsplit binary --
    the value is per-entry, not a run-wide clobber. Both binaries built
    with `-g`, so estrip has info to split in both cases."""
    cfg, root, env = _cfg_with_splitdebug_env(tmp_path, None)
    assert cfg is not None  # the configroot copy carries the mapping
    result = subprocess.run(
        [str(emerge_binary), "dev-libs/splitdbgpkg", "dev-libs/splitdbgnbrpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Completed (1 of 2) dev-libs/splitdbgpkg-1.0::testrepo to {root}" in result.stdout
    assert f">>> Completed (2 of 2) dev-libs/splitdbgnbrpkg-1.0::testrepo to {root}" in result.stdout
    # Both binaries merged (both builds ran).
    assert (root / "usr/bin/splitdbg-hello").is_file()
    assert (root / "usr/bin/splitnbr-hello").is_file()
    probe, neighbour = _debug_trees(root)
    assert len(probe) == 1, probe
    assert neighbour == [], neighbour


def test_emerge_calling_env_prunes_a_per_package_features_token(
    emerge_binary, tmp_path
):
    """Backlog #98 (S0 cell B shape): the calling env's `-splitdebug`
    prunes the env file's `splitdebug` token, so no `.debug` tree is
    produced for either package."""
    _, root, env = _cfg_with_splitdebug_env(tmp_path, "-splitdebug")
    result = subprocess.run(
        [str(emerge_binary), "dev-libs/splitdbgpkg", "dev-libs/splitdbgnbrpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert (root / "usr/bin/splitdbg-hello").is_file()
    probe, neighbour = _debug_trees(root)
    assert probe == [], probe
    assert neighbour == [], neighbour


def test_standalone_ebuild_setup_sees_the_per_package_features(
    ebuild_binary, tmp_path
):
    """Backlog #98 (standalone): the env file's `FEATURES` folds onto
    the run-wide list in the standalone phase env too -- the resolved
    base value must survive `phase_env_vars`' own `FEATURES` literal
    (which only covers the no-config fallback)."""
    import shutil

    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    (cfg / "etc" / "portage" / "env" / "penv-standalone-features").write_text(
        'FEATURES="standalone-probe"\n'
    )
    with (cfg / "etc" / "portage" / "package.env").open("a") as fh:
        fh.write("dev-libs/envdumppkg penv-standalone-features\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(tmp_path / "root")
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env.pop("FEATURES", None)
    result = subprocess.run(
        [
            str(ebuild_binary),
            str(cfg / "repo/dev-libs/envdumppkg/envdumppkg-1.0.ebuild"),
            "setup",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "standalone-probe" in result.stdout


def test_emerge_atom_with_buildpkg_writes_a_binpkg_and_still_merges(
    emerge_binary, tmp_path
):
    """`FEATURES=buildpkg` / `--buildpkg`/`-b` (Portage _emerge/EbuildBinpkg):
    a source `emerge <atom>` also writes a binpkg into $PKGDIR (before the
    vdb merge), then merges normally. `--buildpkg=n` wins over the
    FEATURE. With no `BINPKG_FORMAT` configured, the artefact is a
    `.gpkg.tar` -- Portage `cnf/make.globals:43`'s own default (backlog
    #173; the pre-#173 pin expected the old xpak `.tbz2` here)."""
    import shutil
    import tarfile as _tarfile

    def _gpkg_image_names(gpkg):
        """The installed-file list inside a `.gpkg.tar`'s compressed
        image member (the member suffix follows `BINPKG_COMPRESS`,
        so it is located by prefix, not pinned). The inner tar is
        rooted at `image/` (unlike an xpak's `./`), which is stripped
        so entries read as installed paths."""
        with _tarfile.open(gpkg, "r") as outer:
            image_member = next(
                n for n in outer.getnames() if "/image.tar." in f"/{n}"
            )
            with _tarfile.open(
                fileobj=outer.extractfile(image_member), mode="r|*"
            ) as inner:
                return [
                    m.name.lstrip("./").removeprefix("image/")
                    for m in inner
                ]

    def _fresh_root():
        root = tmp_path / f"root{_fresh_root.n}"
        _fresh_root.n += 1
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
        env["PKGDIR"] = str(root / "pkgdir")
        env.pop("FEATURES", None)
        return root, env

    _fresh_root.n = 0

    # FEATURES=buildpkg: binpkg built + merged.
    root, env = _fresh_root()
    env["FEATURES"] = "buildpkg"
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert ">>> Building package for dev-libs/packagepkg-1.0..." in r.stdout
    gpkg = root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar"
    assert gpkg.is_file()
    assert not (root / "pkgdir/dev-libs/packagepkg-1.0.tbz2").exists()
    assert "usr/share/packagepkg/hello.txt" in _gpkg_image_names(gpkg)
    assert "CPV: dev-libs/packagepkg-1.0" in (root / "pkgdir/Packages").read_text()
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()

    # -b flag, no FEATURE: same.
    root, env = _fresh_root()
    r = subprocess.run(
        [str(emerge_binary), "-b", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert (root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar").is_file()

    # --buildpkg=n wins over FEATURES=buildpkg: no binpkg, still merges.
    root, env = _fresh_root()
    env["FEATURES"] = "buildpkg"
    r = subprocess.run(
        [str(emerge_binary), "--buildpkg=n", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert not (root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar").exists()
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()

    # --buildpkg-exclude skips the binpkg for a matching entry (still merged);
    # a non-matching atom leaves the binpkg on.
    root, env = _fresh_root()
    r = subprocess.run(
        [str(emerge_binary), "-b", "--buildpkg-exclude", "dev-libs/packagepkg",
         "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert not (root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar").exists()
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()

    root, env = _fresh_root()
    r = subprocess.run(
        [str(emerge_binary), "-b", "--buildpkg-exclude", "dev-libs/other",
         "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert (root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar").is_file()


def test_emerge_usepkg_merges_a_local_pkgdir_binary_without_getbinpkg(
    emerge_binary, tmp_path
):
    """Portage merges a local `$PKGDIR` binary on `-k`/`--usepkg`
    (or `-K`) alone -- `--getbinpkg` is only about *also* consulting a
    remote binhost. Regression test for L1-b (portuale gated binary-merge
    *execution* on `--getbinpkg` even for a purely local `$PKGDIR`,
    aborting with `resolved to a binary package -- pass --getbinpkg`)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
    env["PKGDIR"] = str(root / "pkgdir")
    env.pop("FEATURES", None)

    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    # Backlog #173: no `BINPKG_FORMAT` configured, so the default-built
    # artefact is a `.gpkg.tar` (was `.tbz2` pre-#173).
    assert (root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar").is_file()

    env["PORTAGE_TMPDIR"] = str(tmp_path / "ptmp-merge")
    r = subprocess.run(
        [str(emerge_binary), "-k", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "--getbinpkg" not in r.stderr
    assert f">>> Emerging binary (1 of 1) dev-libs/packagepkg-1.0::testrepo for {root}" in r.stdout
    assert f">>> Installing (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}" in r.stdout
    assert f">>> Completed (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}" in r.stdout
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()
    assert (root / "usr/share/packagepkg/hello.txt").is_file()


def test_emerge_without_display_flags_shows_no_merge_list_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #185: a Portage non-`--pretend` `emerge` with no display flags
    shows no merge list before merging -- only the resolution-phase
    display. Portage `_emerge/actions.py:464-469` (the `mergelist_shown`
    branch) shows the list only with `--ask`, `--tree` or `--verbose`;
    the m185 container probe (`emerge --oneshot --usepkgonly
    probe/probe-a` in six shapes, Portage 3.0.81.3 -- gating identical in
    3.0.82.2 by source read) shows the plain shape printing
    `Calculating dependencies ... done!` (Portage `stdout_spinner.py`,
    STATIC mode) plus the timing line (Portage
    `depgraph.py::_show_resolution_report`; the wall-clock seconds are
    fixed to 0.00 by `PORTUALE_DETERMINISTIC`, only the `backtrack: B/M`
    signal varies) and no list before the first `>>>`."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
    env["PKGDIR"] = str(root / "pkgdir")
    env.pop("FEATURES", None)

    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    assert (root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar").is_file()

    env["PORTAGE_TMPDIR"] = str(tmp_path / "ptmp-merge")
    r = subprocess.run(
        [str(emerge_binary), "-k", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "[ebuild" not in r.stdout
    assert "[binary" not in r.stdout
    assert "These are the packages" not in r.stdout
    assert "Calculating dependencies ... done!" in r.stdout
    assert "Dependency resolution took 0.00 s (backtrack:" in r.stdout
    assert r.stdout.index("Calculating dependencies ... done!") < r.stdout.index(
        f">>> Emerging binary (1 of 1) dev-libs/packagepkg-1.0::testrepo for {root}"
    )
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()


def test_emerge_oneshot_prints_news_count_notice_twice_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196: a Portage non-`--pretend` `emerge` prints the GLEP 42
    news-count notice twice -- once before resolution (Portage
    `_emerge/actions.py:4264`, `run_action`, only when `--pretend` is
    absent) and again after the merge (Portage `_emerge/post_emerge.py:155`,
    `post_emerge`, once the vdb changed). Both go through Portage
    `post_emerge.py:37` `display_news_notification` (gated on `news` in
    FEATURES plus a nonzero unread count, counted by Portage
    `portage/news.py` `NewsManager`), printing Portage
    `news.py:509` `display_news_notifications`' text:
    ` * IMPORTANT: N news items need reading for repository '<repo>'.`
    plus ` * Use eselect news read to view new items.`. The m185
    container probe shows the pre-resolution notice standing first in
    Portage's pre-`>>>` output (news, blank, header, `Calculating...`).
    The fixture testrepo carries thirteen news items, five of them
    relevant (see `test_check_news_counts_unread_relevant_items`), so
    the hermetic count here is 5. Portage `display_news_notification` is
    gated on `news` in FEATURES; the fixture config root ships no
    `make.globals` (and the suite strips the calling-env `FEATURES`),
    so this test opts in with `FEATURES="news"` -- the same layering a
    Portage `FEATURES="news" emerge ...` invocation uses. The
    `--buildpkgonly` step shows the pre-resolution notice only: it
    never merges, so Portage's `_pkgs_changed` stays false and its
    `post_emerge` early-returns with no second notice."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
    env["PKGDIR"] = str(root / "pkgdir")
    env["FEATURES"] = "news"

    b = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    assert b.stdout.count("news items need reading") == 1
    assert "5 news items need reading for repository 'testrepo'." in b.stdout
    assert "Use eselect news read to view new items." in b.stdout
    assert b.stdout.index("need reading") < b.stdout.index(
        "Calculating dependencies ... done!"
    )

    env["PORTAGE_TMPDIR"] = str(tmp_path / "ptmp-merge")
    r = subprocess.run(
        [str(emerge_binary), "-k", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    # Twice: pre-resolution, then post-merge -- and in that order (the
    # pre notice stands before `Calculating...`, the post notice after
    # the last `>>>` merge line).
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 2
    assert r.stdout.count("Use eselect news read to view new items.") == 2
    assert r.stdout.index("need reading") < r.stdout.index(
        "Calculating dependencies ... done!"
    )
    assert r.stdout.rindex("need reading") > r.stdout.rindex(">>>")
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()
    # Portage `NewsManager.updateItems`' own write-back: the evaluated
    # items sit in `.unread` (and `.skip`) under ROOT.
    unread = (root / "var/lib/gentoo/news/news-testrepo.unread").read_text().splitlines()
    assert len(unread) == 5


def test_emerge_buildpkgonly_without_news_feature_prints_no_notice(
    emerge_binary, tmp_path
):
    """Backlog #196, the FEATURES gate: Portage
    `_emerge/post_emerge.py:38` skips the notice wholesale unless
    `news` is in `FEATURES` (no evaluation, no output, no state
    files) -- so a non-`--pretend` run without the feature prints no
    notice at either point. (The merge flow without the feature is
    covered by every neighbouring `env.pop("FEATURES", None)` test,
    e.g. the #185 no-merge-list test directly above.)"""
    import shutil

    root = tmp_path / "root-gated"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
    env["PKGDIR"] = str(root / "pkgdir")
    env.pop("FEATURES", None)

    b = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    assert "news items need reading" not in b.stdout
    assert "eselect news read" not in b.stdout
    assert not (root / "var/lib/gentoo/news").exists()


def _news_env(tmp_path, name):
    """Backlog #196 fix round 1: an isolated ROOT (a copy of the
    fixtures' `var`, so merges/unmerges never touch the git-tracked
    tree) with `FEATURES="news"` opted in -- the same layering a Portage
    `FEATURES="news" emerge ...` invocation uses. Returns `(root,
    env)`."""
    import shutil

    root = tmp_path / name
    # `mtimedb` is runtime state, not fixture state (backlog #267): a
    # stale one in the shared fixtures' `var` (left by any real-merge
    # run against ROOT=fixtures) would ride along here and make the
    # resume-clear assertions (`not mtimedb.exists()`) fail on its
    # `resume_backup` residue rather than on this test's own bookkeeping.
    shutil.copytree(
        Path(FIXTURES_ROOT) / "var", root / "var",
        ignore=fixtures_copytree_ignore("mtimedb"),
    )
    # Steady-state global-updates record for this scratch ROOT: without
    # it the run would apply the fixture updates here (printing the
    # block and renaming the copied VDB entries), which is what Portage
    # does on a fresh root too -- not what the news pins grade.
    seed_updates_record(root)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
    env["PKGDIR"] = str(root / "pkgdir")
    env["FEATURES"] = "news"
    return root, env


def test_emerge_pretend_prints_news_count_notice_at_the_end_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 fix round 1: Portage's `emerge --pretend` prints the
    GLEP 42 count notice at the end of the run (Portage
    `_emerge/post_emerge.py:112-117`, `post_emerge`: the vdb never
    changes under `--pretend`, so the `--pretend` arm prints the
    notice through Portage `post_emerge.py:37`
    `display_news_notification` -- gated on `news` in FEATURES plus a
    nonzero unread count, counted by Portage `portage/news.py`
    `NewsManager`). There is no pre-resolution notice under
    `--pretend` (Portage `_emerge/actions.py:4264` only fires when
    `--pretend` is absent), so exactly one notice appears, after the
    merge list -- and Portage's own `updateItems` write-back lands in
    `.unread` under ROOT, like on every other notice path."""
    root, env = _news_env(tmp_path, "root-pretend-news")

    r = subprocess.run(
        [str(emerge_binary), "--pretend", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert r.stdout.count("Use eselect news read to view new items.") == 1
    assert r.stdout.index("[ebuild") < r.stdout.index("need reading")
    unread = (root / "var/lib/gentoo/news/news-testrepo.unread").read_text().splitlines()
    assert len(unread) == 5


def test_emerge_pretend_failed_resolve_still_prints_news_notice_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 fix round 1: Portage calls `post_emerge`
    unconditionally after `action_build` (Portage
    `_emerge/actions.py:4289-4297`), so the `--pretend` arm (Portage
    `post_emerge.py:112-117`) prints the notice even when the resolve
    itself failed. `dev-libs/anyofunresolvable` aborts the resolve
    (its `||` RDEPEND has no visible candidate anywhere -- see
    `test_any_of_group_falls_back_to_every_alternative_when_none_satisfiable`),
    yet the end notice still prints exactly once."""
    root, env = _news_env(tmp_path, "root-pretend-fail-news")

    r = subprocess.run(
        [str(emerge_binary), "--pretend", "dev-libs/anyofunresolvable"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert r.stdout.count("Use eselect news read to view new items.") == 1
    unread = (root / "var/lib/gentoo/news/news-testrepo.unread").read_text().splitlines()
    assert len(unread) == 5


def test_emerge_failed_resolve_still_prints_pre_notice_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 (review Minor item 6): the pre-resolution notice
    (Portage `_emerge/actions.py:4264`) sits before `action_build`, so it
    fires even when the resolve itself later fails -- a plain
    `emerge dev-libs/anyofunresolvable` exits 1 with exactly one
    notice (the pre one, before `Calculating...`), and no post notice
    (nothing merged, so Portage's `_pkgs_changed` gate stays shut)."""
    root, env = _news_env(tmp_path, "root-resolve-fail-news")

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/anyofunresolvable"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert r.stdout.count("Use eselect news read to view new items.") == 1
    assert r.stdout.index("need reading") < r.stdout.index(
        "Calculating dependencies ... done!"
    )
    assert not (root / "var/db/pkg/dev-libs/anyofunresolvable-1.0").exists()


def test_emerge_quiet_still_prints_news_count_notice_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 (review Minor item 6): Portage
    `display_news_notification` (Portage `post_emerge.py:37`) consults
    neither `--quiet` nor `--ask` -- so a quiet `--buildpkgonly`
    run with `news` in FEATURES still prints the (pre-resolution)
    notice exactly once."""
    root, env = _news_env(tmp_path, "root-quiet-news")

    b = subprocess.run(
        [str(emerge_binary), "-q", "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    assert b.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert b.stdout.count("Use eselect news read to view new items.") == 1


def test_emerge_failed_merge_prints_news_notice_when_the_vdb_changed_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 fix round 1: Portage `post_emerge.py:155` prints the
    notice regardless of retval (`retval` only feeds `exit_msg`,
    `:104-108`). `dev-libs/schedok` merges first, then
    `dev-libs/schedbad`'s `src_install` dies (the deliberate fixture
    build failure -- see
    `test_emerge_jobs_keep_going_skips_a_failed_builds_dependents`):
    the vdb changed, so the notice prints a second time, after the
    failing `>>>` line -- two notices in total (pre + post-failure),
    in that order."""
    root, env = _news_env(tmp_path, "root-merge-fail-news")

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/schedok", "dev-libs/schedbad"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()
    assert not (root / "var/db/pkg/dev-libs/schedbad-1.0").exists()
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 2
    assert r.stdout.count("Use eselect news read to view new items.") == 2
    assert r.stdout.index("need reading") < r.stdout.index(
        "Calculating dependencies ... done!"
    )
    assert r.stdout.rindex("need reading") > r.stdout.rindex(">>>")


def test_emerge_failed_merge_without_any_merge_prints_no_post_notice_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 fix round 1: the failure-path notice is still
    gated on Portage's `_pkgs_changed` (Portage `post_emerge.py:112-117`
    early-returns when nothing changed). With the failing
    `dev-libs/schedbad` first, nothing merges at all -- so only the
    pre-resolution notice prints, exactly once."""
    root, env = _news_env(tmp_path, "root-merge-fail-silent-news")

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/schedbad", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert not (root / "var/db/pkg/dev-libs/schedok-1.0").exists()
    assert not (root / "var/db/pkg/dev-libs/schedbad-1.0").exists()
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert r.stdout.count("Use eselect news read to view new items.") == 1


def test_emerge_unmerge_prints_news_count_notice_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #196 fix round 1: Portage calls `post_emerge` after the
    uninstall actions too (Portage `_emerge/actions.py:4164-4175` --
    clean/depclean/prune/unmerge/rage-clean, except
    deselect/buildpkgonly/fetchonly/pretend), whose tail is the same
    GLEP 42 notice. Seed `dev-libs/binpkgrmpkg-1.0` via a direct
    `ebuild <file> merge` (like the neighbouring `-C` test): a
    pretend `-p -C` prints no notice (Portage skips `post_emerge`
    under `--pretend`), while the real `-C` prints it exactly once,
    after the removal -- and the package is really gone."""
    root, env = _news_env(tmp_path, "root-unmerge-news")
    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/binpkgrmpkg/binpkgrmpkg-1.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").is_dir()

    p = subprocess.run(
        [str(emerge_binary), "-p", "-C", "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert "news items need reading" not in p.stdout
    assert "eselect news read" not in p.stdout
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").is_dir()

    r = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert r.stdout.count("Use eselect news read to view new items.") == 1
    assert r.stdout.index(">>> Unmerging (1 of 1)") < r.stdout.index("need reading")
    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
    unread = (root / "var/lib/gentoo/news/news-testrepo.unread").read_text().splitlines()
    assert len(unread) == 5


def test_emerge_resume_prints_news_notices_like_portage(emerge_binary, tmp_path):
    """Backlog #231 (a): Portage `run_action` prints the pre-resolution
    news-count notice before `action_build` -- and the resume handling
    lives inside `action_build` (Portage `_emerge/actions.py:220-4289`)
    -- so a resumed build prints it too; Portage `post_emerge`
    (`post_emerge.py:155`, called unconditionally at
    `actions.py:4289-4297`) prints the post notice once the resumed
    merge changed the vdb. `dev-libs/schedbad`'s src_install dies, so
    the seed run (`schedbad` first: nothing merges) prints the notice
    exactly once; `--resume --pretend` prints it exactly once (the
    `post_emerge.py:112-117` pretend arm -- the pre notice is itself
    `--pretend`-gated); `--resume --skipfirst` merges `schedok` and
    prints it twice, pre before `*** Resuming merge...` and post after the
    last `>>>` line."""
    import json

    root, env = _news_env(tmp_path, "root-resume-news")

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/schedbad", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    mtimedb = root / "var/cache/edb/mtimedb"
    saved = json.loads(mtimedb.read_text())
    assert [x[2] for x in saved["resume"]["mergelist"]] == [
        "dev-libs/schedbad-1.0", "dev-libs/schedok-1.0",
    ]

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--pretend"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 2
    assert r.stdout.count("Use eselect news read to view new items.") == 2
    assert r.stdout.index("need reading") < r.stdout.index("*** Resuming")
    assert r.stdout.rindex("need reading") > r.stdout.rindex(">>>")
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()
    # The emptied resume list deletes the `resume` key (Portage
    # `_emerge/Scheduler.py:1804-1806`); the file stays for the
    # steady-state `updates` record it also carries.
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert saved["updates"]


def test_mrg_remote_success_prints_no_post_merge_notice_like_portage(
    mrg_binary, fixture_env, tmp_path
):
    """Backlog #231 (b): the remote-execution early return skips
    `post_emerge`'s tail -- correctly so. The remote plan merges onto
    the remote host; the local `${ROOT}/var/db/pkg` is never touched,
    so Portage's `_pkgs_changed` gate (Portage
    `_emerge/post_emerge.py:112-117`) evaluates false and -- the run
    being non-`--pretend` -- the tail would print nothing. Same
    local-transport setup as
    `test_mrg_remote_resolve_merges_a_binhost_binary` but with
    `FEATURES="news"` and a fixture-`var` client ROOT (the hermetic
    5-count vdb): the pre-resolution notice prints exactly once,
    before `Calculating...`, and no post-merge notice follows the
    remote merge."""
    import shutil as _shutil

    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    root = tmp_path / "root-remote-news"
    _shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = _remote_resolve_env(fixture_env, root, clientetc)
    env["FEATURES"] = "news"
    result = subprocess.run(
        [str(mrg_binary),
         "--getbinpkgonly",
         "--remote-hostname", "localtest",
         "--remote-transport", "local",
         "--remote-root", str(root),
         "--remote-workdir", str(tmp_path / "work-news"),
         "--remote-etc-portage", f"server:{clientetc}",
         "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Remote merged dev-libs/binpkgrmpkg-1.0" in result.stdout
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0/CONTENTS").is_file()
    assert result.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert result.stdout.index("need reading") < result.stdout.index("Calculating")


def _read_news_pty_run(emerge_binary, env, answers="Yes\nNo\n", flags=None):
    """Run `emerge --ask --read-news --oneshot dev-libs/schedok` with
    stdin on a pty (Portage `actions.py:3920-3926` rejects `--ask` on a
    non-terminal). `script(1)` provides the pty -- resolved absolutely
    so a test can empty `PATH` -- and its own stdin (a pipe here) feeds
    the child's answers. `flags` overrides the two prompt flags (backlog
    #234 pins the `--ask=True` / `--read-news=True` spellings through
    it). Returns the completed process."""
    import shlex as _shlex
    import shutil as _shutil

    script = _shutil.which("script") or "/usr/bin/script"
    argv = [
        str(emerge_binary),
        *(flags if flags is not None else ["--ask", "--read-news"]),
        "--oneshot", "dev-libs/schedok",
    ]
    cmd = " ".join(_shlex.quote(a) for a in argv)
    return subprocess.run(
        [script, "-qec", cmd, "/dev/null"],
        input=answers,
        capture_output=True, text=True, check=False, env=env,
    )


def _ask_pty_with_sigint(emerge_binary, args, env, prompt_marker, timeout=300):
    """Run `emerge ...` under `script(1)` (pty stdin, satisfying Portage's
    `--ask` TTY gate) and deliver SIGINT as a `^C` byte *after* the
    prompt is up: the byte is written to script's stdin only once
    `prompt_marker` is observed on the child's output, so the signal
    cannot strike during startup or the resolve (where SIGINT must
    keep killing the process as today). This models a terminal user's
    Ctrl-C at the prompt -- the pty line discipline raises a real
    SIGINT, which Portage `_emerge/UserQuery.query`
    (`_emerge/UserQuery.py:74-76`) catches out of `input()`
    (backlog #240). Returns the completed process; stdout carries the
    pty output, as in `_read_news_pty_run`."""
    import select as _select
    import shlex as _shlex
    import shutil as _shutil
    import time as _time

    script = _shutil.which("script") or "/usr/bin/script"
    cmd = " ".join(_shlex.quote(a) for a in [str(emerge_binary), *args])
    proc = subprocess.Popen(
        [script, "-qec", cmd, "/dev/null"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    out = b""
    marker = prompt_marker.encode()
    deadline = _time.monotonic() + timeout
    while marker not in out:
        remaining = deadline - _time.monotonic()
        if remaining <= 0:
            proc.kill()
            raise AssertionError(
                f"timed out waiting for {prompt_marker!r}; got so far: "
                f"{out.decode(errors='replace')}"
            )
        ready, _, _ = _select.select([proc.stdout], [], [], remaining)
        if not ready:
            continue
        chunk = os.read(proc.stdout.fileno(), 65536)
        if not chunk:
            break
        out += chunk
    proc.stdin.write(b"\x03")
    proc.stdin.flush()
    rest, err = proc.communicate(timeout=timeout)
    return subprocess.CompletedProcess(
        [str(emerge_binary), *args],
        proc.returncode,
        (out + rest).decode(errors="replace"),
        (err or b"").decode(errors="replace"),
    )


def test_emerge_ask_read_news_spawns_eselect_like_portage(emerge_binary, tmp_path):
    """Backlog #231 (c): Portage `_emerge/actions.py:4266-4281` -- once
    the pre-resolution notice printed, `--ask --read-news` prompts
    "Would you like to read the news items while calculating
    dependencies?" and spawns `eselect news read` on "Yes", then
    continues into the resolve. The stub on `PATH` records its argv;
    the declined merge prompt still exits 130 with `Quitting.`."""
    root, env = _news_env(tmp_path, "root-ask-read-news")
    stubdir = tmp_path / "stubs"
    stubdir.mkdir()
    marker = stubdir / "eselect.log"
    (stubdir / "eselect").write_text(
        f'#!/bin/sh\necho "$@" >> {marker}\n'
    )
    (stubdir / "eselect").chmod(0o755)
    env["PATH"] = f"{stubdir}{os.pathsep}{env.get('PATH', '')}"

    r = _read_news_pty_run(emerge_binary, env)
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Would you like to read the news items while calculating dependencies?" in r.stdout
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert "Quitting." in r.stdout
    assert marker.read_text() == "news read\n"


def test_emerge_ask_read_news_no_skips_eselect_like_portage(emerge_binary, tmp_path):
    """Backlog #231 (c), the "No" arm: Portage's `== "Yes"` check fails,
    so no spawn happens and the run continues -- the stub marker never
    appears, while the notice still printed once and the declined merge
    prompt still exits 130."""
    root, env = _news_env(tmp_path, "root-ask-read-news-no")
    stubdir = tmp_path / "stubs-no"
    stubdir.mkdir()
    marker = stubdir / "eselect.log"
    (stubdir / "eselect").write_text(
        f'#!/bin/sh\necho "$@" >> {marker}\n'
    )
    (stubdir / "eselect").chmod(0o755)
    env["PATH"] = f"{stubdir}{os.pathsep}{env.get('PATH', '')}"
    r = _read_news_pty_run(emerge_binary, env, answers="No\nNo\n")
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Would you like to read the news items while calculating dependencies?" in r.stdout
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert not marker.exists()


def test_emerge_ask_read_news_eof_exits_before_resolve_like_portage(emerge_binary, tmp_path):
    """Backlog #234 (a): Portage `_emerge/UserQuery.query`
    (`_emerge/UserQuery.py:74-76`) prints `Interrupted.` and exits
    `128 + SIGINT` on EOF -- the news prompt's `sys.exit` fires before
    `action_build`. A VEOF byte (`Ctrl-D`) on the pty is the terminal
    user's EOF (Portage's `input()` raises `EOFError` on it): the run must
    print `Interrupted.`, exit 130, and never reach the resolve
    (`Calculating dependencies` stays absent)."""
    root, env = _news_env(tmp_path, "root-ask-read-news-eof")
    r = _read_news_pty_run(emerge_binary, env, answers="\x04")
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Would you like to read the news items while calculating dependencies?" in r.stdout
    assert "Interrupted." in r.stdout
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert "Calculating dependencies" not in r.stdout


def test_emerge_ask_read_news_sigint_exits_before_resolve_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #240: Portage `_emerge/UserQuery.query`
    (`_emerge/UserQuery.py:74-76`) catches `KeyboardInterrupt` out of
    `input()`, prints `Interrupted.`, and exits `128 + SIGINT` from
    inside `query` -- the news prompt's `sys.exit` fires before
    `action_build`. A `^C` byte delivered through the pty *after* the
    prompt is up (see `_ask_pty_with_sigint`) is the terminal user's
    Ctrl-C (the line discipline raises a real SIGINT): the run must
    print `Interrupted.` (and no `Quitting.` -- Portage's `== "Yes"`
    comparison never runs), exit 130, and never reach the resolve
    (`Calculating dependencies` stays absent). Before the fix the
    process died by signal with no `Interrupted.` line."""
    root, env = _news_env(tmp_path, "root-ask-read-news-sigint")
    r = _ask_pty_with_sigint(
        emerge_binary,
        ["--ask", "--read-news", "--oneshot", "dev-libs/schedok"],
        env,
        "Would you like to read the news items while calculating dependencies?",
    )
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Would you like to read the news items while calculating dependencies?" in r.stdout
    assert "Interrupted." in r.stdout
    assert "Quitting." not in r.stdout
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert "Calculating dependencies" not in r.stdout


def test_emerge_ask_merge_sigint_prints_interrupted_without_quitting_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #240: the same Ctrl-C at the merge prompt (Portage
    `_emerge/actions.py:527-536` through
    `_emerge/UserQuery.py:74-76`). EOF there used to print a spurious
    `Quitting.` after `Interrupted.`; a `^C` died by signal with
    neither line. Now: `Interrupted.` exactly once, no `Quitting.`,
    exit 130 -- Portage exits from inside `query`, so its `Quitting.`
    never runs either."""
    import shutil

    root = tmp_path / "root-ask-merge-sigint"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    r = _ask_pty_with_sigint(
        emerge_binary,
        ["--ask", "--oneshot", "dev-libs/schedok"],
        env,
        "Would you like to merge these packages?",
    )
    assert r.returncode == 130, (r.stdout, r.stderr)
    # (No `[Yes/No]` suffix: under `script` the child's stdout is a
    # tty, so the choices print colorized with the escapes between
    # `?` and `[` -- the question itself stays contiguous.)
    assert "Would you like to merge these packages?" in r.stdout
    assert r.stdout.count("Interrupted.") == 1, (r.stdout, r.stderr)
    assert "Quitting." not in r.stdout
    assert not (root / "var/db/pkg/dev-libs/schedok-1.0").exists()


def test_emerge_config_select_sigint_prints_interrupted_without_quitting_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #240 follow-up: the config `Selection?` menu goes
    through the same `UserQuery.query` in Portage (`_emerge/actions.py:746` through
    `_emerge/UserQuery.py:74-76`), so Ctrl-C there prints
    `Interrupted.` and exits `128 + SIGINT` -- `X`'s own `Quitting.`
    (`actions.py:747-748`) never runs. Two stub vdb entries make
    `dev-libs/seltest` match twice, reaching the menu with no ebuild
    work; the `^C` delivery is the same prompt-synchronized pty byte
    as the merge-prompt pin above."""
    root = tmp_path / "root-config-select-sigint"
    for v in ("1.0", "2.0"):
        (root / f"var/db/pkg/dev-libs/seltest-{v}").mkdir(parents=True)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    r = _ask_pty_with_sigint(
        emerge_binary,
        ["--ask", "--config", "dev-libs/seltest"],
        env,
        "Selection?",
    )
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Please select a package to configure:" in r.stdout
    assert r.stdout.count("Interrupted.") == 1, (r.stdout, r.stderr)
    assert "Quitting." not in r.stdout


def test_emerge_ask_read_news_true_spellings_prompt_like_portage(emerge_binary, tmp_path):
    """Backlog #234 (b): Portage `true_y_or_n` (`main.py:321-322,625`)
    accepts `--ask=True` / `--read-news=True` (a bare flag inserts
    `"True"` via `insert_optional_args`, the choices admit it, and `in
    true_y` normalizes it at `main.py:802-805,950-953`). The `=True`
    pair prompts exactly like the bare flags: "No" to the news prompt
    skips eselect, "No" to the merge prompt exits 130 with `Quitting.`."""
    root, env = _news_env(tmp_path, "root-ask-read-news-true")
    stubdir = tmp_path / "stubs-true"
    stubdir.mkdir()
    marker = stubdir / "eselect.log"
    (stubdir / "eselect").write_text(
        f'#!/bin/sh\necho "$@" >> {marker}\n'
    )
    (stubdir / "eselect").chmod(0o755)
    env["PATH"] = f"{stubdir}{os.pathsep}{env.get('PATH', '')}"
    r = _read_news_pty_run(
        emerge_binary, env, answers="No\nNo\n",
        flags=["--ask=True", "--read-news=True"],
    )
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Would you like to read the news items while calculating dependencies?" in r.stdout
    assert r.stdout.count("5 news items need reading for repository 'testrepo'.") == 1
    assert "Quitting." in r.stdout
    assert not marker.exists()


def test_emerge_ask_true_spelling_hits_the_tty_gate_like_portage(emerge_binary, tmp_path):
    """Backlog #234 (b): `--ask=True` parses as ask-on (Portage
    `true_y_or_n` choices + `in true_y` normalization,
    `main.py:321-322,802-805`), so a non-terminal stdin hits Portage
    `actions.py:3920-3926`'s gate exactly like a bare `--ask` (before
    the fix `--ask=True` died as an unrecognized option)."""
    root, env = _news_env(tmp_path, "root-ask-true-gate")
    r = subprocess.run(
        [str(emerge_binary), "--ask=True", "--oneshot", "dev-libs/schedok"],
        stdin=subprocess.DEVNULL,
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert '"--ask" should only be used in a terminal' in r.stderr


def test_emerge_ask_read_news_without_eselect_prints_portage_hint(
    emerge_binary, tmp_path
):
    """Backlog #231 (c): Portage catches the spawn's `OSError` (eselect
    missing) and prints `Please install eselect to use this feature.`
    (Portage `_emerge/actions.py:4284-4287`). `PATH` is emptied so the
    spawn must fail; the "Yes" is still consumed and the declined merge
    prompt still exits 130. (`script` merges the child's stderr into
    the pty, so the message is asserted on stdout here; the dedicated
    Rust test pins the stderr stream with separate pipes.)"""
    root, env = _news_env(tmp_path, "root-ask-read-news-missing")
    empty = tmp_path / "empty-path"
    empty.mkdir()
    env["PATH"] = str(empty)
    r = _read_news_pty_run(emerge_binary, env)
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "Please install eselect to use this feature." in r.stdout


def test_emerge_usepkgonly_fails_a_truncated_binpkg_at_merge_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #174 (review fixes): Portage's `emerge --oneshot --usepkgonly
    l32/faultpkg` with the gpkg truncated to half (the `Packages` index
    still carries the whole-file `SIZE`) *selects* the binary -- Portage's
    default `FEATURES=pkgdir-index-trusted` trusts the index at scan --
    and fails at merge: `>>> Emerging binary (1 of 1)` then
    `!!! Digest verification failed:` / `!!! <path>` /
    `!!! Reason: Failed on size verification` / `!!! Got:` /
    `!!! Expected:` / `File renamed to
    '<path>._checksum_failure_.<8 x [a-z0-9_]>'` (Portage
    `tempfile.mkstemp` shape) / `>>> Failed to emerge <cpv> for <root>,
    Log file:` / blank / `>>>  '<build.log>'` (Portage
    `Scheduler._failed_pkg_msg`, with the ` for <root>` suffix since
    `ROOT != "/"`) -- and nothing else: no resume-list notice (Portage's
    notices fire only for resolution-time failures), no `emerge: ...`
    line (a merge failure exits via `FAILURE`), rc 1, clean root.
    Portuale used to fully parse the container at scan, drop the
    candidate with `!!! Invalid binary package`, and end in `there are
    no ebuilds to satisfy` -- none of Portage's block, its strings, or
    the rename appeared.

    Real-execution shape: build `dev-libs/packagepkg` into a scratch
    `$PKGDIR` (which writes the index entry, like the bed's
    `--buildpkg` + `--regen`), truncate the archive to half, and merge
    it with `-k --oneshot`."""
    import re
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
    env["PKGDIR"] = str(root / "pkgdir")
    env.pop("FEATURES", None)

    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    (built,) = sorted((root / "pkgdir/dev-libs").glob("packagepkg-1.0.*"))
    whole = built.stat().st_size
    half = whole // 2
    with built.open("r+b") as f:
        f.truncate(half)

    env["PORTAGE_TMPDIR"] = str(tmp_path / "ptmp-merge")
    r = subprocess.run(
        [str(emerge_binary), "-k", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    # The binary is selected (not dropped at scan): Portage's merge block.
    assert f">>> Emerging binary (1 of 1) dev-libs/packagepkg-1.0::testrepo for {root}" in r.stdout
    assert "\n!!! Digest verification failed:\n" in r.stdout
    assert f"!!! {built}\n" in r.stdout
    assert "!!! Reason: Failed on size verification\n" in r.stdout
    assert f"!!! Got: {half}\n" in r.stdout
    assert f"!!! Expected: {whole}\n" in r.stdout
    assert "there are no ebuilds to satisfy" not in r.stderr
    assert "Invalid binary package" not in r.stderr
    # Portage `Scheduler._failed_pkg_msg(..., "emerge", "for")`: the
    # ` for <root>` suffix (`ROOT != "/"` here), the `, Log file:`
    # suffix, then `>>>  '<log>'` -- each on its own `>>>` line with a
    # leading blank line. And nothing else: no resume-list notice, no
    # `emerge:` line (both absent in Portage's log for this case).
    log = tmp_path / "ptmp-merge/portage/dev-libs/packagepkg-1.0/temp/build.log"
    assert f"\n>>> Failed to emerge dev-libs/packagepkg-1.0 for {root}/, Log file:\n" in r.stdout
    assert f"\n>>>  '{log}'\n" in r.stdout
    assert "The resume list contains" not in r.stderr
    assert "binpkg digest verification failed" not in r.stderr
    # Portage `SchedulerInterface.output(msg, log_path)`: the block lands
    # in the package build.log too (non-empty, so Portage
    # `_locate_failure_log` reports it).
    logged = log.read_text()
    assert "!!! Digest verification failed:\n" in logged
    assert "!!! Reason: Failed on size verification\n" in logged
    # Portage's `._checksum_failure_.<rand>` rename in the same directory:
    # `tempfile.mkstemp` shape, 8 characters over `[a-z0-9_]`.
    renamed = sorted((root / "pkgdir/dev-libs").glob(f"{built.name}._checksum_failure_.*"))
    assert len(renamed) == 1, [p.name for p in (root / "pkgdir/dev-libs").iterdir()]
    rand = renamed[0].name.split("._checksum_failure_.", 1)[1]
    assert re.fullmatch(r"[a-z0-9_]{8}", rand), renamed[0].name
    assert f"File renamed to '{renamed[0]}'" in r.stdout
    assert not built.exists()
    # Clean root: nothing unpacked, no vdb entry.
    assert not (root / "var/db/pkg/dev-libs/packagepkg-1.0").exists()
    assert not (root / "usr/share/packagepkg/hello.txt").exists()


def test_getbinpkg_merge_honours_env_install_mask(emerge_binary, tmp_path):
    """`INSTALL_MASK` is in Portage's `environ_whitelist` and is
    non-incremental, so an `INSTALL_MASK="…" emerge -k --getbinpkg <atom>`
    from the calling environment overrides make.conf and is applied to
    the binary merge. Regression test for L1-d (the `--getbinpkg` merge
    read only the resolved make.conf/profile `INSTALL_MASK`, discarding
    the env value)."""
    import shutil

    def _fresh_root(n):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(root / "portage-tmpdir")
        env["PKGDIR"] = str(root / "pkgdir")
        env.pop("FEATURES", None)
        env.pop("INSTALL_MASK", None)
        return root, env

    # Build the binpkg into $PKGDIR once, then merge it from there.
    # Backlog #173: no `BINPKG_FORMAT` configured, so the default-built
    # artefact is a `.gpkg.tar` (was `.tbz2` pre-#173).
    root, env = _fresh_root(0)
    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env,
    )
    gpkg = root / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar"
    assert gpkg.is_file()

    # Control: no INSTALL_MASK -> the file merges.
    env2 = dict(env)
    env2["PORTAGE_TMPDIR"] = str(tmp_path / "ptmp-control")
    r = subprocess.run(
        [str(emerge_binary), "-k", "--getbinpkg", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env2,
    )
    assert r.returncode == 0, r.stderr
    assert (root / "usr/share/packagepkg/hello.txt").is_file()

    # Env INSTALL_MASK on a *fresh* root -> the file is masked out, but
    # the package still merges.
    root2, env3 = _fresh_root(1)
    shutil.copytree(root / "pkgdir", root2 / "pkgdir", dirs_exist_ok=True)
    env3["INSTALL_MASK"] = "/usr/share/packagepkg/hello.txt"
    r = subprocess.run(
        [str(emerge_binary), "-k", "--getbinpkg", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env3,
    )
    assert r.returncode == 0, r.stderr
    assert (root2 / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()
    assert not (root2 / "usr/share/packagepkg/hello.txt").exists()
    contents = (root2 / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").read_text()
    assert "hello.txt" not in contents


def _serve_binhost_500():
    """The bed's F3 stub (`differential-test-bed/layers/l32/run-cell.sh`
    `cell_f3`): every GET/HEAD answers 500. Ephemeral port (the bed pins
    18765; a test takes whatever is free). Returns `(server, port)`; the
    caller must `shutdown()` + `server_close()` in a `finally`."""
    import http.server
    import socketserver
    import threading

    class _H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"stub 500\n")

        def do_HEAD(self):
            self.send_response(500)
            self.end_headers()

        def log_message(self, *a):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    server = socketserver.TCPServer(("127.0.0.1", 0), _H)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def _clientetc_with_500_binhost(tmp_path, port):
    """A tmp `/etc/portage` copy of the fixture config (same repointing
    `_write_tmp_clientetc` does) whose ONLY binhost is the 500 stub --
    the bed's hermetic F3 setup (`rm -f binrepos.conf/*.conf` first, so
    no side reaches the network and no cached index masks the fault)."""
    import shutil as _shutil

    clientetc = tmp_path / "clientetc"
    _shutil.copytree(
        Path(FIXTURES_ROOT) / "etc/portage",
        clientetc / "etc/portage",
        symlinks=True,
    )
    profile_link = clientetc / "etc/portage/make.profile"
    profile_link.unlink(missing_ok=True)
    profile_link.symlink_to(Path(FIXTURES_ROOT) / "repo/profiles/default")
    (clientetc / "etc/portage/binrepos.conf").write_text(
        "[http500]\n"
        "priority = 50\n"
        f"sync-uri = http://127.0.0.1:{port}\n"
    )
    repos_conf = clientetc / "etc/portage/repos.conf"
    for conf in repos_conf.iterdir():
        if not conf.is_file():
            continue
        lines = []
        for line in conf.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith("location") and "=" in line:
                _, _, value = line.partition("=")
                value = value.strip()
                if value and not value.startswith("/"):
                    line = line.replace(value, str(Path(FIXTURES_ROOT) / value))
            lines.append(line)
        conf.write_text("\n".join(lines) + "\n")
    return clientetc


def _getbinpkg_500_env(tmp_path, root, clientetc, pkgdir):
    """Real-merge env against the tmp clientetc: fresh ROOT with the
    fixture vdb (so `samepkg` reads as installed), empty-or-stale
    caller-provided PKGDIR, proxy scrubbed so the loopback stub is
    reached directly (the bed is hermetic the same way)."""
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(clientetc)
    env["ROOT"] = str(root)
    # A binrepo without `location` downloads under `<EPREFIX>/var/cache/binhost`.
    env["PORTAGE_OVERRIDE_EPREFIX"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["PKGDIR"] = str(pkgdir)
    env.pop("FEATURES", None)
    for proxy in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        env.pop(proxy, None)
    return env


def test_getbinpkg_multi_instance_downloads_the_planned_build(emerge_binary, tmp_path):
    """Backlog #301 (`LLM/backlog-tasks-2026-10.md`). The binhost lists two
    builds of `dev-libs/packagepkg-1.0` -- BUILD_ID 1 (BUILD_TIME 100)
    first, BUILD_ID 2 (BUILD_TIME 200) second, like the live `seed-desk`
    index -- each with its own `PATH`. Portage fetches the instance the
    resolver planned (the newest, `-2`) into the binrepo's download directory. Portuale used to
    look the record up by `CPV` alone and take the *first* entry, so the
    plan said `-2` but `-1` was downloaded -- and, sitting in `$PKGDIR`,
    that stale build then shadowed the newer remote one on every later run
    (#300).

    The pin is the download choice, not the merge: both copies carry the
    same gpkg bytes (built once below, BUILD_ID 1 inside), which Portage rejects at extraction time for the renamed `-2` copy -- the file it
    fetched is still `-2`, confirmed on Portage 3.0.x. So only the
    resulting `$PKGDIR` listing is asserted."""
    import hashlib
    import shutil

    # One real gpkg to serve under both build ids.
    root0 = tmp_path / "root0"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root0 / "var", ignore=fixtures_copytree_ignore())
    env0 = _getbinpkg_500_env(tmp_path, root0, Path(FIXTURES_ROOT) / "etc/portage/..", root0 / "pkgdir")
    env0["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    (tmp_path / "portage-tmpdir").mkdir(exist_ok=True)
    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env0,
    )
    gpkg = root0 / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar"
    assert gpkg.is_file()

    binhost = tmp_path / "binhost"
    (binhost / "dev-libs/packagepkg").mkdir(parents=True)
    entries = ""
    for bid, bt in ((1, 100), (2, 200)):
        shutil.copy(gpkg, binhost / f"dev-libs/packagepkg/packagepkg-1.0-{bid}.gpkg.tar")
        entries += (
            f"BUILD_ID: {bid}\nBUILD_TIME: {bt}\nCPV: dev-libs/packagepkg-1.0\n"
            "DEFINED_PHASES: -\nEAPI: 8\nIUSE:\nKEYWORDS: amd64\n"
            f"PATH: dev-libs/packagepkg/packagepkg-1.0-{bid}.gpkg.tar\n"
            f"REPO: testrepo\nSIZE: {gpkg.stat().st_size}\n"
            f"MD5: {hashlib.md5(gpkg.read_bytes()).hexdigest()}\nSLOT: 0\nUSE:\n\n"
        )
    (binhost / "Packages").write_text(f"TIMESTAMP: 0\nVERSION: 0\nPACKAGES: 2\n\n{entries}")

    clientetc = _clientetc_with_500_binhost(tmp_path, 0)
    (clientetc / "etc/portage/binrepos.conf").write_text(
        f"[multiinst]\npriority = 1\nsync-uri = file://{binhost}\nverify-signature = false\n"
    )
    root1 = tmp_path / "root1"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root1 / "var", ignore=fixtures_copytree_ignore())
    pkgdir = tmp_path / "pkgdir1"
    env = _getbinpkg_500_env(tmp_path, root1, clientetc, pkgdir)
    (tmp_path / "portage-tmpdir").mkdir(exist_ok=True)
    subprocess.run(
        [str(emerge_binary), "-k", "--getbinpkgonly", "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    # A `binrepos.conf` section without `location` (and no PORTAGE_BINHOST) downloads
    # under `<EPREFIX>/var/cache/binhost/<name>` (`BinRepoConfigLoader`; backlog #428),
    # here EPREFIX = the test root via PORTAGE_OVERRIDE_EPREFIX; never into `$PKGDIR`.
    cache = root1 / "var/cache/binhost/multiinst"
    fetched = sorted(str(f.relative_to(cache)) for f in cache.rglob("*.gpkg.tar"))
    assert fetched == ["dev-libs/packagepkg/packagepkg-1.0-2.gpkg.tar"], fetched
    assert not list(pkgdir.rglob("*.gpkg.tar"))


@pytest.mark.parametrize(
    "digests",
    [(), ("size",), ("md5",)],
    ids=["no-size-no-checksum", "size-only", "checksum-only"],
)
def test_getbinpkgonly_refuses_a_remote_binary_without_size_and_checksum(
    emerge_binary, tmp_path, digests
):
    """Backlog #501 (plan 02.442 S2). Portage 3.0.83-r1 `BinpkgVerifier._start` refuses a
    remote binary unless the binhost index gives BOTH a `SIZE` and a checksum, and it does
    so after the download: the file is fetched (to `.partial`, left behind), the block
    below goes to stdout and the build log, nothing is installed, rc 1. SIZE alone and a
    checksum alone get the same text. Expected bytes captured on Portage 3.0.83-r1 with a
    fault-injection binhost (`LLM/evidence/2026-10-23-500-501/` in portuale: casts `s2-hb-*`,
    `harness/bhrun.sh`). The control row keeps both fields and merges."""
    import hashlib
    import shutil

    root0 = tmp_path / "root0"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root0 / "var", ignore=fixtures_copytree_ignore())
    env0 = _getbinpkg_500_env(
        tmp_path, root0, Path(FIXTURES_ROOT) / "etc/portage/..", root0 / "pkgdir"
    )
    env0["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    (tmp_path / "portage-tmpdir").mkdir(exist_ok=True)
    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env0,
    )
    gpkg = root0 / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar"
    data = gpkg.read_bytes()

    def serve_and_run(fields):
        binhost = tmp_path / ("binhost-" + "-".join(sorted(fields)))
        (binhost / "dev-libs/packagepkg").mkdir(parents=True)
        shutil.copy(gpkg, binhost / "dev-libs/packagepkg/packagepkg-1.0-1.gpkg.tar")
        extra = ""
        if "size" in fields:
            extra += f"SIZE: {len(data)}\n"
        if "md5" in fields:
            extra += f"MD5: {hashlib.md5(data).hexdigest()}\n"
        (binhost / "Packages").write_text(
            "TIMESTAMP: 0\nVERSION: 0\nPACKAGES: 1\n\nBUILD_ID: 1\nBUILD_TIME: 100\n"
            "CPV: dev-libs/packagepkg-1.0\nDEFINED_PHASES: -\nEAPI: 8\nIUSE:\n"
            "KEYWORDS: amd64\nPATH: dev-libs/packagepkg/packagepkg-1.0-1.gpkg.tar\n"
            f"REPO: testrepo\n{extra}SLOT: 0\nUSE:\n\n"
        )
        case = tmp_path / ("case-" + "-".join(sorted(fields)))
        case.mkdir()
        clientetc = _clientetc_with_500_binhost(case, 0)
        (clientetc / "etc/portage/binrepos.conf").write_text(
            f"[nodigest]\npriority = 1\nsync-uri = file://{binhost}\nverify-signature = false\n"
        )
        root = tmp_path / ("root-" + "-".join(sorted(fields)))
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = _getbinpkg_500_env(tmp_path, root, clientetc, tmp_path / "pkgdir-x")
        env["NOCOLOR"] = "true"
        # Portage always prints ROOT with a trailing slash. The display
        # normalises it since backlog #574; this run keeps the explicit slash
        # so the pin also covers the idempotent arm.
        env["ROOT"] = str(root) + "/"
        r = subprocess.run(
            [str(emerge_binary), "-1", "--getbinpkgonly", "--nodeps", "dev-libs/packagepkg"],
            capture_output=True, text=True, check=False, env=env,
        )
        return root, r

    root, r = serve_and_run(set(digests))
    cache = root / "var/cache/binhost/nodigest/dev-libs/packagepkg"
    partial = cache / "packagepkg-1.0-1.gpkg.tar.partial"
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert (
        "\n!!! Digest verification failed:\n"
        f"!!! {partial}\n"
        "!!! Reason: binhost's Packages index lacks size and checksum\n"
        "!!! for this package\n\n"
        f">>> Failed to emerge dev-libs/packagepkg-1.0 for {root}/\n"
    ) in r.stdout and r.stdout.endswith(f"for {root}/\n"), r.stdout
    # No build log: Portage has not initialised PORTAGE_LOG_FILE when it refuses.
    assert "Log file" not in r.stdout
    assert partial.is_file()
    assert not (cache / "packagepkg-1.0-1.gpkg.tar").exists()
    assert not (root / "var/db/pkg/dev-libs/packagepkg-1.0").exists()
    assert not (root / "usr/share/packagepkg/hello.txt").exists()
    assert "Failed on" not in r.stdout and "File renamed" not in r.stdout

    # Control: size and checksum both present -> merged.
    root, r = serve_and_run({"size", "md5"})
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert (root / "usr/share/packagepkg/hello.txt").is_file()
    assert "Digest verification failed" not in r.stdout


def test_getbinpkg_pretends_a_remote_binary_before_any_merge(emerge_binary, tmp_path):
    """Backlog #579: a remote binary whose binhost index record carries
    `pretend` in `DEFINED_PHASES` pretends up front, in the pass, before
    any merge. Portage fetches and verifies the binary inside the pretend
    pass (`lib/_emerge/Scheduler.py:1147-1180`), so the run shows
    `>>> Running pre-merge checks`, then the verifier's `;-) ... [ ok ]`
    line, then `>>> Emerging binary` -- captured live on Portage 3.0.83
    with a `file://` binhost serving the `binpkgpretendpkg` fixture
    (`LLM/evidence/2026-10-26-575-residues/t6/portage-ok.*`). The fixture
    hook appends `pretend` to `${EROOT}/var/lib/binpkgpretendpkg.log`, so
    the log proves the hook ran up front from the fetched metadata."""
    import hashlib

    binhost = tmp_path / "binhost"
    (binhost / "dev-libs").mkdir(parents=True)
    data = (Path(FIXTURES_ROOT) / "pkgdir/dev-libs/binpkgpretendpkg-1.0.tbz2").read_bytes()
    (binhost / "dev-libs/binpkgpretendpkg-1.0.tbz2").write_bytes(data)
    (binhost / "Packages").write_text(
        "TIMESTAMP: 0\nVERSION: 0\nPACKAGES: 1\n\n"
        "CPV: dev-libs/binpkgpretendpkg-1.0\n"
        "DEFINED_PHASES: install postinst preinst pretend setup\n"
        "EAPI: 8\nKEYWORDS: amd64\n"
        "PATH: dev-libs/binpkgpretendpkg-1.0.tbz2\n"
        "REPO: testrepo\n"
        f"SIZE: {len(data)}\n"
        f"MD5: {hashlib.md5(data).hexdigest()}\n"
        f"SHA1: {hashlib.sha1(data).hexdigest()}\n"
        "SLOT: 0\nUSE:\n\n"
    )

    clientetc = _clientetc_with_500_binhost(tmp_path, 0)
    (clientetc / "etc/portage/binrepos.conf").write_text(
        f"[t6binhost]\npriority = 1\nsync-uri = file://{binhost}\nverify-signature = false\n"
    )
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    seed_updates_record(root)
    env = _getbinpkg_500_env(tmp_path, root, clientetc, tmp_path / "pkgdir")
    (tmp_path / "portage-tmpdir").mkdir(exist_ok=True)
    r = subprocess.run(
        [str(emerge_binary), "-k", "--getbinpkg", "--oneshot", "--nodeps", "dev-libs/binpkgpretendpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    # The pass order: status line, then the verifier's success line, then
    # the merge's `>>> Emerging binary` line.
    status = r.stdout.find(">>> Running pre-merge checks for dev-libs/binpkgpretendpkg-1.0")
    assert status != -1, r.stdout
    verified = r.stdout.find("binpkgpretendpkg-1.0.tbz2 MD5 SHA1 size ;-)")
    assert verified != -1, r.stdout
    assert "[ ok ]" in r.stdout, r.stdout
    emerging = r.stdout.find(">>> Emerging binary (1 of 1) dev-libs/binpkgpretendpkg-1.0::testrepo")
    assert emerging != -1, r.stdout
    assert status < verified < emerging, r.stdout
    # `pretend` first: the hook ran up front in the pass, before the
    # merge's own `setup`/`preinst`/`postinst` appends.
    assert (root / "var/lib/binpkgpretendpkg.log").read_text().startswith("pretend\n")
    assert (root / "var/db/pkg/dev-libs/binpkgpretendpkg-1.0/CONTENTS").is_file()


def _hostile_gpkg(base_gpkg, dest, image_members=None, metadata_members=None):
    """Rewrite a built gpkg's image and/or metadata tar with crafted members.

    Members are `(name, type, linkname, data)`; python's tarfile writes `..` and
    absolute names as given. Both inner tars are written uncompressed, the Manifest
    is recomputed (BLAKE2B + SHA512 like `gpkg-helper.py`)."""
    import hashlib
    import io

    def pack(members):
        buf = io.BytesIO()
        with tarfile.open(mode="w", fileobj=buf, format=tarfile.GNU_FORMAT) as tf:
            for name, typ, link, data in members:
                ti = tarfile.TarInfo(name)
                ti.type, ti.linkname, ti.mtime = typ, link, 1700000000
                ti.mode = 0o755 if typ == tarfile.DIRTYPE else 0o644
                if typ == tarfile.CHRTYPE:
                    ti.devmajor, ti.devminor = 1, 3
                ti.size = len(data) if typ == tarfile.REGTYPE else 0
                tf.addfile(ti, io.BytesIO(data) if typ == tarfile.REGTYPE else None)
        return buf.getvalue()

    parts = {}
    with tarfile.open(base_gpkg) as outer:
        for m in outer.getmembers():
            base, _, name = m.name.partition("/")
            if name and name != "Manifest" and not name.endswith(".sig"):
                parts[name] = outer.extractfile(m).read()
    prefix = base
    if metadata_members is not None:
        old = next(n for n in parts if n.startswith("metadata.tar"))
        keep = []
        data = parts.pop(old)
        if old.endswith(".zst"):
            data = subprocess.run(["zstd", "-dc"], input=data, capture_output=True, check=True).stdout
        with tarfile.open(fileobj=__import__("io").BytesIO(data)) as inner:
            for m in inner.getmembers():
                if m.isreg():
                    keep.append((m.name, tarfile.REGTYPE, "", inner.extractfile(m).read()))
        parts["metadata.tar"] = pack(keep + metadata_members(keep))
    if image_members is not None:
        for n in [n for n in parts if n.startswith("image.tar")]:
            del parts[n]
        parts["image.tar"] = pack(image_members)
    manifest = "".join(
        f"DATA {n} {len(d)} BLAKE2B {hashlib.blake2b(d).hexdigest()} SHA512 {hashlib.sha512(d).hexdigest()}\n"
        for n, d in parts.items()
        if n != "gpkg-1"
    ) + f"DATA gpkg-1 0 BLAKE2B {hashlib.blake2b(b'').hexdigest()} SHA512 {hashlib.sha512(b'').hexdigest()}\n"
    with tarfile.open(dest, "w", format=tarfile.USTAR_FORMAT) as out:
        for n, d in [*parts.items(), ("Manifest", manifest.encode())]:
            ti = tarfile.TarInfo(f"{prefix}/{n}")
            ti.size, ti.mode, ti.mtime = len(d), 0o644, 1700000000
            out.addfile(ti, io.BytesIO(d))


_HOSTILE_D, _HOSTILE_S, _HOSTILE_L, _HOSTILE_F = (
    tarfile.DIRTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.REGTYPE,
)
# id -> (extra image members, the Danger line Portage 3.0.83-r1 prints)
_HOSTILE_SHAPES = {
    "dotdot-sub": ([("image/opt/..", _HOSTILE_D, "", b"")], "path traversal detected: image/opt/.."),
    "dotdot-bare": ([("..", _HOSTILE_D, "", b"")], "path traversal detected: .."),
    "dotdot-leading": ([("image/../outside", _HOSTILE_F, "", b"x")], "path traversal detected: image/../outside"),
    "dotdot-dotslash": ([("./../evil", _HOSTILE_F, "", b"x")], "path traversal detected: ./../evil"),
    "abs-path": ([("/etc/evil", _HOSTILE_F, "", b"x")], "absolute path detected: /etc/evil"),
    "duplicate": (
        [("image/usr/share/packagepkg/hello.txt", _HOSTILE_F, "", b"d")],
        "duplicate files detected: image/usr/share/packagepkg/hello.txt",
    ),
    "device": ([("image/hda", tarfile.BLKTYPE, "", b"")], "device file detected: image/hda"),
    "hardlink-outside-archive": ([("image/shadow", _HOSTILE_L, "/etc/shadow", b"")], "hardlink escape detected: image/shadow"),
    "symlink-parent-abs": (
        [("image/link", _HOSTILE_S, "/nonexistent-outside", b""), ("image/link/marker", _HOSTILE_F, "", b"x")],
        "symlink escape detected: image/link",
    ),
    "symlink-parent-rel": (
        [("image/link", _HOSTILE_S, "../../../outside", b""), ("image/link/marker", _HOSTILE_F, "", b"x")],
        "symlink escape detected: image/link",
    ),
    "symlink-root": (
        [("image/x", _HOSTILE_S, "/", b""), ("image/x/etc/evil", _HOSTILE_F, "", b"x")],
        "symlink escape detected: image/x/etc",
    ),
    "dir-through-symlink": (
        [("image/link", _HOSTILE_S, "/nonexistent-outside", b""), ("image/./link", _HOSTILE_D, "", b"")],
        "symlink escape detected: image/./link",
    ),
    "hardlink-to-escaping-symlink": (
        [("image/link", _HOSTILE_S, "/nonexistent-outside", b""), ("image/hardlink", _HOSTILE_L, "image/link", b"")],
        "symlink escape detected: image/link",
    ),
    "hardlink-relocated-rel": (
        [
            ("marker", _HOSTILE_F, "", b"staging"),
            ("image/deep/link", _HOSTILE_S, "../../marker", b""),
            ("image/hard", _HOSTILE_L, "image/deep/link", b""),
        ],
        "symlink escape detected: image/",
    ),
}
_HOSTILE_META_SHAPES = {
    "meta-symlink": lambda keep: [("metadata/EAPI", _HOSTILE_S, "SLOT", b"")],
    "meta-symlink-abs": lambda keep: [("metadata/EAPI", _HOSTILE_S, "/etc/hostname", b"")],
    "meta-hardlink": lambda keep: [("metadata/EAPI", _HOSTILE_L, "metadata/SLOT", b"")],
    "meta-chardev": lambda keep: [("metadata/EAPI", tarfile.CHRTYPE, "", b"")],
    "meta-dir": lambda keep: [("metadata/EAPI", _HOSTILE_D, "", b"")],
    "meta-extra-symlink": lambda keep: [("metadata/EXTRA", _HOSTILE_S, "SLOT", b"")],
    "meta-extra-dir": lambda keep: [("metadata/subdir", _HOSTILE_D, "", b"")],
}


@pytest.mark.parametrize(
    "shape", [*_HOSTILE_SHAPES, *_HOSTILE_META_SHAPES, "control-contained-symlink-parent"]
)
def test_usepkgonly_refuses_hostile_gpkg_archives_like_portage(emerge_binary, tmp_path, shape):
    """Backlog #500 (plan 02.442 S1). Portage 3.0.83-r1 refuses a gpkg whose image
    carries a `..` component (also `a/..` and a bare `..`), an absolute name, a duplicate,
    a device, a hard link to a non-member, a member whose parent or itself resolves outside
    the image through a symlink, or a hard link of a symlink that escapes (also once
    relocated), and a gpkg whose metadata tar has any member that is not a regular file
    (`gpkg.tar_safe_extract._check_member`, `_check_metadata_files`). rc 1, nothing
    installed, the image directory left empty. A file under a symlink parent that stays
    inside the image is accepted (upstream `test_contained_symlink_parent`). Shapes and
    verdicts captured on Portage 3.0.83-r1 (`LLM/evidence/2026-10-23-500-501/` in
    portuale: `build-hostile.py`, `harness/runpm.sh`, casts `*.portage.cast`). Message text
    is not compared byte for byte (portuale prefixes the archive path); the `Danger:`
    line and the metadata member name are."""
    root0 = tmp_path / "root0"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root0 / "var", ignore=fixtures_copytree_ignore())
    env0 = _getbinpkg_500_env(tmp_path, root0, Path(FIXTURES_ROOT) / "etc/portage/..", root0 / "pkgdir")
    env0["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    (tmp_path / "portage-tmpdir").mkdir(exist_ok=True)
    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env0,
    )
    base = root0 / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar"

    image = [
        ("image", _HOSTILE_D, "", b""),
        ("image/usr", _HOSTILE_D, "", b""),
        ("image/usr/share", _HOSTILE_D, "", b""),
        ("image/usr/share/packagepkg", _HOSTILE_D, "", b""),
        ("image/usr/share/packagepkg/hello.txt", _HOSTILE_F, "", b"hello\n"),
    ]
    metadata_members = None
    if shape in _HOSTILE_SHAPES:
        image += _HOSTILE_SHAPES[shape][0]
        needle = "Danger: " + _HOSTILE_SHAPES[shape][1]
    elif shape in _HOSTILE_META_SHAPES:
        needle = "Metadata member is not a regular file: metadata/"

        def metadata_members(keep, make=_HOSTILE_META_SHAPES[shape]):
            replaced = {m[0] for m in make(keep)}
            keep[:] = [k for k in keep if k[0] not in replaced]
            return make(keep)
    else:
        image += [
            ("image/usr/share/packagepkg/real", _HOSTILE_D, "", b""),
            ("image/usr/share/packagepkg/bin", _HOSTILE_S, "real", b""),
            ("image/usr/share/packagepkg/bin/tool", _HOSTILE_F, "", b"t\n"),
        ]
        needle = None
    pkgdir = tmp_path / "pkgdir-hostile"
    (pkgdir / "dev-libs").mkdir(parents=True)
    _hostile_gpkg(base, pkgdir / "dev-libs/packagepkg-1.0.gpkg.tar", image, metadata_members)

    root = tmp_path / "root-hostile"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = _getbinpkg_500_env(tmp_path, root, Path(FIXTURES_ROOT), pkgdir)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["NOCOLOR"] = "true"
    r = subprocess.run(
        [str(emerge_binary), "-1", "--usepkgonly", "--nodeps", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    out = r.stdout + r.stderr
    if needle is None:
        assert r.returncode == 0, out
        assert (root / "usr/share/packagepkg/real/tool").read_bytes() == b"t\n"
        return
    assert r.returncode == 1, out
    assert needle in out, out
    assert not (root / "var/db/pkg/dev-libs/packagepkg-1.0").exists()
    assert not (root / "usr/share/packagepkg/hello.txt").exists()
    for stray in ("etc/evil", "outside", "evil", "marker"):
        assert not (root / stray).exists() and not (tmp_path / stray).exists(), stray
    # No image directory ever holds a member: the refusal comes before any unpack.
    for image_dir in (tmp_path / "portage-tmpdir").rglob("image"):
        assert not any(image_dir.iterdir()), (image_dir, list(image_dir.iterdir()))


def test_usepkgonly_matches_portage_on_temp_root_and_dotdot_hardlink_shapes(emerge_binary, tmp_path):
    """Backlog #514 (plan `plan-residui-514-555.md` Task 1). Portage 3.0.83-r1's
    containment root is its temporary directory, one level above `image/`
    (`gpkg.tar_safe_extract.extractall`, `gpkg.py:741-768), and Python
    `tarfile` extracts what GNU tar 1.35 can not. Oracle: the crafted tars
    through real `tar_safe_extract` as root vs GNU tar
    (`LLM/evidence/2026-10-23-500-501/514-oracle-matrix.txt` in portuale).

    - `temp-root-bare` (`image/opt/link -> ../..`, climbing exactly to the
      temp root): Portage rc 0, tar rc 0. Pinned: rc 0, the link merges with
      its target byte-preserved.
    - `temp-root-member` (a file under that link): Portage rc 0 (the file
      lands in the temp root and is discarded with it), GNU tar rc 2
      (deferred `..` symlink). Documented divergence: portuale rc 1, nothing
      installed, the image dir left empty.
    - `dotdot-hardlink` (hard link of `image/deep/link -> ../marker` with a
      member under the hard link): Portage rc 0, GNU tar rc 2. Same
      documented divergence.
    - `relocated-in-place` (`image/opt/deep/link -> ../x` + hard link, no
      member under): Portage rc 0, tar rc 0. Pinned: rc 0, merged."""
    shapes = {
        "temp-root-bare": (
            [
                ("image/opt/link", _HOSTILE_S, "../..", b""),
            ],
            0,
            None,
        ),
        "temp-root-member": (
            [
                ("image/opt/link", _HOSTILE_S, "../..", b""),
                ("image/opt/link/tool", _HOSTILE_F, "", b"t\n"),
            ],
            1,
            "failed",
        ),
        "dotdot-hardlink": (
            [
                ("image/opt/marker", _HOSTILE_D, "", b""),
                ("image/opt/marker/f", _HOSTILE_F, "", b"m\n"),
                ("image/opt/deep", _HOSTILE_D, "", b""),
                ("image/opt/deep/link", _HOSTILE_S, "../marker", b""),
                ("image/opt/deep/hard", _HOSTILE_L, "image/opt/deep/link", b""),
                ("image/opt/deep/hard/x", _HOSTILE_F, "", b"x\n"),
            ],
            1,
            "failed",
        ),
        "relocated-in-place": (
            [
                ("image/opt/deep/link", _HOSTILE_S, "../x", b""),
                ("image/opt/hard2", _HOSTILE_L, "image/opt/deep/link", b""),
            ],
            0,
            None,
        ),
    }
    root0 = tmp_path / "root0"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root0 / "var", ignore=fixtures_copytree_ignore())
    env0 = _getbinpkg_500_env(tmp_path, root0, Path(FIXTURES_ROOT) / "etc/portage/..", root0 / "pkgdir")
    env0["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    (tmp_path / "portage-tmpdir").mkdir(exist_ok=True)
    subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=True, env=env0,
    )
    base = root0 / "pkgdir/dev-libs/packagepkg-1.0.gpkg.tar"

    image_base = [
        ("image", _HOSTILE_D, "", b""),
        ("image/usr", _HOSTILE_D, "", b""),
        ("image/usr/share", _HOSTILE_D, "", b""),
        ("image/usr/share/packagepkg", _HOSTILE_D, "", b""),
        ("image/usr/share/packagepkg/hello.txt", _HOSTILE_F, "", b"hello\n"),
    ]
    for shape, (extra, want_rc, needle) in shapes.items():
        pkgdir = tmp_path / f"pkgdir-{shape}"
        (pkgdir / "dev-libs").mkdir(parents=True)
        _hostile_gpkg(base, pkgdir / "dev-libs/packagepkg-1.0.gpkg.tar", image_base + extra, None)

        root = tmp_path / f"root-{shape}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = _getbinpkg_500_env(tmp_path, root, Path(FIXTURES_ROOT), pkgdir)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["NOCOLOR"] = "true"
        r = subprocess.run(
            [str(emerge_binary), "-1", "--usepkgonly", "--nodeps", "dev-libs/packagepkg"],
            capture_output=True, text=True, check=False, env=env,
        )
        out = r.stdout + r.stderr
        assert r.returncode == want_rc, (shape, out)
        if needle is None:
            assert (root / "usr/share/packagepkg/hello.txt").is_file(), (shape, out)
            if shape == "temp-root-bare":
                assert os.readlink(root / "opt/link") == "../..", (shape, out)
            if shape == "relocated-in-place":
                assert (root / "opt/hard2").is_symlink(), (shape, out)
        else:
            assert needle in out, (shape, out)
            assert not (root / "var/db/pkg/dev-libs/packagepkg-1.0").exists(), shape
            assert not (root / "usr/share/packagepkg/hello.txt").exists(), shape
            for stray in ("tool", "x"):
                assert not (root / stray).exists() and not (tmp_path / stray).exists(), (shape, stray)


def test_getbinpkg_with_500ing_binhost_falls_back_to_source(emerge_binary, tmp_path):
    """Backlog #175 case (b): the only binhost 500s every index fetch and
    PKGDIR is empty. Real (`bintree._populate_remote`'s `except OSError`,
    `bintree.py:1793-1809`) warns and resolves against the local pool,
    so with no binary anywhere the run falls back to the ebuild, builds
    from source, and exits 0 (`>>> Emerging (1 of 1)`, never `binary`).
    Portuale used to abort pre-resolution with
    `emerge: binhost ...: wget failed ...` + exit 1."""
    import shutil

    server, port = _serve_binhost_500()
    try:
        clientetc = _clientetc_with_500_binhost(tmp_path, port)
        root = tmp_path / "root"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        pkgdir = tmp_path / "empty-pkgdir"
        pkgdir.mkdir()
        env = _getbinpkg_500_env(tmp_path, root, clientetc, pkgdir)

        result = subprocess.run(
            [str(emerge_binary), "-k", "--getbinpkg", "--oneshot", "dev-libs/packagepkg"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert result.returncode == 0, result.stderr
        # Portage's own pair (stderr, shaped from the fetch -- see
        # portuale's `emerge_getbinpkg::binhost_fetch_warning`).
        assert (
            f"!!! [http500] Error fetching binhost package info from "
            f"'http://127.0.0.1:{port}'" in result.stderr
        )
        assert (
            "!!! [http500] HTTP Error 500: Internal Server Error" in result.stderr
        )
        # The raw wget transcript never reaches either stream.
        combined = result.stdout + result.stderr
        assert "awaiting response" not in combined
        # Source fallback: a plain `Emerging`, then a real build+merge.
        assert (
            f">>> Emerging (1 of 1) dev-libs/packagepkg-1.0::testrepo for {root}"
            in result.stdout
        )
        assert ">>> Emerging binary" not in result.stdout
        assert (root / "usr/share/packagepkg/hello.txt").read_text().strip() == (
            "hello from packagepkg"
        )
        assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()
    finally:
        server.shutdown()
        server.server_close()


def test_getbinpkg_with_500ing_binhost_and_stale_index_aborts_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #187 (the #175 case (a) residue): the only binhost 500s,
    but the local `$PKGDIR/Packages` still lists a binary whose file is
    gone (stale index). Portage trusts the index (default
    `FEATURES=pkgdir-index-trusted` runs `bintree._populate_local` with
    `reindex=False`, `bintree.py:937-938,1057-1064`), selects that binary
    (`>>> Emerging binary (1 of 1)`) and aborts rc 1 at merge:
    `!!! Tried to use non-existent binary for '<cpv>'` +
    `!!! Likely caused by an outdated index. Run 'emaint binhost -f'.`
    (`BinpkgVerifier.py:48-52`), then Portage's `>>> Failed to emerge
    <cpv>[ for <root>], Log file:` tail -- installing nothing, with no
    `emerge:` line (a merge failure exits via `FAILURE`). Expected bytes
    are the bed's real F3a log (run `l32-20260927T163413Z`,
    `binhost-merge.log`, rc 1). Portuale used to fail here with its own
    `no binpkg file under ...` error -- and, with any other binpkg file
    still present (like the bed's surviving `dep-a`), fell all the way
    back to the ebuild (rc 0).

    The second build (`dev-libs/samepkg`, already installed in the
    fixture vdb so resolution leaves it alone) keeps a live file in
    `$PKGDIR`, pinning exactly that bed shape: a non-empty scan that
    must still carry the orphan stanza."""
    import shutil

    server, port = _serve_binhost_500()
    try:
        clientetc = _clientetc_with_500_binhost(tmp_path, port)
        root = tmp_path / "root"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        pkgdir = tmp_path / "stale-pkgdir"
        build_env = _getbinpkg_500_env(tmp_path, root, clientetc, pkgdir)
        build_env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir-build")
        subprocess.run(
            [str(emerge_binary), "--buildpkgonly", "dev-libs/samepkg"],
            capture_output=True, text=True, check=True, env=build_env,
        )
        subprocess.run(
            [str(emerge_binary), "--buildpkgonly", "dev-libs/packagepkg"],
            capture_output=True, text=True, check=True, env=build_env,
        )
        # The builds wrote the `Packages` index; deleting just the
        # packagepkg file makes its stanza stale, exactly like the
        # bed's F3a (faultpkg removed from PKGDIR, index entry left
        # behind, dep-a's binpkg still on disk).
        stale = list(pkgdir.rglob("packagepkg-1.0*.gpkg.tar"))
        assert stale, "the build should have left a binpkg to remove"
        for path in stale:
            path.unlink()
        assert "CPV: dev-libs/packagepkg-1.0" in (pkgdir / "Packages").read_text()
        survivor = list(pkgdir.rglob("samepkg-1.0*.gpkg.tar"))
        assert survivor, "the surviving binpkg keeps the scan non-empty"

        env = _getbinpkg_500_env(tmp_path, root, clientetc, pkgdir)
        result = subprocess.run(
            [str(emerge_binary), "-k", "--getbinpkg", "--oneshot", "dev-libs/packagepkg"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert result.returncode == 1, result.stderr + result.stdout
        # The refresh was attempted and non-fatal (resolution proceeded
        # to select the stale binary), then the run aborted.
        assert "!!! [http500] Error fetching binhost package info from " in result.stderr
        assert (
            f">>> Emerging binary (1 of 1) dev-libs/packagepkg-1.0::testrepo for {root}"
            in result.stdout
        )
        # Portage's stale-index pair, byte for byte (`BinpkgVerifier.py`).
        assert (
            "!!! Tried to use non-existent binary for 'dev-libs/packagepkg-1.0'"
            in result.stdout
        )
        assert (
            "!!! Likely caused by an outdated index. Run 'emaint binhost -f'."
            in result.stdout
        )
        # Portage's failure tail, with this run's `for <root>` and log.
        assert (
            f">>> Failed to emerge dev-libs/packagepkg-1.0 for {root}/, Log file:"
            in result.stdout
        )
        assert ">>>  '" in result.stdout and "temp/build.log'" in result.stdout
        # The tail is the whole failure: no `emerge:` line (Portage exits
        # via `FAILURE`, not the action error path) and none of
        # portuale's old `no binpkg file under ...` wording.
        assert "emerge: " not in result.stderr
        assert "no binpkg file under" not in result.stdout + result.stderr
        assert not (root / "usr/share/packagepkg/hello.txt").exists()
        assert not (root / "var/db/pkg/dev-libs/packagepkg-1.0").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_emerge_atom_oneshot_does_not_touch_the_world_file(emerge_binary, tmp_path):
    """--oneshot/-1 (Portage Scheduler._world_atom's own suppression set):
    the package still merges, but its atom is NOT recorded in world."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    world_before = (root / "var/lib/portage/world").read_bytes()
    result = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/packagepkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert (root / "var/db/pkg/dev-libs/packagepkg-1.0/CONTENTS").is_file()
    assert "Recording" not in result.stdout
    assert (root / "var/lib/portage/world").read_bytes() == world_before


def test_emerge_slotted_atom_is_recorded_slot_qualified_in_world(emerge_binary, tmp_path):
    """Real create_world_atom: "If the argument atom is precise enough to
    identify a specific slot then a slot atom will be returned." A
    `cat/pkg:slot` argument for a genuinely slotted cp (dev-libs/dualslotpkg
    has SLOT=1 and SLOT=2, neither "0") records `dev-libs/dualslotpkg:1`.
    An unslotted cp (dev-libs/packagepkg, SLOT="0" only) records the plain
    `cat/pkg` even when the arg carried `:0`."""
    import shutil

    def _root(n):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"portage-tmpdir{n}")
        return root, env

    # Slotted cp + slot-specific arg -> slot atom in world.
    root, env = _root(0)
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/dualslotpkg:1"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert '>>> Recording dev-libs/dualslotpkg:1 in "world" favorites file...' in r.stdout
    assert "dev-libs/dualslotpkg:1" in (root / "var/lib/portage/world").read_text().split()

    # Bare arg for the same slotted cp -> plain cat/pkg (arg isn't slot-specific).
    root, env = _root(1)
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/dualslotpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    world = (root / "var/lib/portage/world").read_text().split()
    assert "dev-libs/dualslotpkg" in world
    assert not any(w.startswith("dev-libs/dualslotpkg:") for w in world)

    # Unslotted cp (SLOT="0" only) + `:0` arg -> still plain cat/pkg.
    root, env = _root(2)
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/packagepkg:0"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    world = (root / "var/lib/portage/world").read_text().split()
    assert world.count("dev-libs/packagepkg") == 1
    assert "dev-libs/packagepkg:0" not in world


def test_emerge_custom_set_is_recorded_in_world_sets(emerge_binary, tmp_path):
    """Real depgraph.saveNomergeFavorites's @set half: `emerge @name` for
    a user-defined set records `@name` in var/lib/portage/world_sets (NOT
    the plain world file -- its member packages aren't directly-named
    atoms). `--oneshot` suppresses it, same as the world file."""
    import shutil

    def _root(n):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"portage-tmpdir{n}")
        return root, env

    root, env = _root(0)
    world_before = (root / "var/lib/portage/world").read_text()
    r = subprocess.run(
        [str(emerge_binary), "@innernestedset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert '>>> Recording @innernestedset in "world_sets" favorites file...' in r.stdout
    world_sets = (root / "var/lib/portage/world_sets").read_text().split()
    assert "@innernestedset" in world_sets
    assert world_sets == sorted(world_sets)
    # The set's member packages are NOT added to the plain world file.
    assert (root / "var/lib/portage/world").read_text() == world_before

    # --oneshot: still merges, but records nothing in world_sets.
    root, env = _root(1)
    ws_before = (root / "var/lib/portage/world_sets").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "@innernestedset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Recording" not in r.stdout
    assert (root / "var/lib/portage/world_sets").read_bytes() == ws_before


def test_emerge_jobs_builds_independent_packages_in_parallel(emerge_binary, tmp_path):
    """`emerge -jN <atom>` (Portage `_emerge/Scheduler.py`'s `_max_jobs`):
    run up to N `install` phases concurrently, dispatching a build only
    once every dependency it has is merged, and serializing the vdb merge.
    `dev-libs/schedparent` RDEPENDs the two independent leaves
    `schedleaf-a`/`schedleaf-b`; under `-j2` both leaves start building
    before either merges, then schedparent builds last. All three end up
    installed."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    # Portage `dblink.merge()`'s post-merge `clean` removes `${T}` after a
    # successful merge unless `FEATURES=keepwork` (backlog #42); the
    # build.log assertion below needs the real keepwork state.
    env["FEATURES"] = "keepwork"

    result = subprocess.run(
        [str(emerge_binary), "-j2", "dev-libs/schedparent"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout

    # Backlog #177: Portage `PackageMerge` prints `Installing` then
    # `Completed`, each `(N of M) cpv::repo`, per merged package.
    for i, pkg in enumerate(("schedleaf-a-1.0", "schedleaf-b-1.0", "schedparent-1.0")):
        assert f">>> Completed ({i + 1} of 3) dev-libs/{pkg}::testrepo to {root}" in out
        assert f">>> Installing ({i + 1} of 3) dev-libs/{pkg}::testrepo to {root}" in out
        assert (root / f"var/db/pkg/dev-libs/{pkg}/CONTENTS").is_file()

    # Both leaves' builds start before either one merges -- the mark of
    # Portage parallel dispatch, not a serial build+merge per package.
    emerge_a = out.index(f">>> Emerging (1 of 3) dev-libs/schedleaf-a-1.0::testrepo for {root}")
    emerge_b = out.index(f">>> Emerging (2 of 3) dev-libs/schedleaf-b-1.0::testrepo for {root}")
    first_leaf_merge = min(
        out.index(f">>> Completed (1 of 3) dev-libs/schedleaf-a-1.0::testrepo to {root}"),
        out.index(f">>> Completed (2 of 3) dev-libs/schedleaf-b-1.0::testrepo to {root}"),
    )
    assert max(emerge_a, emerge_b) < first_leaf_merge

    # schedparent (the dependent) only starts building after both leaves
    # have merged.
    assert out.index(f">>> Emerging (3 of 3) dev-libs/schedparent-1.0::testrepo for {root}") > max(
        out.index(f">>> Completed (1 of 3) dev-libs/schedleaf-a-1.0::testrepo to {root}"),
        out.index(f">>> Completed (2 of 3) dev-libs/schedleaf-b-1.0::testrepo to {root}"),
    )

    # Portage `Scheduler.JobStatusDisplay`: a running "X of Y complete" line.
    assert ">>> Jobs: 1 of 3 complete" in out
    assert ">>> Jobs: 3 of 3 complete" in out

    # Backlog #197 (n197 container probe, Portage
    # `_emerge/JobStatusDisplay.py::_display_status` on a non-tty): the
    # `>>> Jobs:` line shape is `Jobs: C of M complete[, R running][,
    # F failed][, W merge wait]` plus Portage's space padding to the
    # 68-column jobs field. Portage's `Load avg:` trailer is cut (fix
    # round 1, coordinator ruling B14: repeated-run determinism is a
    # jointly-owned gate, nondeterministic values never go to stdout --
    # exactly like #185 cut the resolution seconds); the counters, arms
    # and padding are pinned exactly, with no test-side normalisation.
    import re

    assert (
        ">>> Jobs: 0 of 3 complete, 1 running" + " " * 36 in out
    )
    assert ">>> Jobs: 3 of 3 complete" + " " * 47 in out
    assert "Load avg:" not in out
    for line in out.splitlines():
        if not line.startswith(">>> Jobs:"):
            continue
        assert re.fullmatch(
            r">>> Jobs: \d+ of 3 complete(, \d+ (running|failed|merge wait))* +",
            line,
        ), repr(line)
    # Dispatch order is deterministic: the first `1 running` line (leaf
    # A's dispatch) precedes both leaves' `>>> Emerging` lines, and the
    # final `3 of 3` line follows the last `>>> Completed` line.
    assert out.index(">>> Jobs: 0 of 3 complete, 1 running") < min(
        out.index(f">>> Emerging (1 of 3) dev-libs/schedleaf-a-1.0::testrepo for {root}"),
        out.index(f">>> Emerging (2 of 3) dev-libs/schedleaf-b-1.0::testrepo for {root}"),
    )
    assert out.index(
        ">>> Jobs: 3 of 3 complete" + " " * 47
    ) > out.index(
        f">>> Completed (3 of 3) dev-libs/schedparent-1.0::testrepo to {root}"
    )
    # Background mode (Portage `Scheduler._background_mode`): no leading
    # blank line anywhere between the first and the last `>>> Jobs:`
    # line -- every status line prints unblanked.
    jobs_first = out.index(">>> Jobs:")
    jobs_last = out.rindex(">>> Jobs: 3 of 3 complete")
    assert "" not in out[jobs_first:jobs_last].splitlines()

    # Portage `--quiet-build` (on by default under `--jobs`): each build's
    # own phase output is captured to `${T}/build.log`, NOT interleaved on
    # the parsable stdout. Every stdout line is a portuale-emitted `>>>` /
    # `[ebuild` line, never a stray phase / shell diagnostic -- plus, since
    # backlog #185, Portage's resolution-phase display: a non-`--pretend` run
    # prints `Calculating dependencies ... done!` and the timing line
    # (with its trailing blank line) before the first merge line (m185
    # container probe; no header and no list without
    # `--ask`/`--tree`/`--verbose`), which are none of the merge-row
    # prefixes below.
    for line in out.splitlines():
        if line in _POST_EMERGE_INFO_LINES:
            continue
        if (
            line == ""
            or line == "Calculating dependencies ... done!"
            or line.startswith("Dependency resolution took 0.00 s (backtrack:")
        ):
            continue
        assert line.startswith((">>>", "[ebuild", "[blocks", "[nomerge")), repr(line)
    assert (
        tmp_path / "portage-tmpdir/portage/dev-libs/schedleaf-a-1.0/temp/build.log"
    ).is_file()


def test_emerge_serial_merge_status_lines_carry_portages_leading_blank(
    emerge_binary, tmp_path
):
    """Backlog #197, S1 (Portage `_emerge/Scheduler.py::_status_msg`): a
    serial non-`--quiet` merge is not in background mode, so Portage prefixes every `>>>` status line with a blank line -- and prints no
    `>>> Jobs:` lines at all (the display is quiet). Merges the same
    three-package `schedparent` set the `-j2` pin above merges, one job
    at a time. Grounded in the n197 container probe (serial shape)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["FEATURES"] = "keepwork"

    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/schedparent"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert ">>> Jobs:" not in out
    lines = out.splitlines()
    statuses = [
        i
        for i, line in enumerate(lines)
        if line.startswith(">>> Emerging (")
        or line.startswith(">>> Installing (")
        or line.startswith(">>> Completed (")
    ]
    # All nine status lines (three packages x Emerging/Installing/
    # Completed) print, each immediately preceded by exactly one blank
    # line -- fix round 1: the pre-merge `println!` duplicated the
    # first one, so the first line's predecessors are pinned too (its
    # second predecessor is Portage's resolution-timing trailer, whose own
    # blank is the only other blank allowed there).
    assert len(statuses) == 9
    for i in statuses:
        assert lines[i - 1] == "", repr(lines[max(0, i - 2) : i + 1])
    # Since #351 S6 the install chain streams through the foreground tee and
    # Portage's shape shows: two blanks before `>>> Installing`
    # (S0 cell `m08-emerge-jobs1-portage.stdout`, byte-identical).
    for i in statuses[1:]:
        if lines[i].startswith(">>> Installing ("):
            assert lines[i - 2] == "" and lines[i - 3] != "", repr(lines[i - 3 : i + 1])
        else:
            assert lines[i - 2] != "", repr(lines[i - 2 : i + 1])
    first = statuses[0]
    assert lines[first - 1] == "" and lines[first - 2] == "", repr(
        lines[max(0, first - 3) : first + 1]
    )
    assert lines[first - 3] != "", repr(lines[max(0, first - 3) : first + 1])


def test_emerge_skips_noop_source_phases_like_portage(emerge_binary, tmp_path):
    """Backlog #456 (Portage `_emerge/EbuildExecuter.py::_can_skip_source_phases`;
    oracle `LLM/evidence/2026-10-21-b456/` -- host `emerge` 3.0.82.2 on the
    long-clean-multi `schedparent` root, default / `--quiet-build=n` /
    `--quiet-build=y` / `-j2` / `--verbose` / `--quiet` cells):
    a package with empty `A` (no `SRC_URI`) that defines none of
    `unpack`/`prepare`/`configure`/`compile`/`test` runs `pkg_setup` then
    straight to `src_install`. The `>>> Unpacking source...`,
    `>>> Source unpacked/prepared/configured/compiled` and
    `>>> Test phase [not enabled]` lines never print -- on default (this
    pin) and on explicit `--quiet-build=n` (the cut is flag-independent,
    both oracle cells are byte-identical there). `>>> Emerging`,
    `>>> Install ... into`, `>>> Completed installing ...`, the `Final
    size` lines and `>>> Installing`/`>>> Completed` stay, and the merge
    still lands (vdb `CONTENTS`). The `schedparent` set is the
    long-clean-multi shape the #452 long-cell recordings caught
    diverging."""
    import shutil

    skipped_markers = (
        ">>> Unpacking source...",
        ">>> Source unpacked in ",
        ">>> Preparing source",
        ">>> Source prepared.",
        ">>> Configuring source",
        ">>> Source configured.",
        ">>> Compiling source",
        ">>> Source compiled.",
        ">>> Test phase [not enabled]",
    )

    for n, args in enumerate(([], ["--quiet-build=n"])):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"pt{n}")

        r = subprocess.run(
            [str(emerge_binary), *args, "--oneshot", "dev-libs/schedparent"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert r.returncode == 0, r.stderr
        out = r.stdout
        for marker in skipped_markers:
            assert marker not in out, f"{args}: {marker!r} printed"
        for pkg in ("schedleaf-a-1.0", "schedleaf-b-1.0", "schedparent-1.0"):
            assert f">>> Emerging (" in out
            assert (
                f">>> Install dev-libs/{pkg} into "
                in out
            ), f"{args}: install line for {pkg} missing"
            assert (
                f">>> Completed installing dev-libs/{pkg} into "
                in out
            ), f"{args}: completed-install line for {pkg} missing"
            assert (
                root / f"var/db/pkg/dev-libs/{pkg}/CONTENTS"
            ).is_file(), f"{args}: {pkg} did not merge"


def test_emerge_quiet_build_n_still_shows_phases_for_source_packages(
    emerge_binary, tmp_path
):
    """Backlog #456 guard (same oracle + Portage
    `_emerge/EbuildExecuter.py::_can_skip_source_phases`): a package that
    defines one of the skippable phases (`dev-libs/unsetcflagspkg` defines
    `src_compile`) still runs the full chain -- `>>> Compiling source`
    prints on default and on explicit `--quiet-build=n`. The skip fires
    only when `DEFINED_PHASES` misses every skippable phase, so the
    `--quiet-build=n` / `--verbose` restores-lines review line holds for
    packages with something to build (the #437 `dev-util/good` oracle
    cell is the default-flag precedent for a defining package)."""
    import shutil

    for n, args in enumerate(([], ["--quiet-build=n"])):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"pt{n}")

        r = subprocess.run(
            [str(emerge_binary), *args, "--oneshot", "dev-libs/unsetcflagspkg"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert r.returncode == 0, r.stderr
        assert ">>> Compiling source" in r.stdout, args
        assert ">>> Source compiled." in r.stdout, args


def test_emerge_failed_postinst_keeps_the_world_empty(emerge_binary, tmp_path):
    """Backlog #444 (Portage `vartree.py::dblink.merge` `_postinst_failure`
    + `RETURNCODE_POSTINST_FAILURE`, `EbuildMerge._merge_exit`,
    `PackageMerge._install_exit`, `Scheduler._do_merge_exit`; oracle
    `LLM/evidence/2026-10-21-b444/` -- host `emerge` 3.0.82.2 on the
    hermetic `postinstfail` root, serial / `-q` / `--keep-going` /
    `-j2` / foreground cells): a `pkg_postinst` that dies after an
    otherwise successful merge still lands (files and vdb entry) and prints
    `>>> Completed`, then reports `>>> Failed to install <cpv> to <root>,
    Log file:` (never `Failed to emerge`), replays the die log with
    `FAILED postinst: 1`, and flushes a single end-of-run `Messages`
    block with `FAILED postinst` first. Nothing is recorded in the world
    file, the builddir is kept, the summary row carries no
    `(postinst failed)` suffix (that suffix is the returncode-OK
    binary-merge arm, which never fires for a source merge), and under
    `--keep-going` the dependents (`postinsttop`) merge in a resumed pass
    instead of being dropped.

    Keeping the world empty is a decided behaviour, not merely parity by
    accident: Portage 3.0.83 records no atom after a failed `pkg_postinst`
    either (owner decision (b) 2026-12-05; capture
    `LLM/evidence/02.990/s0.md`), so the name claims only what the asserts
    below check."""
    import shutil

    n = [0]

    def _run(*args):
        tag = n[0]
        n[0] += 1
        root = tmp_path / f"root{tag}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        ptdir = tmp_path / f"pt{tag}"
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(ptdir)
        r = subprocess.run(
            [str(emerge_binary), *args],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        return r, root, ptdir

    # Lone serial failure: the merge lands but nothing is world-recorded.
    r, root, ptdir = _run("dev-util/postinstfail")
    assert r.returncode == 1, r.stderr
    out = r.stdout
    assert (
        f">>> Completed (1 of 1) dev-util/postinstfail-1::testrepo to {root}"
        in out
    )
    assert (
        f">>> Failed to install dev-util/postinstfail-1 to {root}/, Log file:"
        in out
    )
    assert "Failed to emerge" not in out
    assert "FAILED postinst: 1" in out
    assert out.count("Messages for package dev-util/postinstfail-1") == 1
    assert "Recording dev-util/postinstfail" not in out
    assert "dev-util/postinstfail" not in (
        root / "var/lib/portage/world"
    ).read_text().split()
    assert (
        root / "var/db/pkg/dev-util/postinstfail-1/CONTENTS"
    ).is_file(), "the vdb entry must land"
    assert list(ptdir.rglob("postinstfail-1")), "the builddir must be kept"

    # `--keep-going`: the good and dependent packages still merge, the
    # dependent is not dropped, and the summary names only the failed one.
    r, root, ptdir = _run(
        "--keep-going",
        "dev-util/postinstfail",
        "dev-util/postinstgood",
        "dev-util/postinsttop",
    )
    assert r.returncode == 1, r.stderr
    out = r.stdout
    assert "*** Resuming merge..." in out
    assert "dropped because" not in out
    assert (
        f">>> Completed (1 of 3) dev-util/postinstfail-1::testrepo to {root}"
        in out
    )
    assert (
        f">>> Failed to install dev-util/postinstfail-1 to {root}/, Log file:"
        in out
    )
    assert (
        root / "var/db/pkg/dev-util/postinsttop-1/CONTENTS"
    ).is_file(), "the dependent must merge, not be dropped"
    world = (root / "var/lib/portage/world").read_text().split()
    assert "dev-util/postinstgood" in world
    assert "dev-util/postinsttop" in world
    assert "dev-util/postinstfail" not in world
    assert "(postinst failed)" not in (out + r.stderr)
    row = (
        f"(dev-util/postinstfail-1:0/0::testrepo, ebuild scheduled for merge to "
        f"'{root}'), Log file:"
    )
    assert row in r.stderr, r.stderr


def test_emerge_failed_postinst_oneshot_records_nothing(emerge_binary, tmp_path):
    """Backlog #990 (oracle `LLM/evidence/02.990/s0.md` -- host `emerge`
    3.0.83, the `oneshot-postinstfail` cell on the hermetic #444 root):
    `emerge -1 dev-util/postinstfail` still lands the merged files and vdb
    entry, fails with rc 1 and prints no `Recording dev-util/postinstfail`;
    the world file stays byte-identical to the copied fixture (which does
    not name the package). Owner decision (b) 2026-12-05: parity, no
    behaviour change, so this is a guard that is green before and after."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    world = root / "var/lib/portage/world"
    before = world.read_text()
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    r = subprocess.run(
        [str(emerge_binary), "-1", "dev-util/postinstfail"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert r.returncode == 1, r.stderr
    assert (root / "var/db/pkg/dev-util/postinstfail-1/CONTENTS").is_file(), (
        "the failed postinst cell must be a real merge, not an early error"
    )
    assert "Recording dev-util/postinstfail" not in r.stdout
    assert world.read_text() == before, "world must stay byte-identical"


def test_emerge_failed_postinst_then_depclean(emerge_binary, tmp_path):
    """Backlog #990 (oracle `LLM/evidence/02.990/s0.md` -- host `emerge`
    3.0.83, the `lone-postinstfail` and `then-depclean` cells on the
    hermetic #444 root): after the lone failed merge, `emerge --depclean -p`
    on the same root offers `dev-util/postinstfail`, because the package
    landed in the vdb but was never world-recorded. The preview must not
    unmerge anything. Owner decision (b) 2026-12-05: parity, no behaviour
    change."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    lone = subprocess.run(
        [str(emerge_binary), "dev-util/postinstfail"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert lone.returncode == 1, lone.stderr
    vdb_entry = root / "var/db/pkg/dev-util/postinstfail-1"
    assert vdb_entry.is_dir(), "the failed postinst merge must land in the vdb"

    d = subprocess.run(
        [str(emerge_binary), "--depclean", "-p"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert d.returncode == 0, d.stderr
    marker = ">>> These are the packages that would be unmerged:"
    assert marker in d.stdout, d.stdout
    block = d.stdout.split(marker, 1)[1]
    assert "dev-util/postinstfail" in block, d.stdout
    assert vdb_entry.is_dir(), "a depclean preview must not unmerge"


def test_emerge_quiet_verbose_shows_jobs_lines_without_blanks(
    emerge_binary, tmp_path
):
    """Backlog #197, S2 (Portage `Scheduler._background_mode` +
    `JobStatusDisplay`): `--quiet --verbose` is background mode with the
    display live, so a serial merge prints `>>> Jobs:` lines (start,
    build-end, merge-land, like the n197 probe's s3 shape) with no
    leading blanks anywhere; `--quiet` alone prints the same status
    lines with neither blanks nor Jobs lines (the probe's s4 shape).
    Portage's `Load avg:` trailer is cut (fix round 1, coordinator ruling
    B14 -- see the `-j2` pin above), so the lines pin byte-for-byte."""
    import shutil

    def _run(args, n):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"pt{n}")
        r = subprocess.run(
            [str(emerge_binary), *args, "--oneshot", "dev-libs/schedleaf-a"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert r.returncode == 0, r.stderr
        return r.stdout, root

    out, root = _run(["--quiet", "--verbose"], 0)
    assert ">>> Jobs: 0 of 1 complete, 1 running" + " " * 36 in out
    assert ">>> Jobs: 1 of 1 complete" + " " * 47 in out
    assert "Load avg:" not in out
    assert f">>> Emerging (1 of 1) dev-libs/schedleaf-a-1.0::testrepo for {root}" in out
    assert (
        f">>> Installing (1 of 1) dev-libs/schedleaf-a-1.0::testrepo to {root}"
        in out
    )
    assert (
        f">>> Completed (1 of 1) dev-libs/schedleaf-a-1.0::testrepo to {root}"
        in out
    )
    # No leading blanks anywhere in the status region (up to the last
    # status line; the post-merge `install-info` tail, when the host
    # prints one, lives after it -- see `_POST_EMERGE_INFO_LINES`).
    assert "" not in out[: out.index(">>> Jobs: 1 of 1 complete")].splitlines()

    out, root = _run(["--quiet"], 1)
    assert ">>> Jobs:" not in out
    assert "" not in out[: out.index(">>> Completed (1 of 1)")].splitlines()
    assert f">>> Emerging (1 of 1) dev-libs/schedleaf-a-1.0::testrepo for {root}" in out
    assert (
        f">>> Completed (1 of 1) dev-libs/schedleaf-a-1.0::testrepo to {root}"
        in out
    )


def test_emerge_jobs_failure_shape_counts_failed_exactly_once(
    emerge_binary, tmp_path
):
    """Backlog #197 fix round 1 (review Important 2): one failed build
    fires each failure event exactly once. Portage `_build_exit`'s failure
    arm assigns absolutely (`3rdparty/portage`
    `lib/_emerge/Scheduler.py:1641-1658`, `failed = len(_failed_pkgs)`
    -- 1 for a single failure) before the freed build slot (`running`)
    drops, so Portage prints exactly two `>>> Jobs:` lines: the failed-set
    line, then the running-drop line. Both the `--quiet-build=y`
    serial-captured split (`run_source_merge`'s captured branch) and
    the `-j2` scheduler are pinned: a single `schedbad` under `-j2`
    would take Portage's one-package serial reset (no Jobs lines at all),
    so the parallel leg pairs it with `schedslow` (still asleep in
    `src_compile` when `schedbad`'s `src_install` dies -- the same
    pairing the kill-in-flight test uses). `, 2 failed` is the pre-fix
    double-fire regressing. The run exits 1 naming the failed package;
    Portage's `>>> Failed to emerge` tail is binary-path-only, so the
    source failure surfaces on stderr instead."""
    import shutil

    def _run(args, pkgs, n):
        root = tmp_path / f"failroot{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"failpt{n}")
        r = subprocess.run(
            [str(emerge_binary), *args, "--oneshot", *pkgs],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert r.returncode == 1, (r.stdout, r.stderr)
        assert ">>> Failed to emerge dev-libs/schedbad-1.0 for" in r.stdout, (r.stdout, r.stderr)
        return r.stdout

    # Serial-captured split: dispatch, failed-set, running-drop -- Portage's
    # exact lines with Portage's padding (68-column field, no `Load avg:`
    # trailer: B14).
    out = _run(["--quiet-build=y"], ["dev-libs/schedbad"], 0)
    assert ">>> Jobs: 0 of 1 complete, 1 running" + " " * 36 in out
    assert ">>> Jobs: 0 of 1 complete, 1 running, 1 failed" + " " * 26 in out
    assert ">>> Jobs: 0 of 1 complete, 1 failed" + " " * 37 in out
    assert ", 2 failed" not in out
    assert "Load avg:" not in out

    # `-j2` scheduler: both leaves dispatch before either finishes, so
    # the failed-set line still shows both build slots occupied.
    out = _run(["-j2"], ["dev-libs/schedbad", "dev-libs/schedslow"], 1)
    assert ">>> Jobs: 0 of 2 complete, 1 running" + " " * 36 in out
    assert ">>> Jobs: 0 of 2 complete, 2 running" + " " * 36 in out
    assert ">>> Jobs: 0 of 2 complete, 2 running, 1 failed" + " " * 26 in out
    assert ">>> Jobs: 0 of 2 complete, 1 running, 1 failed" + " " * 26 in out
    assert ", 2 failed" not in out
    assert "Load avg:" not in out


def test_emerge_signal_while_building_stops_the_phase_and_exits_128_plus_n(
    emerge_binary, tmp_path
):
    """Backlog #411: a `SIGINT`/`SIGTERM` during a build prints
    `\\n\\nExiting on signal N`, stops the running phase and exits `128+N`
    (Portage `Scheduler.py` `merge` `sighandler`; `actions.py`
    `emergeexitsig`). Phases run in their own session, so a terminal `^C`
    reaches only the emerge process. Expected shape captured from Portage
    3.0.82.2 in a pty: `LLM/evidence/2026-10-19-b411/portage-ctrlc.txt`
    (rc 130, the sleeping compile gone). `schedslow` sleeps 120 s in
    `src_compile`, so a surviving phase shows as a live `sleep 120`."""
    import shutil
    import time

    def _sleepers(pt):
        found = []
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                cwd = os.readlink(f"/proc/{d}/cwd")
                cmd = Path(f"/proc/{d}/cmdline").read_bytes().replace(b"\0", b" ")
            except OSError:
                continue
            if cmd.strip() == b"sleep 120" and cwd.startswith(str(pt)):
                found.append(d)
        return found

    for n, (sig, rc) in enumerate([(signal.SIGINT, 130), (signal.SIGTERM, 143)]):
        root = tmp_path / f"sigroot{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        pt = tmp_path / f"sigpt{n}"
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(pt)
        proc = subprocess.Popen(
            [str(emerge_binary), "--oneshot", "dev-libs/schedslow"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        deadline = time.time() + 120
        while not _sleepers(pt):
            assert proc.poll() is None and time.time() < deadline
            time.sleep(0.2)
        proc.send_signal(sig)
        out, err = proc.communicate(timeout=60)
        assert proc.returncode == rc, (out, err)
        assert f"\n\nExiting on signal {int(sig)}\n" in err, err
        assert not _sleepers(pt), "the compile phase outlived the signal"


def test_emerge_quiet_build_redirects_a_single_job_build_to_the_log(
    emerge_binary, tmp_path
):
    """`--quiet-build[=y|n]` (Portage `Scheduler._background_mode`): at the
    default `-j1`, `--quiet-build=y` redirects a package's phase output to
    `${T}/build.log` instead of the terminal -- the same capture a `-j` >1
    run always does. Without it (the default) the output streams and no
    build.log is written. Either way the package builds and merges."""
    import shutil

    def _root(n):
        root = tmp_path / f"root{n}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"pt{n}")
        # Portage `dblink.merge()`'s post-merge `clean` removes `${T}` after
        # a successful merge unless `FEATURES=keepwork` (backlog #42);
        # the build.log assertions below need the real keepwork state.
        env["FEATURES"] = "keepwork"
        return root, env

    log_rel = "portage/dev-libs/packagepkg-1.0/temp/build.log"

    # --quiet-build=y: stdout carries only portuale's own `>>>` /
    # `[ebuild` lines; the phase output landed in build.log. Since backlog
    # #185, Portage's resolution-phase display also lands here: `Calculating
    # dependencies ... done!` and the timing line (with its trailing blank
    # line) precede the first merge line on every non-`--quiet`
    # non-`--pretend` run (m185 container probe) -- none of them a
    # merge-row prefix.
    root, env = _root(0)
    r = subprocess.run(
        [str(emerge_binary), "--quiet-build=y", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert f">>> Completed (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}" in r.stdout
    for line in r.stdout.splitlines():
        if line in _POST_EMERGE_INFO_LINES:
            continue
        if (
            line == ""
            or line == "Calculating dependencies ... done!"
            or line.startswith("Dependency resolution took 0.00 s (backtrack:")
        ):
            continue
        assert line.startswith((">>>", "[ebuild", "[blocks", "[nomerge")), repr(line)
    log = tmp_path / "pt0" / log_rel
    assert log.is_file() and log.stat().st_size > 0

    # Default: streamed. The test env sets FEATURES=keepwork, and Portage
    # keeps `${T}/build.log` then too (#351 S6; host Portage 3.0.82.2
    # keepwork re-run), the streamed output being teed into it.
    root, env = _root(1)
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert f">>> Completed (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}" in r.stdout
    assert (tmp_path / "pt1" / log_rel).is_file()


def test_emerge_compress_build_logs_gzips_the_build_log(emerge_binary, tmp_path):
    """`FEATURES=compress-build-logs` (backlog Tier 1): Portage
    `prepare_build_dirs.py` suffixes the log paths with `.gz` and Portage
    `EbuildPhase._open_log` gzip-encodes every phase's output into the
    file (one member per phase), with the failure tail and QA readers
    gunzipping on the way back. A `--quiet-build=y` build of
    `dev-libs/packagepkg` must therefore leave a `${T}/build.log.gz`
    (a symlink into `PORTAGE_LOGDIR` when set, Portage's
    `<CATEGORY><sep><PF><sep><logid_time>.log.gz` name) whose gunzipped
    bytes carry the phase output -- and a failing build
    (`dev-libs/schedbaddep`) must still fold the *decoded* tail into
    its error report."""
    import gzip
    import shutil

    # Success path, with PORTAGE_LOGDIR: the real log lives in the
    # logdir under the `.log.gz` name; `${T}/build.log.gz` links to it.
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    logdir = tmp_path / "logs"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["PORTAGE_LOGDIR"] = str(logdir)
    # `keepwork`: Portage `dblink.merge()`'s post-merge `clean` removes
    # `${T}` (including the `build.log.gz` symlink asserted below) after
    # a successful merge unless `FEATURES=keepwork` (backlog #42). The
    # real log file in PORTAGE_LOGDIR survives either way.
    env["FEATURES"] = "compress-build-logs keepwork"
    r = subprocess.run(
        [str(emerge_binary), "--quiet-build=y", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert f">>> Completed (1 of 1) dev-libs/packagepkg-1.0::testrepo to {root}" in r.stdout
    t_log = tmp_path / "pt/portage/dev-libs/packagepkg-1.0/temp/build.log.gz"
    assert t_log.is_symlink(), "with PORTAGE_LOGDIR the T log links to the real log"
    targets = list(logdir.glob("dev-libs:packagepkg-1.0:*.log.gz"))
    assert len(targets) == 1
    assert t_log.resolve() == targets[0]
    text = gzip.decompress(targets[0].read_bytes()).decode()
    assert len(text.splitlines()) > 0
    # No plain sidecar anywhere: every phase wrote through the pump.
    assert not (tmp_path / "pt/portage/dev-libs/packagepkg-1.0/temp/build.log").exists()

    # Failure path: the tail folded into the report is decoded, and the
    # header names the `.gz` log.
    root2 = tmp_path / "root2"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root2 / "var", ignore=fixtures_copytree_ignore())
    env["ROOT"] = str(root2)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt2")
    del env["PORTAGE_LOGDIR"]
    bad = subprocess.run(
        [str(emerge_binary), "--quiet-build=y", "dev-libs/schedbaddep"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert bad.returncode == 1
    # The failure block names the `.gz` log (Portage: `Scheduler._failed_pkg_msg`).
    assert ">>> Failed to emerge dev-libs/schedbad-1.0 for" in bad.stdout
    assert "build.log.gz'" in bad.stdout


def test_emerge_pre_cleans_a_dirty_builddir_before_rebuilding(emerge_binary, tmp_path):
    """Backlog #42: Portage `_emerge/EbuildBuild._start_pre_clean` runs the
    `clean` phase before every build, and `dblink.merge()`'s tail runs
    it after a successful merge unless `FEATURES=noclean`. A second
    `emerge -1` in the same `${PORTAGE_BUILDDIR}` must therefore discard
    the stale `.installed` + `${D}` and rebuild, not silently skip
    `install` and merge the old image. `FEATURES=noclean` pins the first
    run's build state; the tampered image then stands in for an
    already-`instprep`ped one (the #38 S4 `-B` symptom)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    # First run: noclean keeps the builddir and its `.installed` marker.
    env["FEATURES"] = "noclean"
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    builddir = tmp_path / "pt/portage/dev-libs/packagepkg-1.0"
    assert (builddir / ".installed").is_file(), "noclean keeps the build state"
    installed = root / "usr/share/packagepkg/hello.txt"
    assert installed.read_text() == "hello from packagepkg\n"
    # Tamper with the staged image: a rebuild must overwrite it, a
    # marker-skipped install would merge this stale content instead.
    (builddir / "image/usr/share/packagepkg/hello.txt").write_text("stale\n")

    # Second run: no noclean -> pre-clean drops the stale image and
    # `.installed`, `install` re-runs for real, and the post-merge clean
    # removes the builddir again.
    env["FEATURES"] = "sandbox"
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/packagepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert installed.read_text() == "hello from packagepkg\n"
    assert not (builddir / ".installed").exists()
    assert not (builddir / "image").exists()


def test_emerge_jobs_with_load_average_still_builds_everything(emerge_binary, tmp_path):
    """`emerge -j4 --load-average <LA>` (Portage `main.py` `type=float`): the
    scheduler holds off on an *additional* build while the 1-minute system
    load exceeds LA, but never blocks the first -- so with a huge LA the
    throttle is a no-op and all three sched packages still build+merge,
    and with a tiny LA the run still completes (serialized, not stalled).
    Also proves `--load-average` / `-l` is now parsed, not reported as an
    unimplemented real option."""
    import shutil

    for la in ("999", "0.01"):
        root = tmp_path / f"root_{la}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"ptmp_{la}")
        result = subprocess.run(
            [str(emerge_binary), "-j4", "--load-average", la, "dev-libs/schedparent"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert result.returncode == 0, result.stderr
        for pkg in ("schedleaf-a-1.0", "schedleaf-b-1.0", "schedparent-1.0"):
            assert (root / f"var/db/pkg/dev-libs/{pkg}/CONTENTS").is_file()


def test_emerge_jobs_keep_going_skips_a_failed_builds_dependents(emerge_binary, tmp_path):
    """`emerge -j2 --keep-going`: a failed build (`schedbad`'s src_install
    dies) drops its transitive dependents (`schedbaddep`) from the merge
    set (Portage `Scheduler._calc_resume_list`), the independent `schedok`
    still merges, and the run exits non-zero listing what failed and what
    was skipped."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    result = subprocess.run(
        [str(emerge_binary), "-j2", "--keep-going", "dev-libs/schedbaddep", "dev-libs/schedok"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 1
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()
    assert not (root / "var/db/pkg/dev-libs/schedbaddep-1.0").exists()
    # Portage's stderr list: the failed build with its log, the dropped dependent bare
    # (backlog #426); the failure block and the drop notice are on stdout.
    assert "(dev-libs/schedbad-1.0:0/0::testrepo, ebuild scheduled for merge to" in result.stderr
    assert "temp/build.log'" in result.stderr
    assert "(dev-libs/schedbaddep-1.0:0/0::testrepo, ebuild scheduled for merge to" in result.stderr
    assert "The following 2 packages have failed to build, install, or execute" in result.stderr
    assert ">>> Failed to emerge dev-libs/schedbad-1.0 for" in result.stdout
    assert "*** Resuming merge..." in result.stdout
    assert "emerge --keep-going: dev-libs/schedbaddep-1.0 for" in result.stdout
    assert "last lines of" not in result.stderr


def test_emerge_atom_upgrade_replaces_the_installed_version(emerge_binary, tmp_path):
    """`emerge <atom>` handles an Upgrade too now: merge the new version,
    then unmerge the replaced same-slot version (Portage
    `dblink.treewalk()`'s merge-then-unmerge). `dev-libs/binpkgrmpkg`'s
    two versions define all five `pkg_*` hooks, each appending
    `<phase>-<PVR>` to a `${ROOT}` log -- so the full Portage interleave is
    checkable end to end."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    # `emerge dev-libs/binpkgrmpkg` resolves the highest version (2.0);
    # pre-seed the 1.0 install by merging its ebuild directly first.
    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/binpkgrmpkg/binpkgrmpkg-1.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").is_dir()

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/binpkgrmpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr

    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-2.0/CONTENTS").is_file()
    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
    assert (root / "usr/share/binpkgrmpkg/payload-2.0.txt").is_file()
    assert not (root / "usr/share/binpkgrmpkg/payload-1.0.txt").exists()
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == (
        "setup-1.0\npreinst-1.0\npostinst-1.0\n"
        "setup-2.0\npreinst-2.0\nprerm-1.0\npostrm-1.0\npostinst-2.0\n"
    )

def test_direct_ebuild_merge_prints_the_portage_listing(emerge_binary, tmp_path):
    """Backlog #403 (S10): a direct `ebuild <file> merge` prints Portage's
    per-file listing on stdout -- the collision line, `>>> Merging`,
    one line per entry, `>>> <cpv> merged.` -- and nothing else new.
    Expected rows come from the S403 oracle Portage capture
    `LLM/evidence/2026-10-18-403/l/l01-ebuild-merge-portage.stdout`
    (argv in `l01-ebuild-merge-portage.argv`: `ebuild …/t348-b-phases-7.ebuild
    merge` on a fresh ROOT); the entry lines are compared as a
    root-normalized multiset because Portage's sibling-subtree order is
    readdir-derived while portuale traverses sorted (matrix.md §"Order").
    `NOCOLOR=yes` pins the plain ` * ` shape (oracle cell l10); the
    default colored shape is covered by the Rust unit test."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["NOCOLOR"] = "yes"

    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/pg403-listpkg/pg403-listpkg-1.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr
    assert (root / "var/db/pkg/dev-libs/pg403-listpkg-1.0").is_dir()

    lines = r.stdout.splitlines()
    assert " * checking 3 files for package collisions" in lines
    assert f">>> Merging dev-libs/pg403-listpkg-1.0 to {root}/" in lines
    assert f">>> dev-libs/pg403-listpkg-1.0 merged." in lines
    merger_idx = lines.index(f">>> Merging dev-libs/pg403-listpkg-1.0 to {root}/")
    merged_idx = lines.index(">>> dev-libs/pg403-listpkg-1.0 merged.")
    entries = sorted(
        line.replace(str(root), "<ROOT>")
        for line in lines[merger_idx + 1 : merged_idx]
    )
    assert entries == [
        ">>> <ROOT>/usr/",
        ">>> <ROOT>/usr/share/",
        ">>> <ROOT>/usr/share/pg403-listpkg/",
        ">>> <ROOT>/usr/share/pg403-listpkg/keep.txt",
        ">>> <ROOT>/usr/share/pg403-listpkg/link -> old.txt",
        ">>> <ROOT>/usr/share/pg403-listpkg/old.txt",
    ]


def test_direct_ebuild_qmerge_replacement_prints_safely_unmerging(
    emerge_binary, tmp_path
):
    """Backlog #403 (S10): `ebuild <file> qmerge` over an installed older
    version prints the replace loop exactly like Portage -- the merge
    entries (`---` kept, `===` identical, `>>>` new), then
    `>>> Safely unmerging …`, one `--- replaced` line per old entry in
    reverse-sorted CONTENTS order, the deferred `<<< dir` removals,
    `>>> Original …`, `>>> <cpv> merged.` -- compared verbatim after root
    normalization (the replace side is order-deterministic on both).
    Expected rows come from the S403 oracle Portage capture
    `LLM/evidence/2026-10-18-403/l/l05-qmerge-portage.stdout`
    (argv in `l05-qmerge-portage.argv`: merge 7, `install` 8, `qmerge` 8).
    `NOCOLOR=yes` pins the plain ` * ` shape (oracle cell l10)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["NOCOLOR"] = "yes"

    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/pg403-listpkg/pg403-listpkg-1.0.ebuild"
    )
    v2 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/pg403-listpkg/pg403-listpkg-2.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr
    r2 = subprocess.run(
        [str(ebuild_link), v2, "install"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert r2.returncode == 0, r2.stderr
    r = subprocess.run(
        [str(ebuild_link), v2, "qmerge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert not (root / "var/db/pkg/dev-libs/pg403-listpkg-1.0").exists()
    assert (root / "usr/share/pg403-listpkg/new.txt").is_file()

    listing = [
        line.replace(str(root), "<ROOT>") for line in r.stdout.splitlines()
    ]
    assert listing == [
        " * checking 4 files for package collisions",
        ">>> Merging dev-libs/pg403-listpkg-2.0 to <ROOT>/",
        "--- <ROOT>/usr/",
        "--- <ROOT>/usr/share/",
        "--- <ROOT>/usr/share/pg403-listpkg/",
        "=== <ROOT>/usr/share/pg403-listpkg/keep.txt",
        ">>> <ROOT>/usr/share/pg403-listpkg/link -> new.txt",
        ">>> <ROOT>/usr/share/pg403-listpkg/new.txt",
        ">>> <ROOT>/usr/share/pg403-listpkg/old.txt",
        ">>> Safely unmerging already-installed instance...",
        "--- replaced obj <ROOT>/usr/share/pg403-listpkg/old.txt",
        "--- replaced sym <ROOT>/usr/share/pg403-listpkg/link",
        "--- replaced obj <ROOT>/usr/share/pg403-listpkg/keep.txt",
        "--- replaced dir <ROOT>/usr/share/pg403-listpkg",
        "--- replaced dir <ROOT>/usr/share",
        "--- replaced dir <ROOT>/usr",
        ">>> Original instance of package unmerged safely.",
        ">>> dev-libs/pg403-listpkg-2.0 merged.",
    ]



def test_emerge_atom_merge_regenerates_the_gnu_info_directory_index(
    emerge_binary, tmp_path
):
    """Portage `post_emerge()`'s info block (`lib/_emerge/post_emerge.py:
    126-130` + `lib/portage/util/_info_files.py::chk_updated_info_files`):
    `emerge dev-libs/dirregenpkg` into a scratch ROOT merges
    `usr/share/info/dirregenpkg.info` (whose `START-INFO-DIR-ENTRY` block
    names `* dirregenpkg:`), and the post-merge step regenerates
    `usr/share/info/dir` with the host `/usr/bin/install-info`, records
    the dir's mtime in `mtimedb["info"]`, and prints the Portage
    `Regenerating...` / `Processed 1 info files.` lines. Skips when the
    host has no `install-info` (Portage silently no-ops there too)."""
    if not Path("/usr/bin/install-info").exists():
        pytest.skip("no /usr/bin/install-info on this host")

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    # INFOPATH reaches the post-merge step through the env.d collation
    # Portage `settings.reload(); settings.regenerate()` derives
    # `${ROOT}/etc/profile.env` from.
    (root / "etc" / "env.d").mkdir(parents=True)
    (root / "etc" / "env.d" / "50-test").write_text('INFOPATH="/usr/share/info"\n')
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/dirregenpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr

    info_dir = root / "usr/share/info"
    assert (info_dir / "dirregenpkg.info").is_file()
    index = (info_dir / "dir").read_text()
    assert "* dirregenpkg: (dirregenpkg)." in index
    assert list(info_dir.glob("dir*.old")) == []
    assert "Regenerating GNU info directory index..." in result.stdout
    assert "Processed 1 info files." in result.stdout

    # The dir-mtime memo: `mtimedb["info"]` maps the absolute inforoot
    # to the directory's mtime, so a later run with no change reports
    # up-to-date instead of regenerating (covered hermetically in
    # `crates/portuale/src/info_files.rs`; here just the persisted shape).
    mtimedb = (root / "var/cache/edb/mtimedb").read_text()
    assert '"info"' in mtimedb
    assert str(info_dir) in mtimedb


def _passwordless_sudo() -> list[str] | None:
    """`["sudo", "-n"]` when the host has passwordless sudo (the
    container test bed's convention; the L3 oracle bed relies on it), or
    `None` -- ownership-preservation assertions need to `chown` to a
    non-root uid, which only root may do."""
    import shutil

    sudo = shutil.which("sudo")
    if sudo is None:
        return None
    probe = subprocess.run([sudo, "-n", "true"], capture_output=True, check=False)
    if probe.returncode != 0:
        return None
    return [sudo, "-n"]


def test_merge_skips_an_identical_file_preserving_ownership(emerge_binary, tmp_path):
    """Portage `dblink._needs_move` (`vartree.py:6363`, bug #722270): a
    re-merge whose destination is already a regular file with the same
    mode and byte-identical content does not move the file at all, so the
    destination's inode and ownership survive; a *different* file is
    replaced and takes the source's own ownership. This is exactly the L3
    ncurses `OWNER 1:1` case: the stage3 image ships `/usr/include/
    curses.h` `1:1`, the rebuilt copy is byte-identical, and Portage keeps
    `1:1` while a blind copy writes `0:0`.

    Runs as root via `sudo -n` because observing the difference needs a
    `chown 1:1` between the two merges; skips when passwordless sudo is
    unavailable."""
    sudo = _passwordless_sudo()
    if sudo is None:
        pytest.skip("passwordless sudo unavailable")

    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env_args = [
        f"PORTAGE_CONFIGROOT={FIXTURES_ROOT}",
        f"ROOT={root}",
        f"PORTAGE_TMPDIR={tmp_path / 'portage-tmpdir'}",
        # Backlog #564: this merge runs under `sudo -n`, which does not
        # work inside the suite's repos.conf-filter user namespace, so it
        # bypasses the filter and runs unfiltered like the suite always did.
        "PMTEST_REPOS_FILTER=off",
        f"PORTAGE_REPOSITORIES={repos_pin_absolute(FIXTURES_ROOT)}",
    ]
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    v1 = str(Path(FIXTURES_ROOT) / "repo/dev-libs/binpkgrmpkg/binpkgrmpkg-1.0.ebuild")

    def merge() -> subprocess.CompletedProcess:
        return subprocess.run(
            [*sudo, "env", *env_args, str(ebuild_link), v1, "merge"],
            capture_output=True,
            text=True,
            check=False,
        )

    try:
        first = merge()
        assert first.returncode == 0, (first.stdout, first.stderr)
        dest = root / "usr/share/binpkgrmpkg/payload-1.0.txt"
        assert dest.is_file()

        # Real installed-1:1 case: make the destination look like a file the
        # image shipped as bin:bin, record its inode, re-merge the identical
        # ebuild.
        swapped = subprocess.run(
            [*sudo, "chown", "1:1", str(dest)], capture_output=True, check=False
        )
        assert swapped.returncode == 0, swapped.stderr
        ino = os.stat(dest).st_ino
        second = merge()
        assert second.returncode == 0, (second.stdout, second.stderr)
        st = os.stat(dest)
        assert (st.st_uid, st.st_gid) == (1, 1), (
            "an identical re-merge must leave the destination's ownership alone"
        )
        assert st.st_ino == ino, "an identical re-merge must not replace the inode"

        # Negative control: content differs -> Portage moves the file, which
        # takes the source's own 0:0 ownership.
        bumped = subprocess.run(
            [*sudo, "sh", "-c", f"printf 'changed\\n' >> '{dest}'"],
            capture_output=True,
            check=False,
        )
        assert bumped.returncode == 0, bumped.stderr
        third = merge()
        assert third.returncode == 0, (third.stdout, third.stderr)
        st = os.stat(dest)
        assert (st.st_uid, st.st_gid) == (0, 0), (
            "a differing file must be replaced, taking the source's ownership"
        )
        assert dest.read_text() == "payload 1.0\n", (
            "a differing destination must be overwritten with the source content"
        )
    finally:
        # The merge ran as root, so both trees it touched are root-owned.
        subprocess.run(
            [*sudo, "rm", "-rf", str(root), str(tmp_path / "portage-tmpdir")],
            capture_output=True,
            check=False,
        )


def test_emerge_unmerge_without_pretend_really_removes_and_deselects(
    emerge_binary, tmp_path
):
    """`emerge -C <atom>` WITHOUT `--pretend` is a real removal now (Portage
    `_emerge/unmerge.py::unmerge`'s own loop): after the `_unmerge_display`
    preview, each selected package's `pkg_prerm` (from its own vdb-saved
    env) runs, its files and vdb entry go, its `pkg_postrm` runs, and it's
    deselected from the world file (Portage
    `WorldSelectedPackagesSet.cleanPackage`). `dev-libs/binpkgrmpkg`'s
    five hooks each append `<phase>-<PVR>` to a `${ROOT}` log."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    # Seed an installed 1.0 via a direct `ebuild <file> merge`, and record
    # it in the world file as a directly-selected package.
    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/binpkgrmpkg/binpkgrmpkg-1.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").is_dir()
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/lib/portage/world").write_text(
        "dev-libs/binpkgrmpkg\ndev-libs/keepme\n"
    )
    (root / "var/lib/binpkgrmpkg.log").write_text("")

    result = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/binpkgrmpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    # The `--pretend`/`--ask`-only header is NOT printed for a real run.
    assert ">>> These are the packages that would be unmerged:" not in result.stdout
    assert ">>> Unmerging (1 of 1) dev-libs/binpkgrmpkg-1.0..." in result.stdout

    # Really gone: vdb entry, payload file.
    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
    assert not (root / "usr/share/binpkgrmpkg/payload-1.0.txt").exists()
    # prerm then postrm ran, from the vdb-saved env.
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == "prerm-1.0\npostrm-1.0\n"
    # Deselected from world; the unrelated atom is untouched.
    assert (root / "var/lib/portage/world").read_text() == "dev-libs/keepme\n"


@pytest.mark.skipif(
    os.geteuid() == 0, reason="the privilege gate only fires for a non-root caller"
)
def test_emerge_and_ebuild_refuse_to_merge_into_a_root_owned_tree(emerge_binary, tmp_path):
    """Portage `actions.py:3964-4012`: an install/uninstall operation into a
    filesystem the caller does not own needs superuser access. Portuale
    checks this up front for `emerge` (merge / -C / --depclean / --prune /
    --deselect / --config) and for `ebuild ... merge|qmerge|unmerge`.
    `--pretend` and the read-only query actions are exempt, and non-root
    ownership of $ROOT (a prefix / staging tree) is still allowed -- every
    other real-merge test in this file relies on that escape hatch."""
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    # /usr reliably exists, is root-owned and not world-writable, so its
    # non-existent child is an unowned target for a non-root caller.
    denied_root = "/usr/portuale-privilege-test-does-not-exist"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = denied_root

    for cmd in (
        [str(emerge_binary), "-C", "dev-libs/anything"],
        [str(emerge_binary), "--depclean"],
        [str(emerge_binary), "dev-libs/newpkg"],
        [
            str(ebuild_link),
            str(Path(FIXTURES_ROOT) / "repo/dev-libs/newpkg/newpkg-1.0.ebuild"),
            "merge",
        ],
    ):
        r = subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)
        assert r.returncode == 1, (cmd, r.stdout, r.stderr)
        assert "superuser access is required" in r.stderr, (cmd, r.stderr)

    # --pretend and --info are exempt (no write, so no privilege needed).
    for cmd in (
        [str(emerge_binary), "--pretend", "dev-libs/newpkg"],
        [str(emerge_binary), "--info"],
    ):
        r = subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)
        assert "superuser access is required" not in r.stderr, (cmd, r.stderr)


def _ask_offer_env(tmp_path, tag):
    """Fixture env for the #246 offer pins: the committed fixture tree
    as config, an unowned ROOT (root-owned `/usr`, so a non-root
    caller is unprivileged -- the same trick as
    `test_emerge_and_ebuild_refuse_to_merge_into_a_root_owned_tree`)."""
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = "/usr/portuale-ask-pretend-test-does-not-exist"
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / f"pt-{tag}")
    return env


@pytest.mark.skipif(
    os.geteuid() == 0, reason="the privilege gate only fires for a non-root caller"
)
def test_emerge_ask_offers_pretend_to_unprivileged_caller_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #246: Portage `_emerge/actions.py:3983-4006` offers a
    non-privileged caller `Would you like to add --pretend to options?`
    when `--ask` is set, instead of refusing outright. `emerge --ask
    --oneshot dev-libs/schedok` with an unowned ROOT must print `This
    action requires superuser access...` and the question, and a `n`
    answer must exit 130 (`128 + SIGINT`) with nothing else printed --
    no `Interrupted.` (that line is the EOF/SIGINT arm's, #240), no
    resolve, and no outright-refusal text on stderr. Host probe
    2026-09-29 (`/usr/sbin/emerge` 3.0.82.2 as uid 1000, secpass 0,
    `printf 'n\\n' | script -qec "emerge --ask --depclean"`, verbatim):
    stdout `This action requires superuser access...` + bold `Would
    you like to add --pretend to options?`, stderr colorized
    `[Yes/No]` (readline's `input()`), rc 130, nothing else."""
    env = _ask_offer_env(tmp_path, "offer-no")
    r = _read_news_pty_run(emerge_binary, env, answers="n\n", flags=["--ask"])
    assert r.returncode == 130, (r.stdout, r.stderr)
    assert "This action requires superuser access..." in r.stdout, (
        r.stdout,
        r.stderr,
    )
    assert "Would you like to add --pretend to options?" in r.stdout, (
        r.stdout,
        r.stderr,
    )
    assert "Interrupted." not in r.stdout, (r.stdout, r.stderr)
    assert "Calculating dependencies" not in r.stdout, (r.stdout, r.stderr)
    assert "superuser access is required" not in r.stderr, (r.stdout, r.stderr)


@pytest.mark.skipif(
    os.geteuid() == 0, reason="the privilege gate only fires for a non-root caller"
)
def test_emerge_ask_pretend_offer_yes_continues_as_pretend_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #246, the "Yes" arm: Portage sets `opts["--pretend"] =
    True`, pops `--ask`, and the run continues as a pretend run
    (`actions.py:4004-4006`). Host probe 2026-09-29 (`printf 'y\\n' |
    script -qec "emerge --ask --depclean"`): after the offer the run
    prints the depclean notice and `Calculating dependencies ...
    done!` with no second prompt. Here a `y` answer must resolve the
    pretend merge list (`dev-libs/schedok-1.0`) with rc 0 and must not
    prompt again (`Would you like to merge these packages?` stays
    absent -- `--ask` is no longer in effect)."""
    env = _ask_offer_env(tmp_path, "offer-yes")
    r = _read_news_pty_run(emerge_binary, env, answers="y\n", flags=["--ask"])
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "Would you like to add --pretend to options?" in r.stdout, (
        r.stdout,
        r.stderr,
    )
    assert "dev-libs/schedok-1.0" in r.stdout, (r.stdout, r.stderr)
    assert "Would you like to merge these packages?" not in r.stdout, (
        r.stdout,
        r.stderr,
    )


def test_emerge_preserved_libs_advisory_and_rebuild_set(emerge_binary, tmp_path):
    """Portage `post_emerge()` + `display_preserved_libs()`
    (`post_emerge.py:141-152`): after `emerge -C` preserves a still-linked
    library, emerge prints `!!! existing preserved libs:` with the
    consumer and tells the user to run `emerge @preserved-rebuild` -- and
    that set really resolves to the consumer. Then unmerging the consumer
    too removes the orphan and the advisory stops
    (`_prune_plib_registry`'s tail, `prune_unused_preserved_libs`)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    fix = Path(FIXTURES_ROOT) / "repo/dev-libs"
    for name in ("libpreservetest", "consumepreservetest"):
        r = subprocess.run(
            [str(ebuild_link), str(fix / name / f"{name}-1.0.ebuild"), "merge"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert r.returncode == 0, r.stderr

    removed = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/libpreservetest"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert removed.returncode == 0, removed.stderr
    assert "!!! existing preserved libs:" in removed.stdout
    assert ">>> package: dev-libs/libpreservetest-1.0" in removed.stdout
    assert "/usr/lib/libpreservetest.so.1" in removed.stdout
    assert (
        "used by /usr/bin/consumepreservetest (dev-libs/consumepreservetest-1.0)"
        in removed.stdout
    )
    assert "Use emerge @preserved-rebuild" in removed.stdout
    # The library survived, preserved on disk.
    assert (root / "usr/lib/libpreservetest.so.1").is_file()

    # @preserved-rebuild expands to the surviving consumer. (These
    # gcc-built fixtures have no repo metadata cache, so the resolver
    # can't build them -- the "dev-libs/consumepreservetest:0" atom in the
    # unsatisfiable message is proof the set expanded. Resolution proper
    # is covered by the contract suite's nestedsetpkg case.)
    rebuild = subprocess.run(
        [str(emerge_binary), "--pretend", "@preserved-rebuild"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert "dev-libs/consumepreservetest" in (rebuild.stdout + rebuild.stderr)

    # Unmerge the consumer too -> the orphaned library is deleted and the
    # advisory no longer fires.
    done = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/consumepreservetest"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert done.returncode == 0, done.stderr
    assert "existing preserved libs" not in done.stdout
    assert not (root / "usr/lib/libpreservetest.so.1").exists()
    assert (
        root / "var/lib/portage/preserved_libs_registry"
    ).read_text().strip() in ("{}", "{\n}")


def test_emerge_two_consecutive_soname_bumps_replace_the_registry_record(emerge_binary, tmp_path):
    """Backlog #178 (S0 oracle: Portage 3.0.82.2,
    `PreservedLibsRegistry.register()` +
    `dblink.treewalk()`'s `register(self.mycpv, slot, counter,
    sorted(preserve_paths))`): two consecutive soname bumps
    (`dev-libs/sonamebumplib` 1.0 -> 2.0 -> 3.0, each dropping the
    previous soname while `dev-libs/consumesonamebump` still links
    `.so.1`) keep one `dev-libs/sonamebumplib:0` record owned by the
    merging package -- after the second bump the owner is
    `dev-libs/sonamebumplib-3.0` with the still-needed `.so.1` path
    list, the unneeded `.so.2` files are gone, and the newest
    package's `CONTENTS` owns the preserved entries (see
    `differential-test-bed/findings/l5.md` "## Group 2")."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    # A real Gentoo ROOT's `/etc/ld.so.conf` lists `/usr/lib64`, so the
    # consumer in that libdir is found; the merge regenerates the file
    # from env.d `LDPATH` itself.
    env_d = root / "etc/env.d"
    env_d.mkdir(parents=True, exist_ok=True)
    (env_d / "99sonamebump").write_text('LDPATH="/usr/lib64"\n')
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    fix = Path(FIXTURES_ROOT) / "repo/dev-libs"
    for name, version in [
        ("sonamebumplib", "1.0"),
        ("consumesonamebump", "1.0"),
        ("sonamebumplib", "2.0"),
        ("sonamebumplib", "3.0"),
    ]:
        r = subprocess.run(
            [str(ebuild_link), str(fix / name / f"{name}-{version}.ebuild"), "merge"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert r.returncode == 0, r.stderr

    counter_3 = (root / "var/db/pkg/dev-libs/sonamebumplib-3.0/COUNTER").read_text().strip()
    registry = json.loads(
        (root / "var/lib/portage/preserved_libs_registry").read_text()
    )
    assert registry == {
        "dev-libs/sonamebumplib:0": [
            "dev-libs/sonamebumplib-3.0",
            counter_3,
            [
                "/usr/lib64/libsonamebump.so.1.0.0",
                "/usr/lib64/libsonamebump.so.1",
            ],
        ]
    }, registry
    # The still-needed `.so.1` pair survives; the unneeded `.so.2` pair
    # was unmerged with the replaced version.
    assert (root / "usr/lib64/libsonamebump.so.1.0.0").is_file()
    assert (root / "usr/lib64/libsonamebump.so.1").is_symlink()
    assert not (root / "usr/lib64/libsonamebump.so.2.0.0").exists()
    assert not (root / "usr/lib64/libsonamebump.so.2").exists()
    contents_3 = (
        root / "var/db/pkg/dev-libs/sonamebumplib-3.0/CONTENTS"
    ).read_text()
    assert "obj /usr/lib64/libsonamebump.so.1.0.0" in contents_3
    assert "sym /usr/lib64/libsonamebump.so.1 " in contents_3
    assert "libsonamebump.so.2" not in contents_3


def test_emerge_resume_replays_the_saved_mergelist(emerge_binary, tmp_path):
    """Portage `_emerge/Scheduler.py::_save_resume_list` + `--resume`: a
    failed `emerge <atoms>` writes the still-unmerged packages to
    `mtimedb["resume"]`; `emerge --resume` replays them in order,
    `emerge --resume --skipfirst` drops the first (the one that failed).
    `dev-libs/schedbad`'s src_install dies; `dev-libs/schedok` is
    independent."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/schedbad", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1
    assert ">>> Failed to emerge dev-libs/schedbad-1.0 for" in r.stdout
    mtimedb = root / "var/cache/edb/mtimedb"
    saved = json.loads(mtimedb.read_text())
    cpvs = [x[2] for x in saved["resume"]["mergelist"]]
    assert cpvs == ["dev-libs/schedbad-1.0", "dev-libs/schedok-1.0"]
    assert saved["resume"]["favorites"] == ["dev-libs/schedbad", "dev-libs/schedok"]

    # --resume --pretend: show the saved list, merge nothing, leave the
    # resume list intact (Portage `_emerge/actions.py`: display + return 0).
    r = subprocess.run(
        [str(emerge_binary), "--resume", "--pretend"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "dev-libs/schedbad-1.0" in r.stdout
    assert "dev-libs/schedok-1.0" in r.stdout
    assert strip_pretend_preamble(r.stdout).startswith("[ebuild")
    assert "merged." not in r.stdout
    assert mtimedb.is_file()
    assert not (root / "var/db/pkg/dev-libs/schedok-1.0").exists()

    # --resume alone: retries schedbad, which fails again; list is re-saved.
    r = subprocess.run(
        [str(emerge_binary), "--resume"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1
    assert mtimedb.is_file()
    assert not (root / "var/db/pkg/dev-libs/schedok-1.0").exists()

    # --resume --skipfirst: drops schedbad, merges schedok, clears the list.
    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    # Backlog #177: the resumed entry re-derives its `::repo` (the saved
    # resume list records only `cat/pkg-ver`) and counts `(1 of 1)`.
    assert f">>> Completed (1 of 1) dev-libs/schedok-1.0::testrepo to {root}" in r.stdout
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()
    # The emptied resume list deletes the `resume` key (Portage
    # `_emerge/Scheduler.py:1804-1806`); the file stays for the
    # steady-state `updates` record it also carries.
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert saved["updates"]


def test_emerge_resume_applies_interactive_packages_like_portage(emerge_binary, tmp_path):
    """Portage `Scheduler.py::_background_mode` / `_get_interactive_tasks`
    (lines 483-519) reads `PROPERTIES=interactive` of every entry of a
    resumed list: the `I` column shows, and `--resume -j2` prints the
    "Sending package output to stdio" notice and runs with `--jobs=1`.
    Expected text captured from Portage 3.0.82.2 on the 421 oracle root
    (`LLM/evidence/2026-10-19-b421/portage.txt`)."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    r = subprocess.run(
        [
            str(emerge_binary),
            "dev-libs/schedbad",
            "dev-libs/schedok",
            "dev-libs/interactivemergepkg",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1
    saved = json.loads((root / "var/cache/edb/mtimedb").read_text())
    assert [x[2] for x in saved["resume"]["mergelist"]] == [
        "dev-libs/schedbad-1.0",
        "dev-libs/schedok-1.0",
        "dev-libs/interactivemergepkg-1.0",
    ]

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--pretend"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert f"[ebuild  N     ] dev-libs/schedbad-1.0 to {root}" in r.stdout
    assert f"[ebuild IN     ] dev-libs/interactivemergepkg-1.0 to {root}" in r.stdout

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst", "-j2"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    # Portage 3.0.82.2 (LLM/evidence/2026-10-19-b421/portage.txt, `resume -j2`):
    # the resolution notice and the banner come before the interactive notice.
    assert (
        "Calculating dependencies ... done!\nDependency resolution took 0.00 s.\n\n"
        "*** Resuming merge...\n"
        ">>> Sending package output to stdio due to interactive package(s):\n\n"
        f"  dev-libs/interactivemergepkg-1.0 for {root}/\n\n"
        ">>> Setting --jobs=1 due to the above interactive package(s)\n"
        ">>> In order to temporarily mask interactive updates, you may\n"
        ">>> specify --accept-properties=-interactive\n"
    ) in r.stdout
    assert "Jobs:" not in r.stdout


def test_emerge_resume_builds_see_the_resolved_build_flags(emerge_binary, tmp_path):
    """`emerge --resume` replays real builds, so resumed entries need the
    same phase env as a fresh `emerge <atom>` build: the run-wide
    compiler/make flags (`MergeOptions::build_env` <-
    `run_wide_phase_env`) and the per-package `package.env` overrides
    (`MergeOptions::package_env_vars`). Before this the resume path set
    neither, so a resumed `src_install` saw `CFLAGS=""` (the per-entry
    resolved `USE` already flowed via `candidate_use_flags_display`).
    `dev-libs/schedbad` fails first so a resume list exists;
    `--resume --skipfirst` then merges `dev-libs/usebuildpkg` (records
    the run-wide flags) and `dev-libs/penvbuildpkg` (records its
    `package.env` values for the keys the process does not carry, and
    the process values where it does -- Portage's `env`-over-`pkg` layer
    order, backlog #101)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["CFLAGS"] = "-O2 -pipe"
    env["MAKEOPTS"] = "-j3"
    # Isolation: no other env-file key may leak in from the ambient
    # environment, or the per-key winner is not what the pin asserts.
    for key in ("CC", "CXX", "AR", "RUSTFLAGS", "ENV_UNSET"):
        env.pop(key, None)

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/schedbad", "dev-libs/usebuildpkg", "dev-libs/penvbuildpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1
    assert ">>> Failed to emerge dev-libs/schedbad-1.0 for" in r.stdout

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert f">>> Completed (1 of 2) dev-libs/usebuildpkg-1.0::testrepo to {root}" in r.stdout
    assert f">>> Completed (2 of 2) dev-libs/penvbuildpkg-1.0::testrepo to {root}" in r.stdout
    assert (root / "usr/share/usebuildpkg/flags").read_text() == (
        "CFLAGS=-O2 -pipe\nMAKEOPTS=-j3\n"
    )
    assert (root / "usr/share/penvbuildpkg/flags").read_text() == (
        "CFLAGS=-O2 -pipe\n"
        "MAKEOPTS=-j3\n"
        "CC=fixture-cc\n"
        "CXX=fixture-cxx\n"
        "AR=fixture-ar\n"
        "RUSTFLAGS=-C target-cpu=fixturepkg\n"
        "ENV_UNSET=PENV_UNSET\n"
    )


def test_emerge_resume_carries_the_oneshot_flag(emerge_binary, tmp_path):
    """Portage `mtimedb["resume"]["myopts"]`: a failed `emerge --oneshot
    <atoms>` records `--oneshot`, so `emerge --resume` replays without
    adding the recovered packages to the world file (before this the
    resume always world-recorded its favorites)."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "dev-libs/schedbad", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1
    saved = json.loads((root / "var/cache/edb/mtimedb").read_text())
    assert saved["resume"]["myopts"] == {"--oneshot": True}

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()
    # --oneshot carried through: schedok is NOT in world.
    assert (root / "var/lib/portage/world").read_text() == ""


def test_emerge_resume_stays_quiet_after_a_quiet_run_like_portage(emerge_binary, tmp_path):
    """Backlog #465 (Portage `_emerge/actions.py::action_build`: the saved
    `myopts` seed a resume and the command line overrides them; oracle
    `LLM/evidence/2026-10-21-r463/` -- host `emerge` 3.0.82.2, a resume list
    carrying `"--quiet": true`): a failed `emerge -q` records `--quiet`, and
    `emerge --resume` replays quietly -- no `Calculating dependencies`, no
    per-phase `>>> Install ... into` lines -- while the `>>> Emerging`,
    `>>> Installing` and `>>> Completed` lines stay. The info-dir notice
    still prints: Portage's resume never re-applies the saved `--quiet` to
    the settings that check reads."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    r = subprocess.run(
        [str(emerge_binary), "-q", "--oneshot", "dev-libs/schedbad", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1
    saved = json.loads((root / "var/cache/edb/mtimedb").read_text())
    assert saved["resume"]["myopts"] == {"--oneshot": True, "--quiet": True}

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Calculating dependencies" not in r.stdout
    assert "*** Resuming merge..." in r.stdout
    assert ">>> Emerging (1 of 1) dev-libs/schedok-1.0" in r.stdout
    assert ">>> Install dev-libs/schedok-1.0 into" not in r.stdout
    assert ">>> Completed (1 of 1) dev-libs/schedok-1.0" in r.stdout


def test_emerge_resume_skipfirst_on_a_one_item_list_matches_portage(emerge_binary, tmp_path):
    """Backlog #464 (+ the no-list case found while probing it; Portage
    `_emerge/actions.py::action_build`; oracle `LLM/evidence/2026-10-21-r463/`
    -- host `emerge` 3.0.82.2 on a one-entry resume list):
    `--resume --skipfirst` empties the list and Portage still re-resolves it.
    A merge run prints `Calculating dependencies`, `*** Resuming merge...`,
    exits 0 and re-saves the EMPTY list; `--pretend` prints the banner, the
    calculation and `emerge: It seems we have nothing to resume...`, leaving
    the saved list alone; `--pretend --quiet` prints only that message. With
    no resume list at all, `--resume` prints the same message on stdout and
    exits 0 (portuale used to exit 1 with an stderr line)."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    mtimedb = root / "var/cache/edb/mtimedb"
    nothing = "emerge: It seems we have nothing to resume..."

    def emerge(*args):
        return subprocess.run(
            [str(emerge_binary), *args],
            capture_output=True, text=True, check=False, env=env,
        )

    r = emerge("--resume")
    assert (r.returncode, r.stdout.strip(), r.stderr) == (0, nothing, "")

    r = emerge("--oneshot", "dev-libs/schedbad")
    assert r.returncode == 1
    assert [x[2] for x in json.loads(mtimedb.read_text())["resume"]["mergelist"]] == [
        "dev-libs/schedbad-1.0"
    ]

    r = emerge("--pretend", "--resume", "--skipfirst")
    assert r.returncode == 0, r.stderr
    assert "These are the packages that would be merged, in order:" in r.stdout
    assert "Calculating dependencies ... done!" in r.stdout
    assert r.stdout.rstrip().endswith(nothing)
    assert len(json.loads(mtimedb.read_text())["resume"]["mergelist"]) == 1

    # #471: the `--quiet` row column is one space narrower, resume or not.
    r = emerge("--pretend", "--quiet", "--resume")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("[ebuild  N    ] dev-libs/schedbad-1.0 to"), r.stdout

    r = emerge("--pretend", "--quiet", "--resume", "--skipfirst")
    assert (r.returncode, r.stdout.strip(), r.stderr) == (0, nothing, "")

    r = emerge("--resume", "--skipfirst")
    assert r.returncode == 0, r.stderr
    assert "Calculating dependencies ... done!" in r.stdout
    assert r.stdout.rstrip().endswith("*** Resuming merge...")
    assert nothing not in r.stdout
    assert json.loads(mtimedb.read_text())["resume"]["mergelist"] == []


def test_emerge_binary_merge_uses_the_entrys_package_env_portage_tmpdir(
    emerge_binary, tmp_path
):
    """Backlog #467 (Portage `_emerge/Binpkg.py::_start`: the build dir is
    `settings["PORTAGE_TMPDIR"]/portage/<cat>/<pf>` after `setcpv`, which
    applies `package.env`; oracle `LLM/evidence/2026-10-21-r463/` -- host
    `emerge` 3.0.82.2 on the f459 binpkg root): a `--usepkgonly` merge whose
    `pkg_postinst` dies keeps its build dir, and names its log, under the
    entry's own `PORTAGE_TMPDIR`, not the run-wide one. The matched
    directory need not exist (Portage creates it; `_check_temp_dir` is an
    `EbuildBuild`-only step). The calling environment carries no
    `PORTAGE_TMPDIR`: it would beat `package.env` on both sides."""
    import shutil

    cfg = tmp_path / "cfg467"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    run_tmp = tmp_path / "run-tmp"
    entry_tmp = tmp_path / "entry-tmp"
    (cfg / "etc/portage/env/penv-tmp467").write_text(f'PORTAGE_TMPDIR="{entry_tmp}"\n')
    with (cfg / "etc/portage/package.env").open("a") as fh:
        fh.write("dev-util/f459-postinstfail penv-tmp467\n")
    with (cfg / "etc/portage/make.conf").open("a") as fh:
        fh.write(f'PORTAGE_TMPDIR="{run_tmp}"\n')
    root = tmp_path / "root467"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env.pop("PORTAGE_TMPDIR", None)

    r = subprocess.run(
        [str(emerge_binary), "-q", "--usepkgonly", "dev-util/f459-postinstfail"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, r.stderr
    log = entry_tmp / "portage/dev-util/f459-postinstfail-1/temp/build.log"
    assert f">>>  '{log}'\n" in r.stdout, r.stdout
    assert log.parent.is_dir()
    assert not (run_tmp / "portage").exists()


def test_emerge_pretend_writes_no_resume_list(emerge_binary, tmp_path):
    """Backlog #179: Portage `_emerge/actions.py` returns from the
    `--pretend` branch (`display(...)`, `return os.EX_OK`) before
    `Scheduler` exists -- and before the `resume_backup` rotation -- so
    a preview never touches `mtimedb["resume"]`. A stale multi-item list
    (one the rotation would also rewrite) must come back byte-identical,
    and a steady-state root must gain no `resume` section.

    The `mtimedb` itself does exist on a steady-state root: Portage
    `run_action` (`_emerge/actions.py:3933-3960`) runs global updates for
    every action except help/info/sync/version -- including `--pretend`
    -- so a fresh root's preview prints the `Performing Global Updates`
    block and records `mtimedb["updates"]` (verified live against
    Portage 3.0.83 on a fixture copy: identical block text and identical
    `updates` key and mtime). Both halves below therefore start from the
    seeded steady-state record."""
    import json
    import shutil

    def _env(root):
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(root / "pt")
        return env

    stale = {
        "resume": {
            "favorites": ["dev-libs/stale-a"],
            "mergelist": [
                ["ebuild", "/", "dev-libs/stale-a-1.0", "merge"],
                ["ebuild", "/", "dev-libs/stale-b-1.0", "merge"],
            ],
            "myopts": {},
        }
    }

    # Steady-state root: the preview resolves and prints, and leaves the
    # seeded record byte-identical with no `resume` section.
    root = tmp_path / "root-bare"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    # fixtures/var/cache is gitignored: drop a leftover mtimedb so the
    # test starts from the seeded record whatever earlier runs left there.
    (root / "var/cache/edb/mtimedb").unlink(missing_ok=True)
    seed_updates_record(root)
    before = (root / "var/cache/edb/mtimedb").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--pretend", "--oneshot", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=_env(root),
    )
    assert r.returncode == 0, r.stderr
    assert "dev-libs/schedok-1.0" in r.stdout
    assert (root / "var/cache/edb/mtimedb").read_bytes() == before
    assert "resume" not in json.loads(
        (root / "var/cache/edb/mtimedb").read_text()
    )

    # Stale list present: byte-identical afterwards (neither a fresh save
    # nor the rotation may run on a preview).
    root = tmp_path / "root-stale"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    # fixtures/var/cache is gitignored: drop a leftover mtimedb so the
    # test starts from no resume list whatever earlier runs left there.
    (root / "var/cache/edb/mtimedb").unlink(missing_ok=True)
    mtimedb = root / "var/cache/edb/mtimedb"
    mtimedb.parent.mkdir(parents=True, exist_ok=True)
    mtimedb.write_text(json.dumps(stale, sort_keys=True))
    seed_updates_record(root)
    before = mtimedb.read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--pretend", "--oneshot", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=_env(root),
    )
    assert r.returncode == 0, r.stderr
    assert mtimedb.read_bytes() == before


def _nothing_to_merge_env(root):
    """Backlog #225 shared harness: the #179 stale-list pattern -- a
    copied fixture `var` tree as ROOT plus a stale two-item resume list
    (one the `resume_backup` rotation would also rewrite), returning the
    env and the mtimedb path with its pre-run bytes."""
    import json
    import shutil

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    # fixtures/var/cache is gitignored: drop a leftover mtimedb so the
    # test starts from no resume list whatever earlier runs left there.
    (root / "var/cache/edb/mtimedb").unlink(missing_ok=True)
    mtimedb = root / "var/cache/edb/mtimedb"
    mtimedb.parent.mkdir(parents=True, exist_ok=True)
    stale = {
        "resume": {
            "favorites": ["dev-libs/stale-a"],
            "mergelist": [
                ["ebuild", "/", "dev-libs/stale-a-1.0", "merge"],
                ["ebuild", "/", "dev-libs/stale-b-1.0", "merge"],
            ],
            "myopts": {},
        }
    }
    mtimedb.write_text(json.dumps(stale, sort_keys=True))
    # Steady-state global-updates record alongside the stale list: the
    # run must leave the file byte-identical, and without the record it
    # would apply the fixture updates here instead (Portage does the
    # same on a fresh root -- verified live on Portage 3.0.83, whose
    # `--pretend` prints the block and records the identical key).
    seed_updates_record(root)
    return env, mtimedb, mtimedb.read_bytes()


def test_emerge_verbose_nothing_to_merge_leaves_the_resume_list_alone(
    emerge_binary, tmp_path
):
    """Backlog #225: Portage `_emerge/actions.py:496-521` (`action_build`)
    -- with a display flag (`--ask`/`--tree`/`--verbose`,
    `actions.py:464-469`) and `mergecount == 0`, Portage prints `Nothing to
    merge; quitting.` on stdout and returns `EX_OK` before the
    `resume_backup` rotation (`:664-672`) and before `Scheduler`, so the
    resume list and its backup stay untouched -- while the merge list and
    `Total:` are shown first (`:485` plus the verbose counters). The
    all-noop plan is `emerge --oneshot -u dev-libs/samepkg` (`samepkg`
    is installed at the only visible version; the `-u` matters -- a bare
    `--oneshot` reinstalls a top-level installed package, Portage's own
    `is_top_level and not selective` bare `R` -- and `--oneshot` keeps
    the selective-deferral arm at bay, `actions.py:514-516`)."""
    root = tmp_path / "root"
    env, mtimedb, before = _nothing_to_merge_env(root)
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "--oneshot", "-u", "dev-libs/samepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge; quitting." in r.stdout
    assert "Nothing to merge" not in r.stderr
    assert r.stdout.index("Total:") < r.stdout.index("Nothing to merge; quitting.")
    assert mtimedb.read_bytes() == before
    assert "resume_backup" not in mtimedb.read_text()


def test_emerge_tree_nothing_to_merge_leaves_the_resume_list_alone(
    emerge_binary, tmp_path
):
    """Backlog #225 (`_emerge/actions.py:496-521`), the `--tree` display
    flag: same early return as the `--verbose` pin -- `Nothing to merge;
    quitting.` on stdout, exit 0, stale two-item resume list
    byte-identical with no `resume_backup` key. Same all-noop plan
    (`--oneshot -u dev-libs/samepkg`; see the `--verbose` pin for why
    both flags are needed)."""
    root = tmp_path / "root"
    env, mtimedb, before = _nothing_to_merge_env(root)
    r = subprocess.run(
        [str(emerge_binary), "--tree", "--oneshot", "-u", "dev-libs/samepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge; quitting." in r.stdout
    assert "Nothing to merge" not in r.stderr
    assert mtimedb.read_bytes() == before
    assert "resume_backup" not in mtimedb.read_text()


def test_emerge_ask_nothing_to_merge_never_prompts(emerge_binary, tmp_path):
    """Backlog #225 (`_emerge/actions.py:496-521`), the `--ask` display
    flag: Portage returns before `UserQuery`, so no prompt is ever shown --
    the `No` answer piped on the pty goes unread. Same assertions as the
    `--verbose`/`--tree` pins, plus `Would you like to merge` absent.
    Same all-noop plan (`--oneshot -u dev-libs/samepkg`)."""
    root = tmp_path / "root"
    env, mtimedb, before = _nothing_to_merge_env(root)
    r = _run_with_ask_pty(
        emerge_binary,
        ["--ask", "--oneshot", "-u", "dev-libs/samepkg"],
        "n\n",
        env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge; quitting." in r.stdout
    assert "Would you like to merge" not in r.stdout
    assert mtimedb.read_bytes() == before
    assert "resume_backup" not in mtimedb.read_text()


def test_emerge_plain_all_noop_plan_still_writes_the_empty_resume_list(
    emerge_binary, tmp_path
):
    """Backlog #225 negative: with no display flag Portage never enters the
    `actions.py:464-469` branch, so `mergecount` stays `None`,
    `Scheduler` runs, and `_save_resume_list` commits the (empty) list
    (#179) -- after the `resume_backup` rotation (`:664-672`), which
    fires here because the stale list holds two items. Same all-noop
    plan (`--oneshot -u dev-libs/samepkg`); no `Nothing to merge`
    anywhere."""
    import json

    root = tmp_path / "root"
    env, mtimedb, _ = _nothing_to_merge_env(root)
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "-u", "dev-libs/samepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    saved = json.loads(mtimedb.read_text())
    assert saved["resume"]["mergelist"] == []
    assert saved["resume"]["favorites"] == ["dev-libs/samepkg"]
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]


def test_emerge_selective_noop_without_oneshot_rotates_and_records(
    emerge_binary, tmp_path
):
    """Backlog #232: Portage's selective-without-`--oneshot` deferral arm
    (`_emerge/actions.py:514-516`) does not return early -- it falls
    through to the `resume_backup` rotation (`:664-672`) and
    `saveNomergeFavorites` (the world-file record), skipping only
    `Scheduler`. The all-noop plan is `emerge --verbose -u
    dev-libs/samepkg` (no `--oneshot`; `samepkg` is installed at the
    only visible version, so `mergecount == 0`): exit 0 with no
    `Nothing to merge` anywhere, the stale two-item list rotated into
    `resume_backup` (and no fresh `resume` section -- no `Scheduler`
    write), and `dev-libs/samepkg` recorded in the world file with the
    Portage `>>> Recording ...` line on stdout."""
    import json

    root = tmp_path / "root"
    env, mtimedb, _ = _nothing_to_merge_env(root)
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "-u", "dev-libs/samepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    assert "Total:" in r.stdout
    assert '>>> Recording dev-libs/samepkg in "world" favorites file...' in r.stdout
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]
    world_lines = (root / "var/lib/portage/world").read_text().splitlines()
    assert "dev-libs/samepkg" in world_lines
    assert "dev-libs/newpkg" in world_lines
    assert "dev-libs/withdeps" in world_lines


def test_emerge_selective_noop_without_oneshot_ask_prompts_for_world(
    emerge_binary, tmp_path
):
    """Backlog #232, the `--ask` half of the deferral arm
    (`_emerge/actions.py:514-516` plus `depgraph.py:11376-11386`): with
    `--ask` Portage asks `Would you like to add these packages to your
    world favorites?` inside `saveNomergeFavorites` instead of the merge
    prompt -- so `Would you like to merge` stays absent while the stale
    list still rotates. Same all-noop plan (`-u dev-libs/samepkg`, no
    `--oneshot`); the `y` answer records the world atom."""
    import json

    root = tmp_path / "root"
    env, mtimedb, _ = _nothing_to_merge_env(root)
    r = _run_with_ask_pty(
        emerge_binary,
        ["--ask", "-u", "dev-libs/samepkg"],
        "y\n",
        env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    assert "Would you like to add these packages to your world favorites?" in r.stdout
    assert "Would you like to merge" not in r.stdout
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]
    assert "dev-libs/samepkg" in (
        (root / "var/lib/portage/world").read_text().splitlines()
    )


def test_emerge_onlydeps_selective_noop_keeps_the_resume_list_alone(
    emerge_binary, tmp_path
):
    """Backlog #232 review (Critical-1): Portage folds `--onlydeps` into the
    gate variable (`_emerge/actions.py:257`: `oneshot = "--oneshot" in
    myopts or "--onlydeps" in myopts`), and the deferral arm tests that
    folded value (`:499`, `:514`). So `-u --onlydeps` on an
    already-installed package is the #225 shape -- `Nothing to merge;
    quitting.` on stdout, exit 0, stale two-item resume list
    byte-identical with no `resume_backup` key -- never the #232
    rotation, and nothing recorded in the world file."""
    root = tmp_path / "root"
    env, mtimedb, before = _nothing_to_merge_env(root)
    world_before = (root / "var/lib/portage/world").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "-u", "--onlydeps", "dev-libs/samepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge; quitting." in r.stdout
    assert "Nothing to merge" not in r.stderr
    assert "Recording" not in r.stdout
    assert mtimedb.read_bytes() == before
    assert "resume_backup" not in mtimedb.read_text()
    assert (root / "var/lib/portage/world").read_bytes() == world_before


def test_emerge_selective_noop_without_oneshot_ask_decline_records_nothing(
    emerge_binary, tmp_path
):
    """Backlog #232 review (Minor-6): the `--ask n`/EOF decline half of
    the deferral arm (`depgraph.py:11376-11386` -- the `No` answer sets
    `skip`, so nothing is recorded, while the run still succeeds). The
    `n` answer shows the world prompt (and never the merge prompt),
    records nothing in the world file, yet still rotates the stale
    two-item list into `resume_backup`, rc 0. Same all-noop plan (`-u
    dev-libs/samepkg`, no `--oneshot`)."""
    import json

    root = tmp_path / "root"
    env, mtimedb, _ = _nothing_to_merge_env(root)
    world_before = (root / "var/lib/portage/world").read_bytes()
    r = _run_with_ask_pty(
        emerge_binary,
        ["--ask", "-u", "dev-libs/samepkg"],
        "n\n",
        env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    assert "Would you like to add these packages to your world favorites?" in r.stdout
    assert "Would you like to merge" not in r.stdout
    assert "Recording" not in r.stdout
    assert (root / "var/lib/portage/world").read_bytes() == world_before
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]


def test_emerge_selective_noop_without_oneshot_buildpkgonly_rotates_without_record(
    emerge_binary, tmp_path
):
    """Backlog #232 review (Minor-6): `--buildpkgonly` defers (it is not
    part of Portage's gate fold at `_emerge/actions.py:257`, so the `:514`
    arm still fires) but records nothing (it is in Portage's
    `saveNomergeFavorites` suppression set, `depgraph.py:11308`). Same
    all-noop plan (`--verbose -u dev-libs/samepkg`, no `--oneshot`):
    exit 0 with no `Nothing to merge` anywhere, the stale two-item list
    rotated into `resume_backup`, and the world file byte-identical with
    no `Recording` line."""
    import json

    root = tmp_path / "root"
    env, mtimedb, _ = _nothing_to_merge_env(root)
    world_before = (root / "var/lib/portage/world").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "-u", "--buildpkgonly", "dev-libs/samepkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    assert "Recording" not in r.stdout
    assert (root / "var/lib/portage/world").read_bytes() == world_before
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]


def _non_candidate_set_configroot(tmp_path, tag, world_candidate):
    """Backlog #232 review (Important-2): a private copy of the fixture
    configroot plus a `@noworldset` file set naming the installed
    `dev-libs/samepkg`. With `world_candidate=False` a `sets.conf`
    flips the `[usersets]` default to `world-candidate = false` --
    Portage's documented override shape (man portage.5 `sets.conf`;
    same-named sections merge across files with later wins, and
    `_sets/__init__.py` marks every file set the multiset builds with
    that flag). Per-test copies only: no committed fixture churn."""
    import shutil

    root = tmp_path / f"configroot{tag}"
    shutil.copytree(Path(FIXTURES_ROOT) / "etc", root / "etc", symlinks=True)
    for entry in Path(FIXTURES_ROOT).iterdir():
        if entry.name != "etc":
            (root / entry.name).symlink_to(entry)
    (root / "etc/portage/sets/noworldset").write_text("dev-libs/samepkg\n")
    if not world_candidate:
        (root / "etc/portage/sets.conf").write_text(
            "[usersets]\nworld-candidate = false\n"
        )
    return root


def _non_candidate_set_env(root, configroot):
    env, mtimedb, before = _nothing_to_merge_env(root)
    env["PORTAGE_CONFIGROOT"] = str(configroot)
    # The private configroot mirrors the fixture repos (symlinked), so
    # the run compares configroot-pathed updates keys: seed those too,
    # or the run applies the fixture updates on this scratch ROOT (as
    # Portage does on a fresh root) instead of leaving the file alone.
    seed_updates_record(root, configroot_updates_dirs(configroot))
    return env, mtimedb, mtimedb.read_bytes()


def test_emerge_non_candidate_set_selective_noop_is_not_deferred(
    emerge_binary, tmp_path
):
    """Backlog #232 review (Important-2): Portage filters sets with
    `world-candidate = false` out of `world_candidates`
    (`_emerge/actions.py:500-512`), and the deferral arm tests the
    filtered list (`:514`). With the default config `-u @noworldset`
    (all members installed) defers -- rotation, world_sets record, no
    message; with `[usersets] world-candidate = false` the same run is
    the #225 shape -- `Nothing to merge; quitting.`, stale two-item
    resume list byte-identical with no `resume_backup` key, world and
    world_sets untouched."""
    import json

    cfg_true = _non_candidate_set_configroot(tmp_path, "wc", True)
    root = tmp_path / "root-wc"
    env, mtimedb, _ = _non_candidate_set_env(root, cfg_true)
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "-u", "@noworldset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    assert '>>> Recording @noworldset in "world_sets" favorites file...' in r.stdout
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]

    cfg_false = _non_candidate_set_configroot(tmp_path, "nwc", False)
    root = tmp_path / "root-nwc"
    env, mtimedb, before = _non_candidate_set_env(root, cfg_false)
    world_before = (root / "var/lib/portage/world").read_bytes()
    sets_before = (root / "var/lib/portage/world_sets").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "-u", "@noworldset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge; quitting." in r.stdout
    assert "Recording" not in r.stdout
    assert mtimedb.read_bytes() == before
    assert "resume_backup" not in mtimedb.read_text()
    assert (root / "var/lib/portage/world").read_bytes() == world_before
    assert (root / "var/lib/portage/world_sets").read_bytes() == sets_before


def test_emerge_non_candidate_set_is_not_recorded_on_the_deferral_arm(
    emerge_binary, tmp_path
):
    """Backlog #232 review (Important-2), the record half on the arm:
    Portage's `saveNomergeFavorites` skips non-candidate sets
    (`depgraph.py:11366`). A mixed run (`-u dev-libs/samepkg
    @noworldset`, all noop) still defers via the plain atom -- rotation
    plus the `samepkg` world record -- but `@noworldset` is never
    recorded in world_sets under `[usersets] world-candidate =
    false`."""
    import json

    cfg = _non_candidate_set_configroot(tmp_path, "mix", False)
    root = tmp_path / "root"
    env, mtimedb, _ = _non_candidate_set_env(root, cfg)
    sets_before = (root / "var/lib/portage/world_sets").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "--verbose", "-u", "dev-libs/samepkg", "@noworldset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Nothing to merge" not in r.stdout + r.stderr
    assert '>>> Recording dev-libs/samepkg in "world" favorites file...' in r.stdout
    assert "@noworldset" not in r.stdout
    assert "dev-libs/samepkg" in (root / "var/lib/portage/world").read_text().splitlines()
    assert (root / "var/lib/portage/world_sets").read_bytes() == sets_before
    saved = json.loads(mtimedb.read_text())
    assert "resume" not in saved
    assert [x[2] for x in saved["resume_backup"]["mergelist"]] == [
        "dev-libs/stale-a-1.0",
        "dev-libs/stale-b-1.0",
    ]


def test_emerge_non_candidate_set_is_not_recorded_on_success_path(
    emerge_binary, tmp_path
):
    """Backlog #232 review (Important-2), the wider standing cut: the
    success path shares the same unfiltered `world_sets` record, so
    `emerge @noworldset` (members already installed) must not record
    `@noworldset` under `[usersets] world-candidate = false` -- no
    `Recording` line, `world_sets` byte-identical, rc 0."""
    import shutil

    cfg = _non_candidate_set_configroot(tmp_path, "succ", False)
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    sets_before = (root / "var/lib/portage/world_sets").read_bytes()
    r = subprocess.run(
        [str(emerge_binary), "@noworldset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "Recording" not in r.stdout
    assert (root / "var/lib/portage/world_sets").read_bytes() == sets_before


def test_emerge_resume_replays_a_binary_entry_with_the_binary_repo(emerge_binary, tmp_path):
    """Backlog #186: Portage `depgraph.py::_loadResumeCommand` re-resolves a
    `["binary", root, cpv, "merge"]` resume item from the bintree, so the
    resumed `(N of M) cpv::repo` line names the *binary's* repository (the
    `Packages` index `REPO` field), never the ebuild repo. Portuale
    re-derived the repo from the ebuild repos, so a resumed binary with no
    ebuild anywhere printed a bare `cpv::`. `dev-libs/binaryonlypkg`
    exists only as a local binpkg whose `Packages` stanza carries no
    `REPO` -- a fresh `-k` merge shows `::__unknown__` (Portage
    `portage.versions._unknown_repo`, the resolver's own fallback), and
    the resumed merge must show the same. The resume list itself arises
    naturally: `dev-libs/schedbad` (source, its `src_install` dies)
    fails first, leaving the untouched binary entry behind."""
    import json
    import shutil

    def _env(root):
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(root / "pt")
        env["PKGDIR"] = str(Path(FIXTURES_ROOT) / "pkgdir")
        return env

    # Fresh binary merge first, on its own root: the `::repo` a resumed
    # entry must equal.
    fresh = tmp_path / "root-fresh"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", fresh / "var", ignore=fixtures_copytree_ignore())
    r = subprocess.run(
        [str(emerge_binary), "-k", "--oneshot", "dev-libs/binaryonlypkg"],
        capture_output=True, text=True, check=False, env=_env(fresh),
    )
    assert r.returncode == 0, r.stderr
    assert (
        f">>> Emerging binary (1 of 1) dev-libs/binaryonlypkg-1.0::__unknown__ for {fresh}"
        in r.stdout
    )

    # A mixed run: schedbad fails, the binary is never attempted, and the
    # saved list records both kinds.
    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    r = subprocess.run(
        [str(emerge_binary), "-k", "--oneshot", "dev-libs/schedbad", "dev-libs/binaryonlypkg"],
        capture_output=True, text=True, check=False, env=_env(root),
    )
    assert r.returncode == 1
    assert ">>> Failed to emerge dev-libs/schedbad-1.0 for" in r.stdout
    saved = json.loads((root / "var/cache/edb/mtimedb").read_text())
    assert [x[2] for x in saved["resume"]["mergelist"]] == [
        "dev-libs/schedbad-1.0",
        "dev-libs/binaryonlypkg-1.0",
    ]
    assert [x[0] for x in saved["resume"]["mergelist"]] == ["ebuild", "binary"]

    # `--resume --skipfirst` drops the failed source entry and replays
    # the binary with the binary's own repository, like the fresh merge.
    r = subprocess.run(
        [str(emerge_binary), "--resume", "--skipfirst"],
        capture_output=True, text=True, check=False, env=_env(root),
    )
    assert r.returncode == 0, r.stderr
    assert (
        f">>> Emerging binary (1 of 1) dev-libs/binaryonlypkg-1.0::__unknown__ for {root}"
        in r.stdout
    )
    assert (
        f">>> Completed (1 of 1) dev-libs/binaryonlypkg-1.0::__unknown__ to {root}"
        in r.stdout
    )
    assert (root / "var/db/pkg/dev-libs/binaryonlypkg-1.0/CONTENTS").is_file()


def test_emerge_elog_echo_prints_a_message_summary(emerge_binary, tmp_path):
    """Portage `elog_process` / `mod_echo` (default-on via `make.globals`
    `PORTAGE_ELOG_SYSTEM`): after the merge, the `elog`/`ewarn` messages an
    ebuild emitted (routed to `${T}/logging/<phase>` by
    `bin/isolated-functions.sh`) are echoed as a
    `* Messages for package <cpv>:` block, filtered by
    `PORTAGE_ELOG_CLASSES` (default `log warn error` -- so `einfo` is
    NOT echoed). `PORTAGE_ELOG_SYSTEM=` disables it."""
    import shutil

    def _emerge(env_extra):
        root = tmp_path / f"root{len(env_extra)}_{sum(len(v) for v in env_extra.values())}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(root / "pt")
        env.update(env_extra)
        return subprocess.run(
            [str(emerge_binary), "dev-libs/elogmsgpkg"],
            capture_output=True, text=True, check=False, env=env,
        )

    r = _emerge({})
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert " * Messages for package dev-libs/elogmsgpkg-1.0 merged to " in out
    assert " * this package needs manual configuration" in out  # elog (LOG)
    assert " * see /usr/share/doc for details" in out            # elog (LOG)
    assert " * a deprecated feature is still enabled" in out      # ewarn (WARN)
    # einfo is INFO-class -> not in the default `log warn error` set.
    assert "purely informational note" not in out

    r = _emerge({"PORTAGE_ELOG_SYSTEM": ""})
    assert r.returncode == 0
    assert "Messages for package" not in r.stdout


@pytest.mark.parametrize("features", ["", "compress-build-logs"])
def test_parallel_failed_build_keeps_its_output_in_the_log(emerge_binary, tmp_path, features):
    """A failed `--jobs` build leaves its phase output in the build log
    under `<logdir>`: `clean` wipes the `${T}/build.log` link, so the log
    path is made after it, not before. Before the fix the output went to a
    plain `${T}/build.log` that the failure report then deleted, leaving an
    empty log (and a 20-byte gzip with `compress-build-logs`)."""
    import gzip
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    env["FEATURES"] = features
    env["PORTAGE_LOGDIR"] = str(root / "var/log/portuale")
    r = subprocess.run(
        [str(emerge_binary), "--jobs=2", "--keep-going", "=dev-libs/p987fail-1.1", "dev-libs/schedbad"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode != 0
    logs = list((root / "var/log/portuale").glob("dev-libs:p987fail-1.1:*"))
    assert len(logs) == 1, logs
    log = logs[0]
    text = (
        gzip.decompress(log.read_bytes()).decode()
        if log.suffix == ".gz"
        else log.read_text()
    )
    assert "p987fail build failure (fixture)" in text


def _build_dir_leftovers(emerge_binary, tmp_path, features, args):
    """Runs `emerge args` on a fresh root and returns the package build
    directories left under `PORTAGE_TMPDIR/portage`, plus the return code."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    env["FEATURES"] = features
    r = subprocess.run(
        [str(emerge_binary), *args], capture_output=True, text=True, check=False, env=env
    )
    base = root / "pt" / "portage"
    left = sorted(
        str(d.relative_to(base)) for d in base.glob("*/*") if d.is_dir()
    ) if base.is_dir() else []
    return r.returncode, left


@pytest.mark.parametrize("jobs", [[], ["--jobs=2"]])
@pytest.mark.parametrize("fail_clean", [False, True])
def test_failed_build_directory_follows_fail_clean(emerge_binary, tmp_path, jobs, fail_clean):
    """A failed build keeps its build directory for inspection, unless
    `FEATURES=fail-clean` asks for it to be removed."""
    rc, left = _build_dir_leftovers(
        emerge_binary,
        tmp_path,
        "fail-clean" if fail_clean else "",
        [*jobs, "=dev-libs/p987fail-1.1"],
    )
    assert rc != 0
    assert left == ([] if fail_clean else ["dev-libs/p987fail-1.1"])


def test_emerge_elog_save_and_save_summary_write_log_files(emerge_binary, tmp_path):
    """Portage `mod_save` / `mod_save_summary` (the latter ON by default via
    `make.globals` `PORTAGE_ELOG_SYSTEM`): after the merge, each package's
    class-filtered elog messages are written to
    `<logdir>/elog/<cat>:<pf>:<stamp>.log` (`save`) and appended to
    `<logdir>/elog/summary.log` (`save_summary`), in Portage
    `_combine_logentries` format. (`mail`/`mail_summary` delivery itself
    is covered by the dedicated tests below -- they are off here so no
    delivery is attempted.)"""
    import re
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    logdir = tmp_path / "logs"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    env["PORTAGE_LOGDIR"] = str(logdir)
    env["PORTAGE_ELOG_SYSTEM"] = "save save_summary:log,warn,error,qa echo"

    r = subprocess.run(
        [str(emerge_binary), "dev-libs/elogmsgpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    # Portage's elog modules print no "written to" line (backlog #427).
    assert "Elog messages for" not in r.stdout
    # Portage `mod_echo._finalize` prints `* Log file: <PORTAGE_LOG_FILE>` under
    # `* Messages for package <cpv>:` when `PORTAGE_LOGDIR` is set (backlog #435).
    build_logs = [
        p
        for p in logdir.iterdir()
        if re.fullmatch(r"dev-libs:elogmsgpkg-1\.0:\d{8}-\d{6}\.log", p.name)
    ]
    assert len(build_logs) == 1
    assert (
        f" * Messages for package dev-libs/elogmsgpkg-1.0 merged to {root}/:\n"
        f" * Log file: {build_logs[0]}\n\n"
        " * this package needs manual configuration\n"
    ) in r.stdout

    elog = logdir / "elog"
    per_pkg = [p for p in elog.iterdir() if re.fullmatch(
        r"dev-libs:elogmsgpkg-1\.0:\d{8}-\d{6}\.log", p.name)]
    assert len(per_pkg) == 1
    # `save` uses the default PORTAGE_ELOG_CLASSES (log warn error).
    assert per_pkg[0].read_text() == (
        "LOG: install\n"
        "this package needs manual configuration\n"
        "see /usr/share/doc for details\n"
        "WARN: postinst\n"
        "a deprecated feature is still enabled\n"
    )

    summary = (elog / "summary.log").read_text()
    assert re.search(
        r">>> Messages generated by process \d+ on \d{8}-\d{6} UTC "
        r"for package dev-libs/elogmsgpkg-1\.0:\n\n", summary)
    assert (
        "LOG: install\n"
        "this package needs manual configuration\n"
        "see /usr/share/doc for details\n"
        "WARN: postinst\n"
        "a deprecated feature is still enabled\n"
    ) in summary


def test_emerge_elog_settings_come_from_make_conf(emerge_binary, tmp_path):
    """The user's `PORTAGE_ELOG_*` choice in `make.conf` is honoured (charter
    property 5; Portage reads them from `settings`): a source merge, a binary
    merge and an unmerge write only what `save` / `PORTAGE_ELOG_CLASSES` ask
    for, and the mail and command settings reach their modules. The calling
    environment carries none of them and still wins when it does."""
    import shutil

    cfg = tmp_path / "cfg-elog"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    sendmail = tmp_path / "sendmail"
    _write_fake_sendmail(sendmail)
    marker = tmp_path / "custom-ran"
    logdir = tmp_path / "logs"
    with (cfg / "etc/portage/make.conf").open("a") as fh:
        fh.write(
            "\nBINPKG_COMPRESS=\"gzip\"\n"
            f'PKGDIR="{tmp_path / "pkgdir"}"\n'
            f'PORTAGE_LOGDIR="{logdir}"\n'
            'PORTAGE_ELOG_SYSTEM="save custom mail"\n'
            'PORTAGE_ELOG_CLASSES="warn"\n'
            f'PORTAGE_ELOG_COMMAND="echo \\${{PACKAGE}} \\${{LOGFILE}} >>{marker}"\n'
            f'PORTAGE_ELOG_MAILURI="admin@example.org {sendmail}"\n'
            'PORTAGE_ELOG_MAILFROM="box@example.org"\n'
            'PORTAGE_ELOG_MAILSUBJECT="subj \\${PACKAGE}"\n'
        )

    def run(name, *args, extra=None, binary=emerge_binary):
        root = tmp_path / name
        if not root.exists():
            shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = {k: v for k, v in os.environ.items() if not k.startswith("PORTAGE_ELOG")}
        env.pop("PORTAGE_LOGDIR", None)
        env["PORTAGE_CONFIGROOT"] = str(cfg)
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
        env.update(extra or {})
        r = subprocess.run(
            [str(binary), *args], capture_output=True, text=True, check=False, env=env
        )
        assert r.returncode == 0, r.stderr
        return r.stdout

    def saved(pf):
        files = list((logdir / "elog").glob(f"dev-libs:{pf}:*.log"))
        texts = [f.read_text() for f in files]
        for f in files:
            f.unlink()
        return texts

    warning = "WARN: postinst\na deprecated feature is still enabled\n"
    for name, args in (
        ("source", ["--buildpkg", "dev-libs/elogmsgpkg"]),
        ("binary", ["--usepkgonly", "dev-libs/elogmsgpkg"]),
    ):
        out = run(name, *args)
        assert "Messages for package" not in out, name
        # `custom` saves the file once more, under the same or a later stamp.
        assert set(saved("elogmsgpkg-1.0")) == {warning}, name
        assert not (logdir / "elog/summary.log").exists(), name

    assert marker.read_text().count("dev-libs/elogmsgpkg-1.0 ") == 2
    mail = Path(f"{sendmail}.args").read_text()
    assert mail.count("-f box@example.org admin@example.org") == 2
    assert "Subject: subj dev-libs/elogmsgpkg-1.0" in Path(f"{sendmail}.body").read_text()

    run("removal", "dev-libs/elogrmpkg")
    saved("elogrmpkg-2.0")
    run("removal", "-C", "dev-libs/elogrmpkg")
    assert not (logdir / "elog/summary.log").exists()

    # The standalone `ebuild <file> merge` path reads the same files.
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    run(
        "standalone",
        str(cfg / "repo/dev-libs/elogmsgpkg/elogmsgpkg-1.0.ebuild"),
        "merge",
        binary=ebuild_link,
    )
    assert set(saved("elogmsgpkg-1.0")) == {warning}
    assert not (logdir / "elog/summary.log").exists()

    out = run("env", "dev-libs/elogmsgpkg", extra={"PORTAGE_ELOG_SYSTEM": "echo"})
    assert "Messages for package dev-libs/elogmsgpkg-1.0" in out
    assert saved("elogmsgpkg-1.0") == []


def _write_fake_sendmail(path):
    """A sendmail stand-in: appends its argv line to `<path>.args` and
    the message bytes to `<path>.body`, so a test can assert both the
    envelope (`-f <from> <recipient>`) and the MIME content."""
    script = (
        "#!/bin/sh\n"
        f'echo "ARGS: $@" >> {path}.args\n'
        f"cat >> {path}.body\n"
    )
    Path(path).write_text(script)
    Path(path).chmod(0o755)


def _mail_env(tmp_path, root, extra=None):
    """Base env for the elog mail tests: fixture config/vdb/distfiles,
    tmp build root, no PORTAGE_LOGDIR (mail writes no files)."""
    import shutil

    if not (root / "var").exists():
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    for k, v in (extra or {}).items():
        env[k] = v
    return env


def test_emerge_elog_mail_sends_via_sendmail_binary(emerge_binary, tmp_path):
    """Portage `mod_mail` (backlog Tier 1): one MIME mail per merged
    package, piped to the sendmail binary named by
    `PORTAGE_ELOG_MAILURI` (`<sendmail> -f <from> <recipient>` on
    argv, message on stdin). Parsed here with Python's own `email`
    package: headers (`To`/`From`/`Subject` with `${PACKAGE}`/
    `${HOST}`/`${ACTION}` substituted, `Date`), one UTF-8 text part
    whose decoded payload is the class-filtered combined log."""
    import email
    import email.policy

    root = tmp_path / "root"
    sendmail = tmp_path / "sendmail"
    _write_fake_sendmail(sendmail)
    env = _mail_env(tmp_path, root, {
        "PORTAGE_ELOG_SYSTEM": "mail",
        "PORTAGE_ELOG_MAILURI": f"root@testhost {sendmail}",
        "PORTAGE_ELOG_MAILFROM": "portage@${HOST}",
        "PORTAGE_ELOG_MAILSUBJECT": "[portage] ${ACTION} ${PACKAGE} on ${HOST}",
    })
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/elogmsgpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    args = (tmp_path / "sendmail.args").read_text()
    assert args.startswith("ARGS: -f portage@"), args
    assert args.rstrip().endswith("root@testhost"), args
    host = args.split("portage@")[1].split()[0]
    msg = email.message_from_bytes(
        (tmp_path / "sendmail.body").read_bytes(), policy=email.policy.default
    )
    assert msg["To"] == "root@testhost"
    assert msg["From"] == f"portage@{host}"
    assert msg["Subject"] == f"[portage] merged dev-libs/elogmsgpkg-1.0 on {host}"
    assert msg["Date"] is not None
    parts = list(msg.iter_parts()) if msg.is_multipart() else [msg]
    assert len(parts) == 1
    assert parts[0].get_content_type() == "text/plain"
    assert parts[0].get_content_charset() == "utf-8"
    assert parts[0].get_content() == (
        "LOG: install\n"
        "this package needs manual configuration\n"
        "see /usr/share/doc for details\n"
        "WARN: postinst\n"
        "a deprecated feature is still enabled\n"
    )


def test_emerge_elog_mail_summary_sends_one_multipart_mail(emerge_binary, tmp_path):
    """Portage `mod_mail_summary` (backlog Tier 1): nothing per package --
    one `multipart/mixed` mail at process exit, subject's `${PACKAGE}`
    the `one package`/`multiple packages` count, body listing every
    package, each package's messages as an attachment. Merging
    `elogmsgpkg` + `elogsecondpkg` must produce exactly one sendmail
    invocation with two attachments."""
    import email
    import email.policy

    root = tmp_path / "root"
    sendmail = tmp_path / "sendmail"
    _write_fake_sendmail(sendmail)
    env = _mail_env(tmp_path, root, {
        "PORTAGE_ELOG_SYSTEM": "mail_summary",
        "PORTAGE_ELOG_MAILURI": f"root@testhost {sendmail}",
        "PORTAGE_ELOG_MAILFROM": "portage@${HOST}",
        "PORTAGE_ELOG_MAILSUBJECT": "[portage] log for ${PACKAGE}",
    })
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/elogmsgpkg", "dev-libs/elogsecondpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    # Exactly one sendmail invocation for the whole run.
    assert (tmp_path / "sendmail.args").read_text().count("ARGS:") == 1
    msg = email.message_from_bytes(
        (tmp_path / "sendmail.body").read_bytes(), policy=email.policy.default
    )
    assert msg.is_multipart()
    assert msg["Subject"] == "[portage] log for multiple packages"
    parts = list(msg.iter_parts())
    assert len(parts) == 3, [p.get_content_type() for p in parts]
    assert "dev-libs/elogmsgpkg-1.0" in parts[0].get_content()
    assert "dev-libs/elogsecondpkg-1.0" in parts[0].get_content()
    assert "this package needs manual configuration" in parts[1].get_content()
    assert "second package reporting in" in parts[2].get_content()


def test_emerge_elog_mail_sends_via_smtp(emerge_binary, tmp_path):
    """Portage `portage.mail.send_mail` over SMTP (backlog Tier 1): EHLO,
    `AUTH LOGIN`, `MAIL`/`RCPT`/`DATA` with the MIME bytes, `QUIT` --
    against an in-test fake server on 127.0.0.1, asserting the envelope
    and that the DATA parses as the package's mail."""
    import email
    import email.policy
    import socket
    import threading

    transcript = []
    data = {}

    def handle(conn):
        f = conn.makefile("rwb")
        def send(line):
            f.write(line + b"\r\n")
            f.flush()
        def recv():
            line = f.readline().decode().rstrip("\r\n")
            transcript.append("C: " + line)
            return line
        send(b"220 fake ESMTP ready")
        assert recv().upper().startswith("EHLO")
        send(b"250-fake greets\r\n250-AUTH LOGIN PLAIN\r\n250 8BITMIME")
        assert recv().upper() == "AUTH LOGIN"
        send(b"334 VXNlcm5hbWU6")
        transcript.append("C: " + f.readline().decode().strip())
        send(b"334 UGFzc3dvcmQ6")
        transcript.append("C: " + f.readline().decode().strip())
        send(b"235 authenticated")
        assert recv().upper().startswith("MAIL FROM:")
        send(b"250 ok")
        assert recv().upper().startswith("RCPT TO:")
        send(b"250 ok")
        assert recv().upper() == "DATA"
        send(b"354 end with a dot")
        body = []
        while True:
            line = f.readline().decode().rstrip("\r\n")
            if line == ".":
                break
            body.append(line)
        data["message"] = "\n".join(body)
        send(b"250 queued")
        assert recv().upper() == "QUIT"
        conn.close()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def serve():
        conn, _ = server.accept()
        try:
            handle(conn)
        finally:
            server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    root = tmp_path / "root"
    env = _mail_env(tmp_path, root, {
        "PORTAGE_ELOG_SYSTEM": "mail",
        "PORTAGE_ELOG_MAILURI": f"victim@example.com user:secret@127.0.0.1:{port}",
        "PORTAGE_ELOG_MAILFROM": "portage@${HOST}",
        "PORTAGE_ELOG_MAILSUBJECT": "[portage] ${ACTION} ${PACKAGE}",
    })
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/elogmsgpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    thread.join(timeout=30)
    assert r.returncode == 0, r.stderr
    assert "An error occurred while trying to send logmail" not in r.stderr
    assert "network error" not in r.stderr
    mail_from = next(l for l in transcript if l.startswith("C: MAIL FROM:"))
    rcpt_to = next(l for l in transcript if l.startswith("C: RCPT TO:"))
    assert "portage@" in mail_from
    assert "victim@example.com" in rcpt_to
    assert any(l == "C: AUTH LOGIN" for l in transcript)
    msg = email.message_from_bytes(data["message"].encode(), policy=email.policy.default)
    assert msg["To"] == "victim@example.com"
    assert msg["Subject"] == "[portage] merged dev-libs/elogmsgpkg-1.0"
    assert "this package needs manual configuration" in msg.get_content()


def test_emerge_elog_mail_smtp_failure_is_a_warning_not_a_failure(emerge_binary, tmp_path):
    """Portage `PortageException` handling: an unreachable SMTP host prints
    Portage's own `!!! A network error occurred ... Sure you configured
    PORTAGE_ELOG_MAILURI correctly?` line but the merge still succeeds
    (delivery of the other modules is unaffected)."""
    import socket

    # A port that nothing listens on (bound then released).
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    root = tmp_path / "root"
    env = _mail_env(tmp_path, root, {
        "PORTAGE_ELOG_SYSTEM": "mail echo",
        "PORTAGE_ELOG_MAILURI": f"root@localhost 127.0.0.1:{port}",
    })
    r = subprocess.run(
        [str(emerge_binary), "dev-libs/elogmsgpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "A network error occurred while trying to send logmail" in r.stderr
    assert "Sure you configured PORTAGE_ELOG_MAILURI correctly?" in r.stderr
    assert "Messages for package dev-libs/elogmsgpkg-1.0" in r.stdout


def test_standalone_ebuild_merge_applies_package_env_build_vars(emerge_binary, tmp_path):
    """Standalone `package.env` (backlog Tier 1): `ebuild <file> merge`
    applies a matching `/etc/portage/package.env` entry's env file to
    the phase env -- no resolved graph entry needed, the entry is
    atom-matched against the ebuild's own md5-cache identity instead
    (the merge path matches the same string off its `GraphEntry`).
    `dev-libs/penvbuildpkg` records its phase flags into the merged
    `/usr/share/${PN}/flags` file: with
    `package.env -> penv-buildflags` they come from the env file, not
    make.conf -- `CFLAGS`/`MAKEOPTS` plus Portage's toolchain selectors
    `CC`/`CXX`/`AR`/`RUSTFLAGS` and the `ENV_UNSET` incremental
    (backlog #95). The `USE=` half needs no separate step (the
    standalone USE display already folds `package_env_use` in)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [
            str(ebuild_link),
            str(Path(FIXTURES_ROOT) / "repo/dev-libs/penvbuildpkg/penvbuildpkg-1.0.ebuild"),
            "merge",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    flags = (root / "usr/share/penvbuildpkg/flags").read_text()
    assert flags == PENVBUILDPKG_FLAGS, flags


def test_standalone_ebuild_package_applies_per_entry_binpkg_compress(
    ebuild_binary, tmp_path
):
    """Standalone `ebuild <file> package` reads `BINPKG_COMPRESS`
    from the package's own settings (Portage `doebuild.py:697` on the
    setcpv'd config -- backlog #147 S3, oracle S0 C2: Portage writes a gzip artefact with run-wide zstd). `dev-libs/penvcmppkg` carries
    the `penv-compress` match (`BINPKG_COMPRESS=gzip`); the run-wide
    value is deliberately left unset (no calling-env
    `BINPKG_COMPRESS`, which would mask the match per #101 on both
    sides -- same rule the `--buildpkgonly` pin documents). The
    artefact stays on the single-instance layout: S3 moves no layout
    (the STOPPED S1 arm owns that question, and Portage's standalone
    `inject` uses the run-wide allocator either way). `FEATURES`
    matching is deliberately not pinned here: no per-package
    `FEATURES` token has a Portage-honored standalone-`package`
    artefact effect (layout is run-wide, signing needs its own
    oracle), so per O9 it is not implemented."""
    pkgdir = tmp_path / "pkgdir"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(tmp_path / "root")
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PKGDIR"] = str(pkgdir)
    env["BINPKG_FORMAT"] = "xpak"
    r = subprocess.run(
        [
            str(ebuild_binary),
            str(
                Path(FIXTURES_ROOT)
                / "repo/dev-libs/penvcmppkg/penvcmppkg-1.0.ebuild"
            ),
            "package",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    artefact = pkgdir / "dev-libs/penvcmppkg-1.0.tbz2"
    assert artefact.is_file()
    assert artefact.read_bytes()[:4] == b"\x1f\x8b\x08\x00", (
        "the package.env BINPKG_COMPRESS=gzip match must reach the "
        "standalone package pipe, not just the run-wide default"
    )


def test_standalone_ebuild_package_env_cc_reaches_the_tc_is_lto_probe(
    emerge_binary, tmp_path
):
    """Backlog #95's live failure shape, hermetically: Portage
    `_grab_pkg_env` accepts `CC` from a package.env env file, so
    `toolchain-funcs.eclass`'s `tc-getCC` yields it and `tc-is-lto`'s
    probe runs it (host capture: `ebuild ... setup` with the host
    `llvm-lto`-shaped env file exports `CC=clang`; pmtest
    `findings/l2.md` "#95 S0"). The old BUILD_VARS filter dropped `CC`,
    `tc-getCC` fell back to gcc, and the probe died on `-flto=thin`
    (`mail-client/thunderbird`). `dev-libs/penvccpkg`'s `pkg_pretend`
    is that probe: it runs `${CC:-gcc}` with `-flto=thin`, dies on
    failure, and records the compiler it used in `${T}/cc`. The env
    file points `CC` at a stub that only accepts that probe shape, so
    rc 0 plus `CC=<stub>` proves the package.env value reached the
    phase."""
    import shutil

    cfg = tmp_path / "cfg"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    stub = tmp_path / "stub-cc"
    stub.write_text(
        "#!/bin/sh\n"
        "# fixture stub compiler: accepts only the tc-is-lto probe shape.\n"
        '[ "$1" = "-flto=thin" ] || exit 1\n'
    )
    stub.chmod(0o755)
    (cfg / "etc" / "portage" / "env" / "penv-cc").write_text(f'CC="{stub}"\n')
    with (cfg / "etc" / "portage" / "package.env").open("a") as fh:
        fh.write("dev-libs/penvccpkg penv-cc\n")

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    portage_tmpdir = tmp_path / "pt"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [
            str(ebuild_link),
            str(cfg / "repo/dev-libs/penvccpkg/penvccpkg-1.0.ebuild"),
            "pretend",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    recorded = (
        portage_tmpdir / "portage" / "dev-libs" / "penvccpkg-1.0" / "temp" / "cc"
    ).read_text()
    assert recorded == f"CC={stub}\n", recorded


def test_emerge_unmerge_processes_prerm_postrm_elog(emerge_binary, tmp_path):
    """Portage `dblink.unmerge()` -> `self._elog_process(phasefilter=("prerm",
    "postrm"))`: the `elog`/`ewarn` a removed package's `pkg_prerm` /
    `pkg_postrm` emit are echoed (`* Messages for package <cpv>:`) and
    written to `<logdir>/elog/summary.log`, exactly like a merge --
    `execute_unmerge` re-scans each removed package's `${T}/logging/`
    via `elog::process_batch` with a prerm/postrm phase filter."""
    import re
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    logdir = tmp_path / "logs"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["PORTAGE_LOGDIR"] = str(logdir)

    # Seed an installed 1.0 via a direct `ebuild <file> merge` (full vdb
    # entry incl. environment.bz2 + <pf>.ebuild, so the removal hooks run).
    v1 = str(Path(FIXTURES_ROOT) / "repo/dev-libs/elogrmpkg/elogrmpkg-1.0.ebuild")
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr

    result = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/elogrmpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert " * Messages for package dev-libs/elogrmpkg-1.0" in out
    assert " * config files in /etc/elogrmpkg are left behind" in out   # ewarn (prerm)
    assert " * run revdep-rebuild after removing this package" in out    # elog (postrm)

    summary = (logdir / "elog" / "summary.log").read_text()
    assert "for package dev-libs/elogrmpkg-1.0:" in summary
    assert re.search(
        r"WARN: prerm\nconfig files in /etc/elogrmpkg are left behind\n"
        r"LOG: postrm\nrun revdep-rebuild after removing this package\n",
        summary,
    )


def test_emerge_upgrade_in_place_processes_the_old_versions_rm_elog(
    emerge_binary, tmp_path
):
    """Portage `dblink.unmerge()` runs `_elog_process(phasefilter=("prerm",
    "postrm"))` for the SUPERSEDED version during an in-place replace too,
    not just under `emerge -C`. `elogrmpkg-1.0`'s `pkg_prerm`/`pkg_postrm`
    emit `ewarn`/`elog`; upgrading it to 2.0 (same SLOT) must echo and
    log those -- `unmerge_replaced_same_slot` now calls `process_batch`
    after the replace loop."""
    import re
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    logdir = tmp_path / "logs"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["PORTAGE_LOGDIR"] = str(logdir)

    # Seed an installed 1.0 (full vdb entry so its rm hooks run on replace).
    v1 = str(Path(FIXTURES_ROOT) / "repo/dev-libs/elogrmpkg/elogrmpkg-1.0.ebuild")
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr

    result = subprocess.run(
        [str(emerge_binary), "dev-libs/elogrmpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert (root / "var/db/pkg/dev-libs/elogrmpkg-2.0/CONTENTS").is_file()
    assert not (root / "var/db/pkg/dev-libs/elogrmpkg-1.0").exists()

    out = result.stdout
    assert " * Messages for package dev-libs/elogrmpkg-1.0" in out
    assert " * config files in /etc/elogrmpkg are left behind" in out   # ewarn (prerm)
    assert " * run revdep-rebuild after removing this package" in out    # elog (postrm)

    summary = (logdir / "elog" / "summary.log").read_text()
    assert "for package dev-libs/elogrmpkg-1.0:" in summary
    assert re.search(
        r"WARN: prerm\nconfig files in /etc/elogrmpkg are left behind\n"
        r"LOG: postrm\nrun revdep-rebuild after removing this package\n",
        summary,
    )


def test_emerge_applies_portage_niceness_and_ionice(emerge_binary, fixture_env):
    """Portage `_emerge/actions.py::apply_priorities` (via `run_action`):
    `PORTAGE_NICENESS` -> `renice -n <n> <pid>`, `PORTAGE_IONICE_COMMAND`
    -> spawned with `${PID}` expanded. A failing renice / ionice prints
    an eerror-style line and the run continues; unset -> nothing."""
    base = [str(emerge_binary), "--pretend", "dev-libs/newpkg"]

    # Baseline: neither var -> no scheduling-policy output at all.
    clean = dict(fixture_env)
    clean.pop("PORTAGE_NICENESS", None)
    clean.pop("PORTAGE_IONICE_COMMAND", None)
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=clean)
    assert r.returncode == 0
    assert "renice" not in r.stderr
    assert "PORTAGE_IONICE_COMMAND" not in r.stderr

    # A non-integer PORTAGE_NICENESS makes `renice` fail -> eerror line,
    # run still proceeds.
    env = dict(clean, PORTAGE_NICENESS="notanumber")
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=env)
    assert r.returncode == 0
    assert "renice command returned" in r.stderr
    assert strip_pretend_preamble(r.stdout).startswith("[ebuild")

    # A failing PORTAGE_IONICE_COMMAND -> its own eerror lines.
    env = dict(clean, PORTAGE_IONICE_COMMAND="false ${PID}")
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=env)
    assert r.returncode == 0
    assert "PORTAGE_IONICE_COMMAND returned" in r.stderr
    assert "make.conf(5)" in r.stderr

    # PORTAGE_IONICE_COMMAND is shlex-split now (Portage `shlex.split`): a
    # quoted argument stays one word rather than splitting on its space.
    env = dict(clean, PORTAGE_IONICE_COMMAND="/bin/sh -c 'exit 7' ${PID}")
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=env)
    assert r.returncode == 0
    assert "PORTAGE_IONICE_COMMAND returned 7" in r.stderr


def test_emerge_applies_portage_scheduling_policy(emerge_binary, fixture_env):
    """`PORTAGE_SCHEDULING_POLICY` -> Portage `os.sched_setscheduler` (Portage
    `_emerge/actions.py::set_scheduling_policy`). `batch` maps to
    `SCHED_BATCH`; an unknown name prints the Portage "Invalid policy" eerror
    pair. Either way the action still proceeds."""
    base = [str(emerge_binary), "--pretend", "dev-libs/newpkg"]
    clean = dict(fixture_env)
    clean.pop("PORTAGE_SCHEDULING_POLICY", None)
    clean.pop("PORTAGE_SCHEDULING_PRIORITY", None)

    r = subprocess.run(base, capture_output=True, text=True, check=False, env=clean)
    assert r.returncode == 0
    assert "PORTAGE_SCHEDULING_POLICY" not in r.stderr

    # A recognized policy: no "Invalid policy", run proceeds. (A stricter
    # environment could still fail the syscall with EPERM -- tolerated;
    # the point is the name was mapped, not rejected.)
    env = dict(clean, PORTAGE_SCHEDULING_POLICY="batch")
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=env)
    assert r.returncode == 0
    assert "Invalid policy" not in r.stderr
    assert strip_pretend_preamble(r.stdout).strip() == f'[ebuild  N     ] dev-libs/newpkg-1.0 to {fixture_env["ROOT"]}'

    # An unknown policy name -> the Portage eerror pair, run still proceeds.
    env = dict(clean, PORTAGE_SCHEDULING_POLICY="turbo")
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=env)
    assert r.returncode == 0
    assert "Invalid policy in PORTAGE_SCHEDULING_POLICY." in r.stderr
    assert "make.conf(5)" in r.stderr
    assert strip_pretend_preamble(r.stdout).strip() == f'[ebuild  N     ] dev-libs/newpkg-1.0 to {fixture_env["ROOT"]}'

    # An out-of-range PORTAGE_SCHEDULING_PRIORITY -> its own eerror pair.
    env = dict(clean, PORTAGE_SCHEDULING_POLICY="batch",
               PORTAGE_SCHEDULING_PRIORITY="999999")
    r = subprocess.run(base, capture_output=True, text=True, check=False, env=env)
    assert r.returncode == 0
    assert "Invalid priority in PORTAGE_SCHEDULING_PRIORITY." in r.stderr


def _run_with_ask_pty(binary, args, answer, env):
    """Run `emerge --ask ...` with a **real pty on stdin**: Portage's gate
    (`actions.py:3920-3926`) rejects a non-tty stdin outright, so a
    `subprocess.run(input=...)` pipe can never reach the prompt loop.
    `answer` is written to the master side once the child is up;
    stdout/stderr stay pipes and are captured."""
    import pty

    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            [str(binary), *args],
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        os.close(slave)
        slave = -1
        if answer:
            os.write(master, answer.encode())
        out, err = proc.communicate(timeout=300)
        return subprocess.CompletedProcess(
            [str(binary), *args], proc.returncode, out, err
        )
    finally:
        if slave != -1:
            os.close(slave)
        os.close(master)


def test_emerge_ask_prompts_before_a_real_merge_and_honours_the_answer(
    emerge_binary, tmp_path
):
    """`emerge --ask <atom>` (Portage `_emerge/actions.py:525`): after the
    merge list, prompt `Would you like to merge these packages? [Yes/No]`.
    A `No` prints `Quitting.` and exits 130 without building; a `Yes` (or
    bare Enter) proceeds. Ignored under `--pretend`."""
    import shutil

    counter = [0]

    def _run(answer, extra):
        counter[0] += 1
        root = tmp_path / f"root{counter[0]}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(root / "pt")
        r = _run_with_ask_pty(emerge_binary, [*extra, "--ask", "dev-libs/schedok"], answer, env)
        return root, r

    root, r = _run("n\n", [])
    assert r.returncode == 130
    assert "Would you like to merge these packages? [Yes/No]" in r.stdout
    assert "Quitting." in r.stdout
    assert not (root / "var/db/pkg/dev-libs/schedok-1.0").exists()

    root, r = _run("\n", [])  # bare Enter == Yes
    assert r.returncode == 0
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()

    # Under --pretend the prompt never appears (nothing executes anyway).
    root, r = _run("", ["--pretend"])
    assert r.returncode == 0
    assert "Would you like to merge" not in r.stdout


def test_emerge_ask_prompts_before_a_real_unmerge(emerge_binary, tmp_path):
    """`emerge -C --ask <atom>`: prompt `Would you like to unmerge these
    packages?`; `No` -> exit 130, package left installed."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(root / "pt")
    subprocess.run(
        [str(emerge_binary), "dev-libs/schedok"],
        input="", capture_output=True, text=True, check=False, env=env,
    )
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()

    r = _run_with_ask_pty(emerge_binary, ["-C", "--ask", "dev-libs/schedok"], "n\n", env)
    assert r.returncode == 130
    assert "Would you like to unmerge these packages? [Yes/No]" in r.stdout
    assert (root / "var/db/pkg/dev-libs/schedok-1.0/CONTENTS").is_file()


def test_emerge_unmerge_with_pretend_still_only_previews(emerge_binary, tmp_path):
    """`emerge -pC <atom>` keeps the old preview-only behaviour: the
    `>>> These are the packages that would be unmerged:` header prints and
    nothing is removed."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/binpkgrmpkg/binpkgrmpkg-1.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r1 = subprocess.run(
        [str(ebuild_link), v1, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r1.returncode == 0, r1.stderr

    result = subprocess.run(
        [str(emerge_binary), "-pC", "dev-libs/binpkgrmpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> These are the packages that would be unmerged:" in result.stdout
    assert ">>> Unmerging (" not in result.stdout
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").is_dir()
    assert (root / "usr/share/binpkgrmpkg/payload-1.0.txt").is_file()


def test_emerge_deselect_without_pretend_rewrites_world_and_world_sets(
    emerge_binary, tmp_path
):
    """`emerge --deselect` WITHOUT `--pretend` is a real write now (Portage action_deselect's `world_set.replace(remaining)`): the matching atoms
    leave var/lib/portage/world and matching @sets leave world_sets, both
    files rewritten sorted with comment lines dropped; `--pretend` still
    only previews."""
    wl = tmp_path / "var" / "lib" / "portage"
    wl.mkdir(parents=True)
    (wl / "world").write_text(
        "# my favorites\ndev-libs/zkeep\ndev-libs/adrop\ndev-libs/slotted:2\n"
    )
    (wl / "world_sets").write_text("@keepset\n@dropset\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(tmp_path)

    # --pretend leaves both files untouched.
    before_world = (wl / "world").read_text()
    before_sets = (wl / "world_sets").read_text()
    p = subprocess.run(
        [str(emerge_binary), "--pretend", "--deselect", "dev-libs/adrop", "@dropset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert p.returncode == 0, p.stderr
    assert '>>> Would remove @dropset from "world_sets" favorites file...' in p.stdout
    assert (wl / "world").read_text() == before_world
    assert (wl / "world_sets").read_text() == before_sets

    # The real thing: rewrites both, sorted, comment dropped.
    r = subprocess.run(
        [str(emerge_binary), "--deselect", "dev-libs/adrop", "@dropset"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert '>>> Removing dev-libs/adrop from "world" favorites file...' in r.stdout
    assert '>>> Removing @dropset from "world_sets" favorites file...' in r.stdout
    assert (wl / "world").read_text() == "dev-libs/slotted:2\ndev-libs/zkeep\n"
    assert (wl / "world_sets").read_text() == "@keepset\n"


def test_emerge_deselect_ask_prompts_before_rewriting_world(emerge_binary, tmp_path):
    """`emerge --deselect --ask` (Portage `action_deselect`): after the
    `>>> Removing ...` lines, prompt `Would you like to remove these
    packages from your world favorites? [Yes/No]`; `n` aborts (exit 130)
    with the world file untouched, empty answer proceeds."""
    wl = tmp_path / "var" / "lib" / "portage"
    wl.mkdir(parents=True)
    (wl / "world").write_text("dev-libs/zkeep\ndev-libs/adrop\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(tmp_path)

    no = _run_with_ask_pty(emerge_binary, ["--ask", "--deselect", "dev-libs/adrop"], "n\n", env)
    assert no.returncode == 130
    assert "Would you like to remove these packages from your world favorites? [Yes/No]" in no.stdout
    assert (wl / "world").read_text() == "dev-libs/zkeep\ndev-libs/adrop\n"

    yes = _run_with_ask_pty(emerge_binary, ["--ask", "--deselect", "dev-libs/adrop"], "\n", env)
    assert yes.returncode == 0, yes.stderr
    assert (wl / "world").read_text() == "dev-libs/zkeep\n"


def _seed_binpkgrmpkg(emerge_binary, root, env, version):
    """Merge dev-libs/binpkgrmpkg-<version> into `root` via a direct
    `ebuild <file> merge` (full vdb entry: CONTENTS, environment.bz2,
    <pf>.ebuild, DEFINED_PHASES) so the removal paths have a real
    installed package to work on."""
    ebuild = str(
        Path(FIXTURES_ROOT)
        / f"repo/dev-libs/binpkgrmpkg/binpkgrmpkg-{version}.ebuild"
    )
    link = root.parent / "ebuild"
    if not link.exists():
        link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr
    assert (root / f"var/db/pkg/dev-libs/binpkgrmpkg-{version}").is_dir()


def test_emerge_depclean_without_pretend_really_removes_orphans(emerge_binary, tmp_path):
    """`emerge --depclean` (no args) WITHOUT `--pretend` really removes
    the cleanlist now (Portage `action_depclean` -> `unmerge(..., "unmerge",
    cleanlist, ordered=True)`). A lone installed `binpkgrmpkg-1.0` that no
    world/@system member needs is an orphan -> removed, its
    prerm/postrm run, and the stats block reads `Number removed:`."""
    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    _seed_binpkgrmpkg(emerge_binary, root, env, "1.0")
    (root / "var/lib/binpkgrmpkg.log").write_text("")

    result = subprocess.run(
        [str(emerge_binary), "--depclean"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert " * Always study the list of packages to be cleaned" in result.stdout
    assert ">>> Calculating removal order..." in result.stdout
    assert ">>> These are the packages that would be unmerged:" not in result.stdout
    assert ">>> Unmerging (1 of 1) dev-libs/binpkgrmpkg-1.0..." in result.stdout
    assert "Number removed:       1" in result.stdout

    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
    assert not (root / "usr/share/binpkgrmpkg/payload-1.0.txt").exists()
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == "prerm-1.0\npostrm-1.0\n"


def test_emerge_prune_without_pretend_really_removes_lower_versions(emerge_binary, tmp_path):
    """`emerge --prune` WITHOUT `--pretend` really removes every installed
    version of a multi-version cp except the highest (Portage
    `action_depclean` `action="prune"` -> `unmerge(...)`). Seed 1.0 + 2.0,
    prune -> 1.0 gone, 2.0 kept."""
    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    # Merge 1.0 for real (full vdb entry so its files/hooks are real), then
    # hand-place a minimal 2.0 vdb entry -- merging 2.0 via `ebuild merge`
    # would same-slot-replace 1.0 (both SLOT=0), leaving nothing to prune.
    _seed_binpkgrmpkg(emerge_binary, root, env, "1.0")
    v2 = root / "var/db/pkg/dev-libs/binpkgrmpkg-2.0"
    v2.mkdir(parents=True)
    (v2 / "CATEGORY").write_text("dev-libs\n")
    (v2 / "SLOT").write_text("0\n")
    (v2 / "CONTENTS").write_text("")
    (root / "var/lib/binpkgrmpkg.log").write_text("")

    result = subprocess.run(
        [str(emerge_binary), "--prune"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Unmerging (1 of 1) dev-libs/binpkgrmpkg-1.0..." in result.stdout

    assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
    assert (root / "var/db/pkg/dev-libs/binpkgrmpkg-2.0").is_dir()
    assert not (root / "usr/share/binpkgrmpkg/payload-1.0.txt").exists()
    assert (root / "var/lib/binpkgrmpkg.log").read_text() == "prerm-1.0\npostrm-1.0\n"


def test_emerge_config_runs_pkg_config_from_the_vdb(emerge_binary, tmp_path):
    """`emerge --config <atom>` (Portage `action_config`): resolve the single
    installed match, print `Configuring pkg...`, run its `pkg_config` from
    the vdb-stored environment.bz2 + <pf>.ebuild. `dev-libs/emergeconfigpkg`'s
    pkg_config writes `${EROOT}/var/lib/emergeconfigpkg.configured`."""
    root = tmp_path / "root"
    (root / "var/lib").mkdir(parents=True)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    ebuild = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/emergeconfigpkg/emergeconfigpkg-1.0.ebuild"
    )
    link = tmp_path / "ebuild"
    link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr
    assert (root / "var/db/pkg/dev-libs/emergeconfigpkg-1.0/environment.bz2").is_file()

    result = subprocess.run(
        [str(emerge_binary), "--config", "dev-libs/emergeconfigpkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "Configuring pkg..." in result.stdout
    assert (root / "var/lib/emergeconfigpkg.configured").read_text() == "configured 1.0\n"

    # `--config --ask`: prompt `Ready to configure <cpv>?` instead of the
    # `Configuring pkg...` line; `n` aborts (exit 130) before pkg_config.
    (root / "var/lib/emergeconfigpkg.configured").unlink()
    no = _run_with_ask_pty(
        emerge_binary, ["--ask", "--config", "dev-libs/emergeconfigpkg"], "n\n", env
    )
    assert no.returncode == 130
    assert "Ready to configure dev-libs/emergeconfigpkg-1.0? [Yes/No]" in no.stdout
    assert "Configuring pkg..." not in no.stdout
    assert not (root / "var/lib/emergeconfigpkg.configured").exists()

    yes = _run_with_ask_pty(
        emerge_binary, ["--ask", "--config", "dev-libs/emergeconfigpkg"], "\n", env
    )
    assert yes.returncode == 0, yes.stderr
    assert (root / "var/lib/emergeconfigpkg.configured").read_text() == "configured 1.0\n"


def test_emerge_config_rejects_multiple_atoms_and_reports_missing(emerge_binary, tmp_path):
    """Portage `action_config`: `len(myfiles) != 1` -> the red one-liner,
    exit 1; a valid atom matching nothing installed -> `No packages
    found.` exit 0."""
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(tmp_path / "root")

    multi = subprocess.run(
        [str(emerge_binary), "--config", "dev-libs/a", "dev-libs/b"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert multi.returncode == 1
    assert "config can only take a single package atom" in multi.stdout

    missing = subprocess.run(
        [str(emerge_binary), "--config", "dev-libs/nonexistent"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert missing.returncode == 0
    assert "No packages found." in missing.stdout


def test_emerge_info_runs_pkg_info_for_an_ebuild_and_a_binary(emerge_binary, tmp_path):
    """Portage `action_info`'s `>>> Attempting to run pkg_info() for '<cpv>'`
    + `doebuild(ebuildpath, "info", ...)` step -- Rust actually runs the
    phase (the deterministic message is contract-tested; the phase's real
    execution is Rust-only, like `--config`). `dev-libs/pkginfopkg`
    (ebuild half) and `dev-libs/binaryinfopkg` (a $PKGDIR-only binary,
    `--usepkg`) both define `pkg_info()` as an `einfo` line, which the
    phase writes to stderr."""
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = FIXTURES_ROOT
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    ebuild = subprocess.run(
        [str(emerge_binary), "--info", "dev-libs/pkginfopkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert ebuild.returncode == 0, ebuild.stderr
    assert (
        ">>> Attempting to run pkg_info() for 'dev-libs/pkginfopkg-1.0'\n"
        in ebuild.stdout
    )
    assert "pkginfopkg 1.0" in ebuild.stderr

    binary = subprocess.run(
        [str(emerge_binary), "--info", "--usepkg", "dev-libs/binaryinfopkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert binary.returncode == 0, binary.stderr
    assert "(non-installed binary) was built with the following:" in binary.stdout
    assert (
        ">>> Attempting to run pkg_info() for 'dev-libs/binaryinfopkg-1.0'\n"
        in binary.stdout
    )
    assert "binaryinfopkg pkg_info 1.0" in binary.stderr


def test_emerge_info_reads_make_conf_directory(emerge_binary, tmp_path):
    """Portage `config.py:404-417` reads `etc/portage/make.conf` with
    `getconfig(..., recursive=True)` and `util/__init__.py:756-776` runs one
    `getconfig` per file of `_recursive_file_list` with a shared expansion
    map. A directory-shaped `make.conf` therefore contributes every file in
    order, and `${USE}` expands across them. A scratch config root keeps the
    host's config out of the capture."""
    cfg = tmp_path / "cfg"
    conf = cfg / "etc" / "portage" / "make.conf"
    conf.mkdir(parents=True)
    (conf / "00-base").write_text('USE="a"\n')
    (conf / "10-b").write_text('USE="${USE} b"\nCFLAGS="-O9 -mkconfdir"\n')
    repo = cfg / "var" / "db" / "repos" / "local"
    (repo / "profiles").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "metadata" / "layout.conf").write_text("masters = \n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(cfg)
    env["PORTAGE_REPOSITORIES"] = (
        f"[DEFAULT]\nmain-repo = local\n\n[local]\nlocation = {repo}\n"
    )
    result = subprocess.run(
        [str(emerge_binary), "--info"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert 'USE="a b"' in result.stdout, result.stdout
    assert 'CFLAGS="-O9 -mkconfdir"' in result.stdout, result.stdout


def test_emerge_config_shell_flag_selects_the_pkg_config_backend(
    emerge_binary, tmp_path
):
    """`emerge --config --shell bash|brush <atom>`: the portuale-only
    `--shell` flag now reaches the `pkg_config` phase too (Portage
    `action_config` -> `doebuild(ebuildpath, "config", ...)`), not just a
    real merge. Both backends run `dev-libs/emergeconfigpkg`'s own
    `pkg_config` and must produce the identical real marker file."""
    ebuild = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/emergeconfigpkg/emergeconfigpkg-1.0.ebuild"
    )
    for shell in ("brush", "bash"):
        root = tmp_path / f"root-{shell}"
        (root / "var/lib").mkdir(parents=True)
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"portage-tmpdir-{shell}")

        bindir = tmp_path / f"bin-{shell}"
        bindir.mkdir()
        link = bindir / "ebuild"
        link.symlink_to(Path(emerge_binary).resolve())
        merged = subprocess.run(
            [str(link), "--shell", shell, ebuild, "merge"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert merged.returncode == 0, (shell, merged.stderr)

        result = subprocess.run(
            [str(emerge_binary), "--config", "--shell", shell, "dev-libs/emergeconfigpkg"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert result.returncode == 0, (shell, result.stderr)
        assert "Configuring pkg..." in result.stdout
        assert (
            root / "var/lib/emergeconfigpkg.configured"
        ).read_text() == "configured 1.0\n"


def test_emerge_unmerge_shell_flag_reaches_prerm_postrm(emerge_binary, tmp_path):
    """`emerge -C --shell bash|brush <atom>`: `--shell` now threads into
    the removal-hook path too (`ebuild_merge::unmerge_one_installed`'s own
    `pkg_prerm`/`pkg_postrm` via `MergeOptions::from_env(shell, ...)`), not
    just a real merge. Both backends run `dev-libs/binpkgrmpkg`'s hooks
    and append the identical `<phase>-<PVR>` lines to the `${ROOT}` log."""
    import shutil

    v1 = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/binpkgrmpkg/binpkgrmpkg-1.0.ebuild"
    )
    for shell in ("brush", "bash"):
        root = tmp_path / f"root-{shell}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"portage-tmpdir-{shell}")

        bindir = tmp_path / f"bin-{shell}"
        bindir.mkdir()
        ebuild_link = bindir / "ebuild"
        ebuild_link.symlink_to(Path(emerge_binary).resolve())
        r1 = subprocess.run(
            [str(ebuild_link), "--shell", shell, v1, "merge"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert r1.returncode == 0, (shell, r1.stderr)
        (root / "var/lib/binpkgrmpkg.log").write_text("")

        result = subprocess.run(
            [str(emerge_binary), "-C", "--shell", shell, "dev-libs/binpkgrmpkg"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert result.returncode == 0, (shell, result.stderr)
        assert not (root / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").exists()
        assert (
            root / "var/lib/binpkgrmpkg.log"
        ).read_text() == "prerm-1.0\npostrm-1.0\n"


def test_emerge_unmerge_backup_quickpkgs_before_removing(emerge_binary, tmp_path):
    """`FEATURES=unmerge-backup` (Portage `dblink._pre_unmerge_backup` ->
    quickpkg): `emerge -C` builds a binpkg of the *installed* package into
    $PKGDIR from its CONTENTS files, THEN removes it. Reuses
    `dev-libs/emergeconfigpkg` (installs
    /usr/share/emergeconfigpkg/emergeconfigpkg.txt)."""
    import tarfile as _tarfile

    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    pkgdir = tmp_path / "pkgdir"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["PKGDIR"] = str(pkgdir)

    ebuild = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/emergeconfigpkg/emergeconfigpkg-1.0.ebuild"
    )
    link = tmp_path / "ebuild"
    link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr
    assert (root / "usr/share/emergeconfigpkg/emergeconfigpkg.txt").is_file()

    env["FEATURES"] = "unmerge-backup"
    result = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/emergeconfigpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Building backup package for dev-libs/emergeconfigpkg-1.0" in result.stdout

    # The backup binpkg exists -- a `.gpkg.tar` by the Portage
    # `make.globals` default (backlog #173; was an xpak `.tbz2`
    # pre-#173) -- holds the installed file, and got a Packages
    # index entry.
    gpkg = pkgdir / "dev-libs/emergeconfigpkg-1.0.gpkg.tar"
    assert gpkg.is_file()
    assert not (pkgdir / "dev-libs/emergeconfigpkg-1.0.tbz2").exists()
    with _tarfile.open(gpkg, "r") as outer:
        names = {Path(n).name for n in outer.getnames()}
        image_member = next(n for n in outer.getnames() if "/image.tar." in f"/{n}")
        with _tarfile.open(
            fileobj=outer.extractfile(image_member), mode="r|*"
        ) as inner:
            # The inner tar is rooted at `image/` (unlike an xpak's
            # `./`), stripped so entries read as installed paths.
            inner_names = [
                m.name.lstrip("./").removeprefix("image/") for m in inner
            ]
    assert "gpkg-1" in names
    assert "usr/share/emergeconfigpkg/emergeconfigpkg.txt" in inner_names
    packages = (pkgdir / "Packages").read_text()
    assert "CPV: dev-libs/emergeconfigpkg-1.0" in packages

    # ...and only then is the package actually gone.
    assert not (root / "var/db/pkg/dev-libs/emergeconfigpkg-1.0").exists()
    assert not (root / "usr/share/emergeconfigpkg/emergeconfigpkg.txt").exists()


def test_emerge_unmerge_backup_multi_instance_uses_the_subdir_layout(
    emerge_binary, tmp_path
):
    """`FEATURES="unmerge-backup binpkg-multi-instance"`: the quickpkg
    backup lands at Portage `_allocate_filename_multi`'s
    `<pkgdir>/<cat>/<pn>/<pf>-<build_id>.gpkg.tar` (Portage `bin/quickpkg` ->
    `bintree.inject` -> `getname(..., allocate_new=True)` -- `.xpak`
    pre-#173, when the xpak shape was still the default; backlog #173),
    not the bare single-instance path. The `Packages` entry carries no
    `BUILD_ID`: `bin/quickpkg` never exports one into the archive, and
    `_pkgindex_entry` (`bintree.py:2289-2313`) copies the archive's keys
    (#342; Portage's own index in pmtest
    `differential-test-bed/scripts/335-unmerge-features.sh`)."""
    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    pkgdir = tmp_path / "pkgdir"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["PKGDIR"] = str(pkgdir)

    ebuild = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/emergeconfigpkg/emergeconfigpkg-1.0.ebuild"
    )
    link = tmp_path / "ebuild"
    link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr

    env["FEATURES"] = "unmerge-backup binpkg-multi-instance"
    result = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/emergeconfigpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr

    gpkg = pkgdir / "dev-libs/emergeconfigpkg/emergeconfigpkg-1.0-1.gpkg.tar"
    assert gpkg.is_file(), sorted(p.name for p in pkgdir.rglob("*"))
    assert not (pkgdir / "dev-libs/emergeconfigpkg-1.0.tbz2").exists()
    with tarfile.open(gpkg, "r") as container:
        assert "gpkg-1" in {Path(n).name for n in container.getnames()}

    packages = (pkgdir / "Packages").read_text()
    assert "CPV: dev-libs/emergeconfigpkg-1.0" in packages
    assert "BUILD_ID" not in packages
    assert "PATH: dev-libs/emergeconfigpkg/emergeconfigpkg-1.0-1.gpkg.tar" in packages


def test_emerge_unmerge_backup_make_conf_binpkg_format_xpak_is_obeyed(
    emerge_binary, tmp_path
):
    """Backlog #173 review: `execute_unmerge`'s `FEATURES=unmerge-backup`
    quickpkg resolves `BINPKG_FORMAT` through the same chain as every
    other `PackageOptions` site (calling env over `make.conf`/profile/
    `make.globals`, Portage `config` precedence) -- a `make.conf` value is
    not ignored for the backup. Hermetically: copy the configroot and
    put `BINPKG_FORMAT="xpak"` in the copy's `make.conf` (no calling-env
    value). The `emerge -C` backup then names the old xpak `.tbz2` (Portage
    `XPAKSTOP` trailer, installed file inside); setting the calling env
    to `gpkg` on top flips that same config back to `.gpkg.tar`, proving
    the env beats `make.conf`. Reuses `dev-libs/emergeconfigpkg`, so no
    md5-cache entry is needed. Backlog #202: the reinstall forces the
    first backup's `Packages` `BUILD_TIME` into the re-merged vdb entry
    before the second `emerge -C`, deterministically reproducing the
    same-second re-merge state (Portage `BUILD_TIME` is epoch seconds) in
    which the old code skipped the second backup with rc 0 -- Portage
    `emerge -C` never consults the index there (its bintree is
    unpopulated), so it always rebuilds."""
    import shutil
    import tarfile as _tarfile

    cfg = tmp_path / "cfg173unmerge"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write('\nBINPKG_FORMAT="xpak"\n')

    root = tmp_path / "root"
    (root / "var/lib/portage").mkdir(parents=True)
    pkgdir = tmp_path / "pkgdir"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["PKGDIR"] = str(pkgdir)
    env.pop("BINPKG_FORMAT", None)

    ebuild = str(
        cfg / "repo/dev-libs/emergeconfigpkg/emergeconfigpkg-1.0.ebuild"
    )
    link = tmp_path / "ebuild"
    link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr
    assert (root / "usr/share/emergeconfigpkg/emergeconfigpkg.txt").is_file()

    env["FEATURES"] = "unmerge-backup"
    result = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/emergeconfigpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert ">>> Building backup package for dev-libs/emergeconfigpkg-1.0" in result.stdout
    tbz2 = pkgdir / "dev-libs/emergeconfigpkg-1.0.tbz2"
    assert tbz2.is_file()
    assert b"XPAKSTOP" in tbz2.read_bytes()[-4096:]
    assert not (pkgdir / "dev-libs/emergeconfigpkg-1.0.gpkg.tar").exists()
    with _tarfile.open(tbz2, "r|*") as tf:
        names = [m.name.lstrip("./") for m in tf]
    assert "usr/share/emergeconfigpkg/emergeconfigpkg.txt" in names
    assert not (root / "var/db/pkg/dev-libs/emergeconfigpkg-1.0").exists()

    # Calling env `gpkg` over the same `make.conf` `xpak`: reinstall,
    # then the backup is a `.gpkg.tar` again.
    env.pop("FEATURES", None)
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr
    # Backlog #202: force the same-second re-merge collision. The first
    # backup's `Packages` stanza still carries the first merge's
    # second-granularity `BUILD_TIME` after the `.tbz2` is unlinked
    # below; copying it into the re-merged vdb entry reproduces exactly
    # the state of two merges landing in the same epoch second, instead
    # of depending on wall-clock timing to hit it.
    stanza_build_time = None
    for block in (pkgdir / "Packages").read_text().split("\n\n"):
        if "CPV: dev-libs/emergeconfigpkg-1.0" not in block.splitlines():
            continue
        for line in block.splitlines():
            if line.startswith("BUILD_TIME:"):
                stanza_build_time = line.split(":", 1)[1].strip()
    assert stanza_build_time, (pkgdir / "Packages").read_text()
    (root / "var/db/pkg/dev-libs/emergeconfigpkg-1.0/BUILD_TIME").write_text(
        stanza_build_time + "\n"
    )
    (pkgdir / "dev-libs/emergeconfigpkg-1.0.tbz2").unlink()
    env["FEATURES"] = "unmerge-backup"
    env["BINPKG_FORMAT"] = "gpkg"
    result = subprocess.run(
        [str(emerge_binary), "-C", "dev-libs/emergeconfigpkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert (pkgdir / "dev-libs/emergeconfigpkg-1.0.gpkg.tar").is_file()
    assert not (pkgdir / "dev-libs/emergeconfigpkg-1.0.tbz2").exists()


def _merge_slotopdepspkg(emerge_binary, root, env):
    ebuild = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/slotopdepspkg/slotopdepspkg-1.0.ebuild"
    )
    link = root.parent / "ebuild"
    if not link.exists():
        link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(link), ebuild, "merge"], capture_output=True, text=True, check=False, env=env
    )
    assert r.returncode == 0, r.stderr


def test_merge_binds_the_slot_operator_in_stored_dep_metadata(emerge_binary, tmp_path):
    """Portage `_post_src_install_write_metadata` ->
    `evaluate_slot_operator_equal_deps`: a merged package records its `:=`
    deps bound to the installed dependency's `<slot>/<sub-slot>=`.
    `dev-libs/slotopdepspkg` RDEPENDs `dev-libs/slotoptarget:=`."""
    root = tmp_path / "root"
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    # dev-libs/slotoptarget installed in slot 2 (SLOT="2" -> sub-slot 2).
    tgt = root / "var/db/pkg/dev-libs/slotoptarget-1.0"
    tgt.mkdir(parents=True)
    (tgt / "CATEGORY").write_text("dev-libs\n")
    (tgt / "SLOT").write_text("2\n")

    _merge_slotopdepspkg(emerge_binary, root, env)
    rdepend = (root / "var/db/pkg/dev-libs/slotopdepspkg-1.0/RDEPEND").read_text().strip()
    assert rdepend == "dev-libs/slotoptarget:2/2="


def test_merge_leaves_an_unresolvable_slot_operator_bare(emerge_binary, tmp_path):
    """Portage `_eval_deps`: a `:=` dep with nothing installed to satisfy it
    is left as-is (`dev-libs/slotoptarget:=`)."""
    root = tmp_path / "root"
    root.mkdir()
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")

    _merge_slotopdepspkg(emerge_binary, root, env)
    rdepend = (root / "var/db/pkg/dev-libs/slotopdepspkg-1.0/RDEPEND").read_text().strip()
    assert rdepend == "dev-libs/slotoptarget:="


def test_ebuild_install_really_fetches_via_the_already_verified_skip_path(
    ebuild_binary, tmp_path
):
    """`dev-libs/verifiedfetchpkg` has a real SRC_URI using the full real
    grammar this slice implements: an arrow-rename and a `test?`
    USE-conditional group. Pre-seeding DISTDIR with a real, correctly-
    digested payload (the same real BLAKE2b-512/SHA-512 values the
    fixture's own checked-in Manifest records) exercises the real
    already-verified skip-fetch path end-to-end through the compiled
    CLI, with no live network access needed at all -- the fixture's own
    `src_install` records the real `A`/`AA` it observed. `A` carries the
    unconditionally-fetched rename; `AA` is unset (Portage `config.environ()`
    pops it for every EAPI >= 4, `config.py:3331-3333`), so the
    conditional group never appears."""
    ebuild_path = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/verifiedfetchpkg/verifiedfetchpkg-1.0.ebuild"
    )
    env = dict(os.environ)
    portage_tmpdir = tmp_path / "portage-tmpdir"
    distdir = tmp_path / "distdir"
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)
    env["DISTDIR"] = str(distdir)
    distdir.mkdir()
    (distdir / "verifiedfetchpkg-1.0.tar.gz").write_bytes(
        b"hello from verifiedfetchpkg\n"
    )

    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr

    marker = (
        portage_tmpdir
        / "portage/dev-libs/verifiedfetchpkg-1.0/temp/fetch-vars.txt"
    )
    assert marker.read_text() == (
        "A=verifiedfetchpkg-1.0.tar.gz\n"
        "AA=\n"
    )


def test_ebuild_install_restrict_fetch_never_downloads_the_plain_uri(
    ebuild_binary, tmp_path
):
    """`dev-libs/fetchrestrictpkg` has `RESTRICT="fetch"` and a plain
    `https://example.invalid/...` SRC_URI. Portage `fetch.py:1167`: a plain
    URI is barred from the fetchable-candidate list under RESTRICT=fetch,
    and the public mirrors too -- so with the distfile ABSENT from
    DISTDIR the install fails, first running the ebuild's own pkg_nofetch
    phase (its `elog` "download it from ..." lines print above the error,
    Portage fetch.py's spawn_nofetch), and crucially never tries to reach
    example.invalid. With the distfile PRESENT (user-placed) and
    Manifest-verified, the install succeeds via the already-verified
    skip path."""
    ebuild_path = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/fetchrestrictpkg/fetchrestrictpkg-1.0.ebuild"
    )
    env = dict(os.environ)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    distdir = tmp_path / "distdir"
    env["DISTDIR"] = str(distdir)
    distdir.mkdir()

    # ABSENT -> fails fast (no network), with the RESTRICT=fetch message.
    absent = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=30,
    )
    assert absent.returncode == 1
    assert "RESTRICT=fetch" in absent.stderr
    assert "example.invalid" not in absent.stderr or "bars downloading" in absent.stderr
    # The ebuild's own pkg_nofetch phase ran and printed its instructions.
    assert "Please download fetchrestrictpkg-1.0.tar.gz from https://example.org/" in (
        absent.stdout + absent.stderr
    )

    # PRESENT + verified -> installs.
    (distdir / "fetchrestrictpkg-1.0.tar.gz").write_bytes(
        b"fetchrestrictpkg fixture distfile\n"
    )
    present = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert present.returncode == 0, present.stderr
    marker = (
        tmp_path
        / "portage-tmpdir/portage/dev-libs/fetchrestrictpkg-1.0/temp/fetch-vars.txt"
    )
    assert marker.read_text() == "A=fetchrestrictpkg-1.0.tar.gz\n"


def test_ebuild_install_really_inherits_a_real_eclass(ebuild_binary, tmp_path):
    """`dev-libs/eclasspkg` really `inherit`s a real (if fixture-only)
    eclass, `pilotcheck.eclass`, via real, unmodified `bin/ebuild.sh`'s
    own `inherit()` function -- previously portuale never populated
    `PORTAGE_ECLASS_LOCATIONS` at all, so this would have `die`d
    immediately with `"pilotcheck.eclass could not be found by
    inherit()"`. Confirmed live against a real system before this fix:
    `sys-fs/fuse`, `app-editors/nano`, and `app-arch/xz-utils` all
    failed here, each on a different real eclass. `src_install` calls a
    real function the eclass defines, proving the eclass's own content
    -- not just its own existence -- is really usable afterward."""
    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/eclasspkg/eclasspkg-1.0.ebuild"
    )
    env = dict(os.environ)
    portage_tmpdir = tmp_path / "portage-tmpdir"
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)

    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    # No spurious "inherited illegally" QA notice: `phase_env_vars`
    # exports `INHERITED` (from the ebuild's md5-cache) so `bin/ebuild.sh`
    # snapshots it into `__INHERITED_QA_CACHE` before a non-`depend`
    # phase re-sources the ebuild -- exactly as Portage does.
    assert "inherited illegally" not in (result.stdout + result.stderr), (
        result.stdout + result.stderr
    )


def test_ebuild_install_does_not_deadlock_on_a_large_eclass_scope(
    ebuild_binary, tmp_path
):
    """Regression test for a real upstream `brush` bug, fixed by the staged
    fix 03 (`fix/function-pipeline-stage-deadlock`, carried in the pin; a
    re-do of the still-open reubeno/brush#1276 -- see
    LLM/what-this-proves.md's eclass section for the full root-cause
    writeup): a shell function used as a non-last pipeline
    stage used to run inline rather than as a background task, so Portage
    `bin/phase-functions.sh`'s own post-phase `__save_ebuild_env |
    __filter_readonly_variables` pipe (both sides real shell functions)
    deadlocked once `__save_ebuild_env`'s own `declare -f` dump exceeded
    the OS pipe buffer (~64KiB on Linux) before `__filter_readonly_
    variables` was even spawned to drain it. `bigfixture.eclass` defines
    ~400 functions specifically to exceed that threshold, the same way
    the real `multilib` eclass family did when this was first found live
    against real `app-arch/xz-utils`/`sys-fs/fuse`. An explicit
    `timeout=` below makes a regression here fail this test outright
    instead of hanging the whole suite."""
    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/bigeclasspkg/bigeclasspkg-1.0.ebuild"
    )
    env = dict(os.environ)
    portage_tmpdir = tmp_path / "portage-tmpdir"
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)

    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr

    marker = (
        portage_tmpdir / "portage/dev-libs/bigeclasspkg-1.0/temp/bigfixture-marker.txt"
    )
    assert marker.read_text() == "hello from bigfixture.eclass\n"


def test_ebuild_shell_bash_and_brush_produce_the_same_real_result(
    ebuild_binary, tmp_path
):
    """`--shell bash|brush` (default `bash`) selects which real shell
    backend executes every phase: a genuine `bash <bin_dir>/ebuild.sh
    <phase>` subprocess (the default -- matching Portage's own
    `_doebuild_spawn()` invocation shape), or the embedded
    `brush_core::Shell` (see `ebuild_phases::ShellBackend`'s own doc
    comment and LLM/what-this-proves.md's eclass section for the full
    writeup, including why the default is `bash`). Both backends run the
    same real `dev-libs/phasepkg` fixture's own `src_install`, so this
    asserts they produce an identical real file, not just a zero exit
    code each."""
    ebuild_path = str(Path(FIXTURES_ROOT) / "repo/dev-libs/phasepkg/phasepkg-1.0.ebuild")
    installed_relative = "portage/dev-libs/phasepkg-1.0/image/usr/share/phasepkg/hello.txt"

    for shell, subdir in [("brush", "brush-run"), ("bash", "bash-run")]:
        env = dict(os.environ)
        portage_tmpdir = tmp_path / subdir
        env["PORTAGE_TMPDIR"] = str(portage_tmpdir)

        result = subprocess.run(
            [str(ebuild_binary), "--shell", shell, ebuild_path, "install"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert result.returncode == 0, (shell, result.stderr)
        assert (portage_tmpdir / installed_relative).read_text() == "hello from phasepkg\n"


def test_ebuild_shell_bash_and_brush_compile_a_quoted_heredoc_ebuild(
    ebuild_binary, tmp_path
):
    """The fourth `declare -f` bug (B1): a `src_compile` whose here-document
    tag is quoted (`<<-'EOF'`, the shape the real `porttest/splitdebug`
    overlay uses) used to serialize its deferred terminator with the
    quotes still on, so the next phase could not `source` the saved
    environment, the ebuild's own `src_compile` was replaced by `default`
    (a no-op), and `install` still exited 0 -- with an empty image. Both
    backends must compile the fixture and produce an identical `image/`
    file set, not merely matching exit codes. Hermetic configroot: the
    host profile enables `splitdebug`, which splits debug info with
    tmpdir-dependent build-id paths, so no two tmpdirs -- Portage's
    included -- can produce identical file sets; the backend parity
    this pins does not depend on it (the fixture config resolves no
    `splitdebug`)."""
    if shutil.which("gcc") is None:
        pytest.skip("no gcc: the quoted-heredoc compile fixture cannot build")

    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/heredocpkg/heredocpkg-1.0.ebuild"
    )
    image_relative = Path("portage/dev-libs/heredocpkg-1.0/image")

    file_sets = {}
    for shell, subdir in [("brush", "brush-run"), ("bash", "bash-run")]:
        env = dict(os.environ)
        portage_tmpdir = tmp_path / subdir
        env["PORTAGE_TMPDIR"] = str(portage_tmpdir)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(tmp_path / "root")
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")

        result = subprocess.run(
            [str(ebuild_binary), "--shell", shell, ebuild_path, "install"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert result.returncode == 0, (shell, result.stdout, result.stderr)

        image = portage_tmpdir / image_relative
        file_sets[shell] = sorted(
            str(path.relative_to(image))
            for path in image.rglob("*")
            if path.is_file()
        )

    assert file_sets["brush"], "the brush run produced an empty image"
    assert file_sets["brush"] == file_sets["bash"], file_sets



    """`--shell=bash`, not just `--shell bash` -- same inline-`=` form
    every real `Kind::Value` ebuild option already accepts (see
    `ebuild.rs`'s own CLI-parsing loop)."""
    ebuild_path = str(Path(FIXTURES_ROOT) / "repo/dev-libs/phasepkg/phasepkg-1.0.ebuild")
    env = dict(os.environ)
    portage_tmpdir = tmp_path / "portage-tmpdir"
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)

    result = subprocess.run(
        [str(ebuild_binary), "--shell=bash", ebuild_path, "install"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr


def test_ebuild_shell_rejects_an_invalid_value(ebuild_binary):
    """A portuale-only flag, not a real `bin/ebuild` option -- so unlike
    every real `Kind::Value` option (which accepts any string, unchecked)
    `--shell` validates its own value against exactly `"bash"`/
    `"brush"`."""
    result = subprocess.run(
        [str(ebuild_binary), "--shell", "zsh", "foo-1.0.ebuild", "pretend"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert result.stderr.strip() == (
        'ebuild: --shell: "zsh" is not "bash" or "brush"'
    )


def test_ebuild_shell_requires_a_value(ebuild_binary):
    result = subprocess.run(
        [str(ebuild_binary), "--shell"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert result.stderr.strip() == "ebuild: option '--shell' requires a value"


def _unshare_usable(*flags: str) -> bool:
    """Whether `unshare <flags> --map-root-user` works here (the same
    check `ebuild_phases::unshare_combo_usable` caches)."""
    try:
        return (
            subprocess.run(
                ["unshare", *flags, "--map-root-user", "--", "true"],
                capture_output=True,
            ).returncode
            == 0
        )
    except FileNotFoundError:
        return False


def _unshare_net_usable() -> bool:
    return _unshare_usable("--net")


def _netsandbox_probe(portage_tmpdir: Path) -> dict[str, str]:
    text = (
        portage_tmpdir
        / "portage/dev-libs/netsandboxpkg-1.0/image/usr/share/netsandboxpkg/netsandbox-probe"
    ).read_text()
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith(("bash:", " ")):
            k, _, v = line.partition("=")
            out.setdefault(k, v)
    return out


# Devices the kernel adds to every new network namespace when the tunnel
# modules are loaded; they are down and reach nothing.
_KERNEL_FALLBACK_IFACES = {
    "tunl0", "gre0", "gretap0", "erspan0", "ip_vti0", "ip6_vti0", "sit0",
    "ip6tnl0", "ip6gre0",
}


def test_ebuild_network_sandbox_gives_src_phases_a_fresh_network_namespace(
    ebuild_binary, tmp_path
):
    """FEATURES=network-sandbox (SCOPE_BACKLOG Part 2.D): the six real
    `src_*` phases run inside a fresh network namespace via
    `unshare --net --map-root-user` (Portage's own
    `unshare(CLONE_NEWNET)`). `dev-libs/netsandboxpkg`'s src_compile
    records `readlink /proc/self/ns/net`, its visible interfaces (from
    the per-netns `/proc/net/dev`), and an outbound-connect result. Run
    twice -- with and without the feature -- and compare: the feature
    must put the phase in a *different* netns whose only interfaces are
    `lo` and the kernel's fallback tunnel devices and where a non-loopback connect is unreachable."""
    if not _unshare_net_usable():
        pytest.skip("unprivileged network-namespace unshare unavailable here")

    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/netsandboxpkg/netsandboxpkg-1.0.ebuild"
    )

    base_env = dict(os.environ)
    base_env["ROOT"] = str(tmp_path / "root")

    plain_env = dict(base_env)
    # Negations, not `""`: `FEATURES` folds incrementally over the
    # resolved config on both package managers (Portage `config.py`), so
    # an empty value never switches a host-`make.globals` token off.
    # Backlog #349 S4 reads the resolved list on the direct path too.
    plain_env["FEATURES"] = (
        "-network-sandbox -sandbox -usersandbox -userpriv "
        "-ipc-sandbox -mount-sandbox -pid-sandbox"
    )
    plain_env["PORTAGE_TMPDIR"] = str(tmp_path / "plain")
    plain = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        env=plain_env,
    )
    assert plain.returncode == 0, plain.stderr
    plain_probe = _netsandbox_probe(tmp_path / "plain")

    sb_env = dict(base_env)
    sb_env["FEATURES"] = "network-sandbox"
    sb_env["PORTAGE_TMPDIR"] = str(tmp_path / "sandboxed")
    sandboxed = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        env=sb_env,
    )
    assert sandboxed.returncode == 0, sandboxed.stderr
    sb_probe = _netsandbox_probe(tmp_path / "sandboxed")

    # The sandboxed src_compile ran in its own network namespace...
    assert sb_probe["netns"] != plain_probe["netns"], (plain_probe, sb_probe)
    # ...with only loopback, plus the fallback tunnel devices the kernel
    # creates by itself in every new namespace (down, unconnected)...
    assert "lo" in sb_probe["ifaces"].split(), sb_probe
    assert set(sb_probe["ifaces"].split()) <= {"lo"} | _KERNEL_FALLBACK_IFACES, sb_probe
    # ...and no route off it.
    assert "Network is unreachable" in sb_probe["connect"], sb_probe


def test_ebuild_without_network_sandbox_shares_the_host_network_namespace(
    ebuild_binary, tmp_path
):
    """Regression guard: with no FEATURES=network-sandbox, src_compile
    runs in the host network namespace exactly as before -- same netns as
    the portuale process, more than just `lo` visible (unless the host
    itself only has `lo`, hence the tolerant interface check).

    The negation (not `FEATURES=""`) is what disables a config token:
    `FEATURES` folds incrementally over the resolved config on both
    package managers (Portage `config.py`), so an empty value never
    switches a host-`make.globals` token off. Backlog #349 S4 reads the
    resolved list on the direct path too, hence the explicit form."""
    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/netsandboxpkg/netsandboxpkg-1.0.ebuild"
    )
    env = dict(os.environ)
    env["FEATURES"] = (
        "-network-sandbox -sandbox -usersandbox -userpriv "
        "-ipc-sandbox -mount-sandbox -pid-sandbox"
    )
    env["ROOT"] = str(tmp_path / "root")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    probe = _netsandbox_probe(tmp_path / "pt")
    assert probe["netns"] == os.readlink("/proc/self/ns/net")


@pytest.mark.parametrize(
    "feature, unshare_flag, probe_key",
    [
        ("ipc-sandbox", "--ipc", "ipcns"),
        ("mount-sandbox", "--mount", "mntns"),
        ("pid-sandbox", "--pid", "pidns"),
    ],
)
def test_ebuild_sandbox_features_each_unshare_their_own_namespace(
    ebuild_binary, tmp_path, feature, unshare_flag, probe_key
):
    """FEATURES=ipc-sandbox / mount-sandbox / pid-sandbox (SCOPE_BACKLOG
    Part 2.D): each puts the src_* phases in its own namespace via the
    matching `unshare(1)` flag (Portage _doebuild_spawn's
    unshare_{ipc,mount,pid}). `dev-libs/netsandboxpkg` records
    `readlink /proc/self/ns/{ipc,mnt,pid}`; with the feature on that id
    must differ from the portuale process's own."""
    if not _unshare_usable(unshare_flag):
        pytest.skip(f"unshare {unshare_flag} unavailable here")

    ebuild_path = str(
        Path(FIXTURES_ROOT) / "repo/dev-libs/netsandboxpkg/netsandboxpkg-1.0.ebuild"
    )
    env = dict(os.environ)
    env["FEATURES"] = feature
    env["ROOT"] = str(tmp_path / "root")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    probe = _netsandbox_probe(tmp_path / "pt")

    host_ns = os.readlink(f"/proc/self/ns/{probe_key[:-2]}")
    assert probe[probe_key] != host_ns, probe
    if feature == "pid-sandbox":
        # A fresh PID namespace hides every host process.
        assert int(probe["procs"]) < 20, probe


_FSSANDBOX_EBUILD = "repo/dev-libs/fssandboxpkg/fssandboxpkg-1.0.ebuild"
_FSSANDBOX_SANDBOX_LOG = (
    "portage/dev-libs/fssandboxpkg-1.0/temp/sandbox.log"
)
_FSSANDBOX_IMAGE_FILE = (
    "portage/dev-libs/fssandboxpkg-1.0/image/usr/share/fssandboxpkg/hello.txt"
)


def test_ebuild_sandbox_denies_and_fails_on_a_write_outside_the_build_tree(
    ebuild_binary, tmp_path
):
    """FEATURES=sandbox (SCOPE_BACKLOG Part 2.D): the six real src_* phases
    run wrapped in the sys-apps/sandbox binary (Portage's own
    spawn_sandbox). `dev-libs/fssandboxpkg`'s src_install writes a legit
    file into ${D} and also tries to write /var/lib/portage-portuale-sandbox-
    probe; with the feature on, `sandbox` denies the stray write, records
    it in ${T}/sandbox.log, and exits non-zero -- so `ebuild install`
    fails."""
    if not os.access("/usr/bin/sandbox", os.X_OK):
        pytest.skip("/usr/bin/sandbox not installed")

    env = dict(os.environ)
    env["FEATURES"] = "sandbox"
    env["ROOT"] = str(tmp_path / "root")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    result = subprocess.run(
        [str(ebuild_binary), str(Path(FIXTURES_ROOT) / _FSSANDBOX_EBUILD), "install"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert "ACCESS DENIED" in result.stdout
    log = tmp_path / "pt" / _FSSANDBOX_SANDBOX_LOG
    assert log.is_file() and log.stat().st_size > 0
    assert "/var/lib/portage-portuale-sandbox-probe" in log.read_text()


def test_ebuild_without_sandbox_tolerates_the_same_stray_write(
    ebuild_binary, tmp_path
):
    """Regression guard: with no FEATURES=sandbox, the stray
    /var/lib write just fails with EACCES (it is not fatal on its own),
    the legit file still lands in ${D}, and `ebuild install` exits 0 --
    exactly as before this slice. No sandbox.log is written.

    The negation (not `FEATURES=""`) is what disables a config token:
    `FEATURES` folds incrementally over the resolved config on both
    package managers (Portage `config.py`), so an empty value never
    switches a host-`make.globals` token off. Backlog #349 S4 reads the
    resolved list on the direct path too, hence the explicit form."""
    env = dict(os.environ)
    env["FEATURES"] = (
        "-network-sandbox -sandbox -usersandbox -userpriv "
        "-ipc-sandbox -mount-sandbox -pid-sandbox"
    )
    env["ROOT"] = str(tmp_path / "root")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    result = subprocess.run(
        [str(ebuild_binary), str(Path(FIXTURES_ROOT) / _FSSANDBOX_EBUILD), "install"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "pt" / _FSSANDBOX_IMAGE_FILE).read_text().strip() == (
        "hello from fssandboxpkg"
    )
    log = tmp_path / "pt" / _FSSANDBOX_SANDBOX_LOG
    assert not log.exists() or log.stat().st_size == 0


def test_output_into_a_closed_pipe_is_a_quiet_141_not_an_abort(
    emerge_binary, fixture_env
):
    """portuale #323: the Rust runtime ignores SIGPIPE, so `portuale ... |
    head` used to panic on the next write and, with `panic = "abort"`, die
    `Aborted (core dumped)` (rc 134) even after the work was done. Now the
    one panic that means "stdout is gone" exits 141 (what a SIGPIPE death
    shows a shell) with nothing on stderr."""
    env = dict(fixture_env)
    proc = subprocess.Popen(
        [str(emerge_binary), "--list-sets"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
    )
    proc.stdout.close()  # the reader goes away before the first write
    err = proc.stderr.read().decode()
    rc = proc.wait()
    proc.stderr.close()
    assert "panicked" not in err and "core dumped" not in err, err
    assert rc in (0, 141), (rc, err)


# Backlog #349 S4 (`ebuild` reads its configuration): hermetic
# per-test configroots plus env-dump pins. Oracle: Portage 3.0.82.2
# captures -- `LLM/evidence/2026-10-15-346-s0/e/` (S0 cells e01-e08)
# for the make.conf shapes below, and
# `LLM/evidence/2026-10-17-346-exec/s4-oracle/` (fresh host-`ebuild`
# captures of the exact `with_globals` setups) for the resolved
# `FEATURES` lists. Nothing below comes from portuale's own output.

_S4_FEATURES_BASE = "-sandbox -usersandbox -userpriv -network-sandbox"

# Portage 3.0.82.2, `s4-oracle/g-setup-portage.stagelog`: the resolved
# `FEATURES` with the host `make.globals` copy plus `test` from
# `make.conf`. Host-`make.globals`-dependent by the settled design
# (portuale reads it configroot-relative, Portage from its install
# path): if the host file changes, re-capture.
_S4_FEATURES_WITH_TEST = (
    "assume-digests binpkg-docompress binpkg-dostrip binpkg-logs "
    "binpkg-multi-instance buildpkg-live compress-index "
    "config-protect-if-modified distlocks ebuild-locks fixlafiles "
    "ipc-sandbox merge-sync multilib-strict news parallel-fetch "
    "pid-sandbox pkgdir-index-trusted preserve-libs protect-owned "
    "qa-unresolved-soname-deps strict test unknown-features-warn "
    "unmerge-logs unmerge-orphans userfetch usersync xattr"
)

# Portage 3.0.82.2, `s4-oracle/e-setup-portage.stagelog`: same setup
# with `FEATURES=-test` in the calling env, which cancels the
# `make.conf` token.
_S4_FEATURES_ENV_WINS = _S4_FEATURES_WITH_TEST.replace(" strict test ", " strict ")


def _s4_configroot(tmp_path, fixtures_root, make_conf_extra="", with_globals=False):
    """A hermetic per-test PORTAGE_CONFIGROOT for the backlog #349 S4
    cells: the shared fixture repos plus the standalone `repo-348`
    overlay (never `fixtures/etc` itself), `make.profile` at the
    fixture default profile. `make.conf` holds `PKGDIR`, the
    sandbox-off `FEATURES` base (real phase runs work unprivileged),
    a per-test `T348_LOGDIR` (the env-dump ebuild's channel into the
    test's own dir), plus `make_conf_extra`. With `with_globals` a copy
    of the host `make.globals` is placed where portuale reads it
    (`<cfg>/usr/share/portage/config/`); Portage reads its own install
    copy, which is the same file on this host. Returns the child env
    (with `DISTDIR`/`PORTAGE_TMPDIR`/`FEATURES` scrubbed so `make.conf`
    is the only source) plus the configroot path."""
    fixtures_root = Path(fixtures_root)
    cfg = tmp_path / "cfg"
    (cfg / "etc/portage").mkdir(parents=True)
    (cfg / "etc/portage/repos.conf").write_text(
        "[DEFAULT]\nmain-repo = testrepo\n\n"
        f"[testrepo]\nlocation = {fixtures_root / 'repo'}\n\n"
        f"[overlay]\nlocation = {fixtures_root / 'overlay'}\npriority = 10\n\n"
        f"[independentoverlay]\nlocation = {fixtures_root / 'independentoverlay'}\n"
        "priority = 20\nmasters = overlay\n\n"
        f"[layoutmasteroverlay]\nlocation = {fixtures_root / 'layoutmasteroverlay'}\n"
        "priority = 30\n\n"
        f"[repnamesection]\nlocation = {fixtures_root / 'repnamerepo'}\npriority = 40\n\n"
        f"[t348]\nlocation = {fixtures_root / 'repo-348'}\npriority = 60\n"
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    (cfg / "etc/portage/make.conf").write_text(
        f'PKGDIR="{cfg / "pkgdir"}"\n'
        f'FEATURES="{_S4_FEATURES_BASE} test"\n'
        f'T348_LOGDIR="{logs}"\n'
        + make_conf_extra
    )
    (cfg / "etc/portage/make.profile").symlink_to(
        fixtures_root / "repo/profiles/default"
    )
    if with_globals:
        dest = cfg / "usr/share/portage/config"
        dest.mkdir(parents=True)
        shutil.copy("/usr/share/portage/config/make.globals", dest / "make.globals")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    for key in ("DISTDIR", "PORTAGE_TMPDIR", "FEATURES"):
        env.pop(key, None)
    return env, cfg


def _s4_env_dump(logs, phase_func="pkg_setup"):
    """The `t348-b-env` dump for one phase: `TAG`/`declare -p` lines keyed
    by variable name."""
    out = {}
    for line in (logs / f"env-{phase_func}.log").read_text().splitlines():
        if line.startswith("declare -"):
            try:
                _, rest = line.split(" ", 1)
            except ValueError:
                continue
            if "=" in rest:
                name, _, value = rest.partition("=")
                value = value.strip('"')
                if name.startswith(("-rx ", "-x ", "-- ")):
                    name = name.split(" ", 1)[1]
                out[name] = value
    return out


def test_s4_ebuild_setup_honors_make_conf_tmpdir_and_distdir(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (349-TMP/349-DIST/349-USE/349-ARCH/349-CFG/349-REPO):
    a direct `ebuild ... setup` with `DISTDIR`/`PORTAGE_TMPDIR` only in
    `make.conf` builds under the configured tmpdir, splits the actual
    distdir from the per-package fake, and exports the config values.

    Portage 3.0.82.2, full argv `ebuild t348-b-env-8.ebuild setup`
    (S0 cells `e01-full`/`e02-nodistdir`/`e03-notmpdir`, rc 0):
    `PORTAGE_TMPDIR`/`PORTAGE_BUILDDIR` under the `make.conf` value,
    `PORTAGE_ACTUAL_DISTDIR` the `make.conf` `DISTDIR`,
    `USE="elibc_glibc"`, `ARCH=""` (the `ARCH="amd64"` scalar filtered
    against a USE that never names it), `PORTAGE_CONFIGROOT` with its
    trailing slash, `PORTAGE_REPO_NAME=t348`. (`FEATURES` needs the
    `make.globals` copy: next pin.)"""
    dist = tmp_path / "dist"
    pt = tmp_path / "pt"
    dist.mkdir()
    pt.mkdir()
    env, cfg = _s4_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'DISTDIR="{dist}"\nPORTAGE_TMPDIR="{pt}"\n',
    )
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-env/t348-b-env-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "setup"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    dump = _s4_env_dump(tmp_path / "logs")
    assert dump["PORTAGE_TMPDIR"] == str(pt)
    assert dump["PORTAGE_BUILDDIR"] == str(pt / "portage/app-misc/t348-b-env-8")
    assert dump["PORTAGE_ACTUAL_DISTDIR"] == str(dist)
    assert dump["DISTDIR"] == str(pt / "portage/app-misc/t348-b-env-8/distdir")
    assert dump["USE"] == "elibc_glibc"
    assert dump["ARCH"] == ""
    assert dump["PORTAGE_CONFIGROOT"] == str(cfg) + "/"
    assert dump["PORTAGE_REPO_NAME"] == "t348"


def test_s4_ebuild_setup_resolves_features_through_make_globals(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (349-FEAT): with the host `make.globals` copy in
    the config root, the direct path exports the resolved
    `FEATURES`/`PORTAGE_FEATURES` list.

    Portage 3.0.82.2, full argv `ebuild t348-b-env-8.ebuild setup`
    (`s4-oracle/g-setup-portage.stagelog`, rc 0): the host-globals fold
    plus the `make.conf` `test` token. The expected list below is that
    capture verbatim; it depends on the host `make.globals` by the
    settled design, so re-capture if that file changes."""
    dist = tmp_path / "dist"
    pt = tmp_path / "pt"
    dist.mkdir()
    pt.mkdir()
    env, cfg = _s4_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'DISTDIR="{dist}"\nPORTAGE_TMPDIR="{pt}"\n',
        with_globals=True,
    )
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-env/t348-b-env-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "setup"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    dump = _s4_env_dump(tmp_path / "logs")
    assert dump["FEATURES"] == _S4_FEATURES_WITH_TEST
    assert dump["PORTAGE_FEATURES"] == _S4_FEATURES_WITH_TEST


def test_s4_ebuild_setup_calling_env_wins_over_make_conf(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (precedence): the calling env wins over
    `make.conf` for `PORTAGE_TMPDIR`/`DISTDIR`, and the env `FEATURES`
    folds over the resolved list (here `-test` cancels `make.conf`'s
    `test`).

    Portage 3.0.82.2, full argv `ebuild t348-b-env-8.ebuild setup`
    with `PORTAGE_TMPDIR`/`DISTDIR`/`FEATURES=-test` exported (S0 cell
    `e05-envwins`, rc 0, plus `s4-oracle/e-setup-portage.stagelog` for
    the `make.globals`-copy setup: the builddir lands under the env
    tmpdir, `PORTAGE_ACTUAL_DISTDIR` is the env dir, and the resolved
    list drops `test`)."""
    dist = tmp_path / "dist"
    pt = tmp_path / "pt"
    envtmp = tmp_path / "envtmp"
    envdist = tmp_path / "envdist"
    for d in (dist, pt, envtmp, envdist):
        d.mkdir()
    env, cfg = _s4_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'DISTDIR="{dist}"\nPORTAGE_TMPDIR="{pt}"\n',
        with_globals=True,
    )
    env["PORTAGE_TMPDIR"] = str(envtmp)
    env["DISTDIR"] = str(envdist)
    env["FEATURES"] = "-test"
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-env/t348-b-env-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "setup"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    dump = _s4_env_dump(tmp_path / "logs")
    assert dump["PORTAGE_TMPDIR"] == str(envtmp)
    assert dump["PORTAGE_BUILDDIR"] == str(envtmp / "portage/app-misc/t348-b-env-8")
    assert dump["PORTAGE_ACTUAL_DISTDIR"] == str(envdist)
    assert dump["FEATURES"] == _S4_FEATURES_ENV_WINS
    assert dump["PORTAGE_FEATURES"] == _S4_FEATURES_ENV_WINS


def test_s4_ebuild_package_uses_multi_instance_layout_from_resolved_features(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (351-BIN, Q5 default): with `binpkg-multi-instance`
    in the resolved `FEATURES` (host `make.globals` copy), a direct
    `ebuild ... package` writes the multi-instance layout instead of the
    flat one.

    Portage 3.0.82.2, full argv `ebuild t348-b-env-8.ebuild package`
    (S0 cell `e06-makeglobals-package`, rc 0,
    `e06-makeglobals-package-portage.pkgfind`):
    `<pkgdir>/app-misc/t348-b-env/t348-b-env-8-1.gpkg.tar` plus the
    `Packages` index. (`Packages.gz`, which Portage also writes, is out
    of scope for this slice.)"""
    pt = tmp_path / "pt"
    pt.mkdir()
    env, cfg = _s4_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'PORTAGE_TMPDIR="{pt}"\n',
        with_globals=True,
    )
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-env/t348-b-env-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "package"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    pkgdir = cfg / "pkgdir"
    assert (
        pkgdir / "app-misc/t348-b-env/t348-b-env-8-1.gpkg.tar"
    ).is_file(), "multi-instance layout follows the resolved FEATURES"
    assert (pkgdir / "Packages").is_file()


def test_s4_ebuild_fetch_uses_make_conf_distdir(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (349-DIST, direct path): with `DISTDIR` only in
    `make.conf`, fetching finds a pre-seeded distfile there (the
    already-verified skip path, no network).

    `dev-libs/verifiedfetchpkg` carries a real `SRC_URI` with real
    digests; fetching consults `PORTAGE_ACTUAL_DISTDIR`, i.e. the
    `make.conf` value here. Portage 3.0.82.2 honors `make.conf`
    `DISTDIR` on its fetch path (S0 cell `e07-fetchonly-distdir`:
    the file lands in the configured dir); portuale has no
    `--fetchonly`, so the direct `install` over a seeded dir is the
    vehicle, and a wrong dir fails (fetch attempts the dead
    `example.invalid` URI)."""
    dist = tmp_path / "dist"
    pt = tmp_path / "pt"
    dist.mkdir()
    pt.mkdir()
    (dist / "verifiedfetchpkg-1.0.tar.gz").write_bytes(
        b"hello from verifiedfetchpkg\n"
    )
    env, cfg = _s4_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'DISTDIR="{dist}"\nPORTAGE_TMPDIR="{pt}"\n',
    )
    env.pop("GENTOO_MIRRORS", None)
    ebuild_path = str(
        Path(fixtures_root) / "repo/dev-libs/verifiedfetchpkg/verifiedfetchpkg-1.0.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)


def test_s4_ebuild_die_names_the_repo_from_the_config(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (349-REPO): the direct path exports
    `PORTAGE_REPO_NAME`, so `die` prints `::<repo>`.

    Portage 3.0.82.2, full argv `ebuild t348-b-envnoeapply-7.ebuild
    prepare` (S0 cell `e08-die-repo`, rc 1): the die block carries
    `::t348` plus the `build.log` line. The stream move to stdout and
    the log file itself are S6's (`351-DIE`); this pin only covers the
    repo suffix, on whichever stream it currently prints."""
    pt = tmp_path / "pt"
    pt.mkdir()
    env, cfg = _s4_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'PORTAGE_TMPDIR="{pt}"\n',
    )
    ebuild_path = str(
        Path(fixtures_root)
        / "repo-348/app-misc/t348-b-envnoeapply/t348-b-envnoeapply-7.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "prepare"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "::t348" in result.stdout + result.stderr


def test_s4_unmerge_honors_make_conf_clean_delay(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #349 S4 (`CLEAN_DELAY`, adjacent to 351-LIST): `emerge -C`
    reads the delay from the resolved config (calling env highest), so
    `CLEAN_DELAY="0"` in `make.conf` skips the countdown without any env
    override.

    Portage 3.0.82.2 honors `CLEAN_DELAY="0"` from `make.conf` (S0 cell
    `l04`, no `Waiting ...` lines); the suite-wide autouse fixture
    exports it via the env instead, so this pin scrubs the env to prove
    the config read."""
    fixtures_root = Path(fixtures_root)
    cfg = tmp_path / "cfg"
    (cfg / "etc/portage").mkdir(parents=True)
    (cfg / "etc/portage/repos.conf").write_text(
        "[DEFAULT]\nmain-repo = testrepo\n\n"
        f"[testrepo]\nlocation = {fixtures_root / 'repo'}\n\n"
        f"[overlay]\nlocation = {fixtures_root / 'overlay'}\npriority = 10\n\n"
        f"[independentoverlay]\nlocation = {fixtures_root / 'independentoverlay'}\n"
        "priority = 20\nmasters = overlay\n\n"
        f"[layoutmasteroverlay]\nlocation = {fixtures_root / 'layoutmasteroverlay'}\n"
        "priority = 30\n\n"
        f"[repnamesection]\nlocation = {fixtures_root / 'repnamerepo'}\npriority = 40\n\n"
        f"[t348]\nlocation = {fixtures_root / 'repo-348'}\npriority = 60\n"
    )
    (cfg / "etc/portage/make.conf").write_text(
        f'PKGDIR="{cfg / "pkgdir"}"\nCLEAN_DELAY="0"\n'
    )
    (cfg / "etc/portage/make.profile").symlink_to(
        fixtures_root / "repo/profiles/default"
    )
    root = tmp_path / "root"
    (root / "tmp").mkdir(parents=True)
    pt = tmp_path / "pt"
    pt.mkdir()
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["BROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(pt)
    env.pop("CLEAN_DELAY", None)
    merged = subprocess.run(
        [str(emerge_binary), "--oneshot", "=app-misc/t348-d-unmerge-1"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert merged.returncode == 0, (merged.stdout, merged.stderr)
    removed = subprocess.run(
        [str(emerge_binary), "-C", "=app-misc/t348-d-unmerge-1"], capture_output=True,
        text=True, check=False, env=env,
    )
    assert removed.returncode == 0, (removed.stdout, removed.stderr)
    assert "Waiting" not in removed.stdout
    assert "Control-C" not in removed.stdout
    assert not (root / "var/db/pkg/app-misc/t348-d-unmerge-1").exists()


_S5_FEATURES_BASE = (
    "-sandbox -usersandbox -userpriv -network-sandbox -ipc-sandbox "
    "-pid-sandbox -news"
)


def _s5_configroot(tmp_path, fixtures_root, make_conf_extra=""):
    """A hermetic per-test PORTAGE_CONFIGROOT for the backlog #351 S5
    cells: the shared fixture repos plus the `repo-348` overlay (never
    `fixtures/etc` itself), `make.profile` at the fixture default
    profile. `make.conf` holds `PKGDIR`, the sandbox-off `FEATURES`
    base (real phase runs work unprivileged, mirroring the S0 `s/`
    family), per-test `PORTAGE_TMPDIR`/`DISTDIR` (mirrored in the child
    env, as in S0), and a per-test `T348_LOGDIR` so the phases
    fixture's log channel stays inside the test dir. Returns the child
    env plus the configroot path."""
    fixtures_root = Path(fixtures_root)
    cfg = tmp_path / "cfg"
    (cfg / "etc/portage").mkdir(parents=True)
    (cfg / "etc/portage/repos.conf").write_text(
        "[DEFAULT]\nmain-repo = testrepo\n\n"
        f"[testrepo]\nlocation = {fixtures_root / 'repo'}\n\n"
        f"[overlay]\nlocation = {fixtures_root / 'overlay'}\npriority = 10\n\n"
        f"[independentoverlay]\nlocation = {fixtures_root / 'independentoverlay'}\n"
        "priority = 20\nmasters = overlay\n\n"
        f"[layoutmasteroverlay]\nlocation = {fixtures_root / 'layoutmasteroverlay'}\n"
        "priority = 30\n\n"
        f"[repnamesection]\nlocation = {fixtures_root / 'repnamerepo'}\npriority = 40\n\n"
        f"[t348]\nlocation = {fixtures_root / 'repo-348'}\npriority = 60\n"
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    base = tmp_path / "base"
    (base / "tmp").mkdir(parents=True)
    (base / "dist").mkdir(parents=True)
    (cfg / "etc/portage/make.conf").write_text(
        f'PKGDIR="{cfg / "pkgdir"}"\n'
        f'FEATURES="{_S5_FEATURES_BASE}"\n'
        f'PORTAGE_TMPDIR="{base / "tmp"}"\n'
        f'DISTDIR="{base / "dist"}"\n'
        f'T348_LOGDIR="{logs}"\n' + make_conf_extra
    )
    (cfg / "etc/portage/make.profile").symlink_to(
        fixtures_root / "repo/profiles/default"
    )
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["PORTAGE_TMPDIR"] = str(base / "tmp")
    env["DISTDIR"] = str(base / "dist")
    env["FEATURES"] = _S5_FEATURES_BASE
    return env, cfg


def _s5_builddir(tmp_path):
    return tmp_path / "base/tmp/portage/app-misc/t348-b-phases-8"


def test_s5_unpack_twice_prints_portage_skip_lines(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S5 (351-STAMP): a repeated direct `ebuild ...
    unpack` prints Portage's stamp skip pair per chain phase instead
    of re-running anything, after the WORKDIR freshness line.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-phases-8.ebuild unpack` run twice in one builddir (S0 cells
    `s01-unpack` then `s02-unpack-again`, both rc 0): the first run is
    silent (no WORKDIR yet, nothing stamped); the second prints
    `>>> WORKDIR is up-to-date, keeping...` then one skip pair per
    `pretend`/`setup`/`unpack`, on stdout. The expected text below is
    the `s02` capture with the test's own builddir."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    first = subprocess.run(
        [str(ebuild_binary), ebuild_path, "unpack"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert first.returncode == 0, (first.stdout, first.stderr)
    assert "already executed" not in first.stdout
    assert "WORKDIR" not in first.stdout
    second = subprocess.run(
        [str(ebuild_binary), ebuild_path, "unpack"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert second.returncode == 0, (second.stdout, second.stderr)
    builddir = _s5_builddir(tmp_path)
    assert second.stdout.splitlines() == [
        ">>> WORKDIR is up-to-date, keeping...",
        ">>> It appears that 'pretend' has already executed for "
        "'t348-b-phases-8'; skipping.",
        f">>> Remove '{builddir}/.pretended' to force pretend.",
        ">>> It appears that 'setup' has already executed for "
        "'t348-b-phases-8'; skipping.",
        f">>> Remove '{builddir}/.setuped' to force setup.",
        ">>> It appears that 'unpack' has already executed for "
        "'t348-b-phases-8'; skipping.",
        f">>> Remove '{builddir}/.unpacked' to force unpack.",
    ]


def test_s5_setup_unpack_recreates_a_stale_workdir(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S5 (351-STAMP): `setup unpack` on a builddir whose
    `WORKDIR` predates `.unpacked` prints Portage's recreation line
    and unpacks anyway.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-phases-8.ebuild setup unpack` on a clean builddir (S0 cell
    `s07a-setup-unpack`, rc 0): the `setup` leg creates `WORKDIR`
    without stamping `.unpacked`, so the `unpack` leg prints
    `>>> Not marked as unpacked; recreating WORKDIR...` before the
    phase markers."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "setup", "unpack"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (
        result.stdout.splitlines().count(
            ">>> Not marked as unpacked; recreating WORKDIR..."
        )
        == 1
    )


def test_s5_noauto_install_runs_despite_its_stamp(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S5 (351-STAMP): under `FEATURES=noauto` a stamped
    `install` re-runs while every other stamped phase still skips.

    Portage 3.0.82.2, S0 cell `s06-noauto-install` (rc 0): with
    `noauto` in `FEATURES`, `doebuild.py` skips the stamp check for
    `install` only (`if not (mydo == "install" and "noauto" in
    mysettings.features)`). Here `unpack`+`install` stamp the chain
    first; the `noauto` re-`install` then skips `unpack` but not
    `install`, while a plain re-`install` skips both."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    for argv in (["unpack"], ["install"]):
        result = subprocess.run(
            [str(ebuild_binary), ebuild_path, *argv],
            capture_output=True, text=True, check=False, env=env,
        )
        assert result.returncode == 0, (argv, result.stdout, result.stderr)
    noauto_env = dict(env)
    noauto_env["FEATURES"] = _S5_FEATURES_BASE + " noauto"
    forced = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True, text=True, check=False, env=noauto_env,
    )
    assert forced.returncode == 0, (forced.stdout, forced.stderr)
    assert "'unpack' has already executed" in forced.stdout
    assert "'install' has already executed" not in forced.stdout
    plain = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert plain.returncode == 0, (plain.stdout, plain.stderr)
    assert "'install' has already executed" in plain.stdout


def test_s5_stale_environment_notice_goes_to_stderr(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S5 (351-STAMP): with `${T}/environment` left over
    from a previous run, a direct `ebuild ... unpack` warns on stderr
    before anything runs.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-phases-8.ebuild unpack` run twice in one builddir (S0 cell
    `s02-unpack-again`, stderr lines 9-10, rc 0): the first run saves
    `${T}/environment` (the vendored `save-ebuild-env.sh`, as in
    Portage), so the second run's `bin/ebuild`-equivalent notice wraps
    the message at 70 columns with a `>>> ` prefix per line, on
    stderr."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    first = subprocess.run(
        [str(ebuild_binary), ebuild_path, "unpack"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert first.returncode == 0, (first.stdout, first.stderr)
    assert "Existing ${T}/environment" not in first.stderr
    second = subprocess.run(
        [str(ebuild_binary), ebuild_path, "unpack"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert second.returncode == 0, (second.stdout, second.stderr)
    assert (
        ">>> Existing ${T}/environment for 't348-b-phases-8' will be "
        "sourced. Run\n"
        ">>> 'clean' to start with a fresh environment.\n"
    ) in second.stderr


def test_s6_unpack_prints_markers_on_stdout_and_writes_build_log(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S6 (351-MARK, 351-DIE): a direct `ebuild ... unpack`
    tees Portage's phase markers to stdout and writes `${T}/build.log`.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-phases-8.ebuild unpack` (S0 cell `m01-unpack`, rc 0): stdout
    is exactly `>>> Unpacking source...` + `>>> Source unpacked in
    <workdir>` (124 B); stderr carries only config warnings, no markers;
    every phase byte also lands in the build log."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "unpack"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    workdir = tmp_path / "base/tmp/portage/app-misc/t348-b-phases-8/work"
    assert result.stdout.splitlines() == [
        ">>> Unpacking source...",
        f">>> Source unpacked in {workdir}",
    ]
    assert ">>>" not in result.stderr
    build_log = tmp_path / "base/tmp/portage/app-misc/t348-b-phases-8/temp/build.log"
    assert build_log.is_file()
    assert build_log.read_text() == result.stdout


def test_s6_install_chain_prints_test_not_enabled_marker(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S6 (351-MARK): a fresh direct `ebuild ... install`
    without `test` in `FEATURES` prints Portage's
    `>>> Test phase [not enabled]` marker inside the chain.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-phases-8.ebuild install` (S0 cell `m02-fresh-install`, rc
    0): the chain runs unpack through install, the `test` leg prints
    `>>> Test phase [not enabled]: app-misc/t348-b-phases-8` instead of
    running, and the install leg prints its `Install`/`Completed
    installing` pair plus the two `Final size` lines, all on stdout."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "install"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert ">>> Test phase [not enabled]: app-misc/t348-b-phases-8" in result.stdout
    assert ">>> Install app-misc/t348-b-phases-8 into " in result.stdout
    assert ">>> Completed installing app-misc/t348-b-phases-8 into " in result.stdout
    assert "Final size of build directory:" in result.stdout
    assert "Final size of installed tree:" in result.stdout
    assert ">>>" not in result.stderr


def test_s6_restrict_test_disables_test_phase(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S6 (351-MARK): with `RESTRICT=test`, a direct
    `ebuild ... test` prints Portage's `[disabled because of
    RESTRICT=test]` marker instead of running.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-phasert-8.ebuild test` with `test` in `FEATURES` (S0 cell
    `m03-phasert-test`, rc 0): stdout ends with the einfo `Skipping
    make test/check` line and
    `>>> Test phase [disabled because of RESTRICT=test]`; `Forcing
    test.` stays on stderr."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root)
    env["FEATURES"] = _S5_FEATURES_BASE + " test"
    ebuild_path = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phasert/t348-b-phasert-8.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "test"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "Skipping make test/check due to ebuild restriction." in result.stdout
    assert (
        ">>> Test phase [disabled because of RESTRICT=test]: "
        "app-misc/t348-b-phasert-8"
    ) in result.stdout
    assert "Forcing test." in result.stderr


def test_s6_die_block_goes_to_stdout_with_build_log(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S6 (351-DIE): a dying phase prints Portage's `die`
    block on stdout (with `::<repo>`) and writes `${T}/build.log`.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-envnoeapply-7.ebuild prepare` (S0 cell `m06-die`, rc 1):
    the `ERROR: ... ::t348 failed (prepare phase):` block, the
    `The complete build log is located at '<T>/build.log'.` line and the
    `Working directory:`/`S:` lines are all on stdout; stderr carries no
    phase output; `${T}/build.log` exists."""
    env, cfg = _s5_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'FEATURES="{_S5_FEATURES_BASE} test"\n',
    )
    env["FEATURES"] = _S5_FEATURES_BASE + " test"
    ebuild_path = str(
        Path(fixtures_root)
        / "repo-348/app-misc/t348-b-envnoeapply/t348-b-envnoeapply-7.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "prepare"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert (
        "ERROR: app-misc/t348-b-envnoeapply-7::t348 failed (prepare phase):"
        in result.stdout
    )
    t_dir = (
        tmp_path / "base/tmp/portage/app-misc/t348-b-envnoeapply-7/temp"
    )
    assert (
        f"The complete build log is located at '{t_dir}/build.log'."
        in result.stdout
    )
    assert "Working directory:" in result.stdout
    assert "ERROR" not in result.stderr
    build_log = t_dir / "build.log"
    assert build_log.is_file()
    assert "failed (prepare phase)" in build_log.read_text()


def test_s6_port_logdir_writes_plog_and_symlink(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #351 S6 (351-DIE, `PORT_LOGDIR`): with `PORT_LOGDIR` set,
    the build log lives under it and `${T}/build.log` links to it.

    Portage 3.0.82.2, full argv `ebuild
    t348-b-envnoeapply-7.ebuild prepare` with `PORT_LOGDIR` exported
    (S0 cell `m07-port-logdir`, rc 1): the real log is
    `<logdir>/app-misc:t348-b-envnoeapply-7:<timestamp>.log`, the `die`
    block names it in `The complete build log is located at '...'.`
    plus the `For convenience, a symlink to the build log is located
    at '${T}/build.log'.` line, and `${T}/build.log` is that symlink."""
    env, cfg = _s5_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'FEATURES="{_S5_FEATURES_BASE} test"\n',
    )
    env["FEATURES"] = _S5_FEATURES_BASE + " test"
    plogs = tmp_path / "plogs"
    plogs.mkdir()
    env.pop("PORTAGE_LOGDIR", None)  # the session sets it empty; it would win over the alias
    env["PORT_LOGDIR"] = str(plogs)
    ebuild_path = str(
        Path(fixtures_root)
        / "repo-348/app-misc/t348-b-envnoeapply/t348-b-envnoeapply-7.ebuild"
    )
    result = subprocess.run(
        [str(ebuild_binary), ebuild_path, "prepare"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    logs = list(plogs.glob("app-misc:t348-b-envnoeapply-7:*.log"))
    assert len(logs) == 1, [p.name for p in plogs.iterdir()]
    t_log = (
        tmp_path
        / "base/tmp/portage/app-misc/t348-b-envnoeapply-7/temp/build.log"
    )
    assert t_log.is_symlink(), "T/build.log links to the real log"
    assert t_log.resolve() == logs[0]
    assert (
        f"The complete build log is located at '{logs[0]}'." in result.stdout
    )
    assert (
        "For convenience, a symlink to the build log is located at "
        f"'{t_log}'." in result.stdout
    )


def test_the_build_log_goes_to_portuale_logdir_over_portage_logdir(
    ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #1034: `PORTUALE_LOGDIR` wins over `PORTAGE_LOGDIR`, and with
    neither set the log goes to `<ROOT>/var/log/portuale`."""
    ebuild_path = str(
        Path(fixtures_root)
        / "repo-348/app-misc/t348-b-envnoeapply/t348-b-envnoeapply-7.ebuild"
    )

    def run(name, **logdirs):
        env, _ = _s5_configroot(
            tmp_path / name,
            fixtures_root,
            make_conf_extra=f'FEATURES="{_S5_FEATURES_BASE} test"\n',
        )
        env["FEATURES"] = _S5_FEATURES_BASE + " test"
        env.pop("PORTAGE_LOGDIR", None)
        for key, path in logdirs.items():
            path.mkdir(parents=True)
            env[key] = str(path)
        root = tmp_path / name / "root"
        root.mkdir(parents=True)
        env["ROOT"] = str(root)
        result = subprocess.run(
            [str(ebuild_binary), ebuild_path, "prepare"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert result.returncode == 1, (result.stdout, result.stderr)
        return root

    pattern = "app-misc:t348-b-envnoeapply-7:*.log"
    run(
        "both",
        PORTAGE_LOGDIR=tmp_path / "from-portage",
        PORTUALE_LOGDIR=tmp_path / "from-portuale",
    )
    assert len(list((tmp_path / "from-portuale").glob(pattern))) == 1
    assert not list((tmp_path / "from-portage").glob(pattern))
    root = run("none")
    assert len(list((root / "var/log/portuale").glob(pattern))) == 1


def test_s6_emerge_foreground_streams_markers_and_build_log(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #351 S6 (351-MARK): a serial foreground `emerge
    --oneshot` streams the phase markers on stdout like a direct
    `ebuild` run, and keeps `${T}/build.log` under `keepwork`.

    Portage 3.0.82.2, full argv `emerge --oneshot --package-moves=n
    --jobs=1 app-misc/t348-b-phases` (S0 cell `m08-emerge-jobs1`, rc
    0): the full `>>>` phase stream (`Unpacking`, `[not enabled]`,
    `Install`, `Completed installing`, both `Final size` lines)
    interleaves the `Emerging`/`Installing`/`Completed` status lines on
    stdout; nothing marker-shaped reaches stderr. (Without `keepwork`
    the post-merge `clean` removes the builddir on both sides, so the
    log assertion needs it — verified against host Portage 3.0.82.2.)"""
    env, cfg = _s5_configroot(
        tmp_path,
        fixtures_root,
        make_conf_extra=f'FEATURES="{_S5_FEATURES_BASE} keepwork"\n',
    )
    env["FEATURES"] = _S5_FEATURES_BASE + " keepwork"
    root = tmp_path / "root"
    root.mkdir()
    env["ROOT"] = str(root)
    result = subprocess.run(
        [
            str(emerge_binary),
            "--oneshot",
            "--package-moves=n",
            "--jobs=1",
            "app-misc/t348-b-phases",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert ">>> Unpacking source..." in result.stdout
    assert ">>> Test phase [not enabled]: app-misc/t348-b-phases-8" in result.stdout
    assert ">>> Install app-misc/t348-b-phases-8 into " in result.stdout
    assert ">>> Completed installing app-misc/t348-b-phases-8 into " in result.stdout
    assert "Final size of build directory:" in result.stdout
    assert ">>>" not in result.stderr
    build_log = (
        tmp_path / "base/tmp/portage/app-misc/t348-b-phases-8/temp/build.log"
    )
    assert build_log.is_file()
    assert ">>> Unpacking source..." in build_log.read_text()


def _t404_autoclean_env(tmp_path, fixtures_root):
    """Child env for the backlog #404 auto-clean pins: `_s5_configroot`
    (hermetic `repo-348` configroot, sandbox-off `FEATURES`, per-test
    tmp/dist) plus `AUTOCLEAN="yes"` in `make.conf`, `NOCOLOR=yes` for
    the plain listing shape, and a scratch `ROOT`. `CLEAN_DELAY` is
    scrubbed from the child env (the suite pins it to 0): the 5-second
    default then applies, so any countdown line fails the pin, proving
    the auto-clean run never counts down (`unmerge.py:638`)."""
    env, cfg = _s5_configroot(
        tmp_path, fixtures_root, make_conf_extra='AUTOCLEAN="yes"\n'
    )
    env.pop("CLEAN_DELAY", None)
    env["NOCOLOR"] = "yes"
    root = tmp_path / "root"
    root.mkdir()
    env["ROOT"] = str(root)
    return env, root


def test_autoclean_after_merge_unmerges_the_outdated_leftover(
    emerge_binary, ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #404 (02.346 S11): with a user-set `AUTOCLEAN=yes`, a
    successful non-pretend merge is followed by the `--clean`
    selection, which unmerges the outdated same-slot leftover.

    Expected rows from the Portage 3.0.82.2 capture
    `LLM/evidence/2026-10-18-404/l/cl01c-autoclean-leftover-portage.stdout`
    (full argv in `cl01c-autoclean-leftover-portage.argv`: 7 merged via
    `ebuild`, 8 merged over it, the saved 7 vdb entry restored, world
    holding both packages, then `emerge --oneshot --package-moves=n
    app-misc/t348-b-phaseslim`): the `>>> Auto-cleaning packages...`
    and `>>> Using system located in ROOT tree <root>/` headers, the
    selection table (`selected: 7` / `protected: 8`), the two slated
    lines and `>>> Unmerging (1 of 1) …`. One known delta, a
    pre-existing manual-path shape left untouched per the #404 brief
    (fixing it would move the `--clean`/`-C` pins): Portage prints a
    blank line between the `will not be removed.` line and the first
    `>>> Unmerging`, portuale does not, so the pin asserts per-line
    presence rather than a verbatim block."""
    env, root = _t404_autoclean_env(tmp_path, fixtures_root)
    v7 = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-7.ebuild"
    )
    v8 = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    r = subprocess.run(
        [str(ebuild_binary), v7, "merge"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (v7, r.stdout, r.stderr)
    saved = tmp_path / "saved7"
    shutil.copytree(root / "var/db/pkg/app-misc/t348-b-phases-7", saved)
    r = subprocess.run(
        [str(ebuild_binary), v8, "merge"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (v8, r.stdout, r.stderr)
    shutil.copytree(saved, root / "var/db/pkg/app-misc/t348-b-phases-7")
    r = subprocess.run(
        [str(ebuild_binary), v8, "merge"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    shutil.copytree(saved, root / "var/db/pkg/app-misc/t348-b-phases-7")
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/lib/portage/world").write_text(
        "app-misc/t348-b-phases\napp-misc/t348-b-phaseslim\n"
    )
    r = subprocess.run(
        [
            str(emerge_binary),
            "--oneshot",
            "--package-moves=n",
            "app-misc/t348-b-phaseslim",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    lines = r.stdout.splitlines()
    assert ">>> Auto-cleaning packages..." in lines
    assert f">>> Using system located in ROOT tree {root}/" in lines
    assert "    selected: 7 " in lines
    assert "   protected: 8 " in lines
    assert "     omitted: none " in lines
    assert "All selected packages: =app-misc/t348-b-phases-7" in lines
    assert ">>> 'Selected' packages are slated for removal." in lines
    assert ">>> 'Protected' and 'omitted' packages will not be removed." in lines
    assert ">>> Unmerging (1 of 1) app-misc/t348-b-phases-7..." in lines
    assert not [ln for ln in lines if ln.startswith(">>> Waiting")]
    assert not (root / "var/db/pkg/app-misc/t348-b-phases-7").exists()
    assert (root / "var/db/pkg/app-misc/t348-b-phases-8").is_dir()


def test_autoclean_after_fresh_merge_reports_no_outdated_packages(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #404 (02.346 S11): with `AUTOCLEAN=yes` and nothing
    outdated, the post-merge run prints the two headers and Portage's
    `>>> No outdated packages were found on your system.`

    Expected rows from the Portage 3.0.82.2 capture
    `LLM/evidence/2026-10-18-404/l/cl02-autoclean-fresh-portage.stdout`
    (full argv in `cl02-autoclean-fresh-portage.argv`: `emerge
    --oneshot --package-moves=n app-misc/t348-b-phases` on a fresh
    root). The pin merges the smaller `t348-b-phaseslim` instead: the
    auto-clean block is package-independent."""
    env, root = _t404_autoclean_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [
            str(emerge_binary),
            "--oneshot",
            "--package-moves=n",
            "app-misc/t348-b-phaseslim",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    lines = r.stdout.splitlines()
    assert ">>> Auto-cleaning packages..." in lines
    assert f">>> Using system located in ROOT tree {root}/" in lines
    assert ">>> No outdated packages were found on your system." in lines
    assert not [ln for ln in lines if ln.startswith(">>> Waiting")]
    assert not [ln for ln in lines if ln.startswith(">>> Unmerging")]


def test_autoclean_stays_off_without_a_userset_yes(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #404 (02.346 S11): scope — with `AUTOCLEAN` unset or
    `=no` in `make.conf` (the make.globals default is `no`), a
    successful merge prints no auto-clean block.

    Expected (absence) from the Portage 3.0.82.2 captures
    `LLM/evidence/2026-10-18-404/l/cl03-autoclean-unset-portage.stdout`
    and `cl04-autoclean-no-portage.stdout` (same merge shape as the
    `cl02` pin, `AUTOCLEAN` line dropped / set to `no`)."""
    for extra, tag in (("", "unset"), ('AUTOCLEAN="no"\n', "explicit-no")):
        env, cfg = _s5_configroot(tmp_path / tag, fixtures_root, make_conf_extra=extra)
        env.pop("CLEAN_DELAY", None)
        env["NOCOLOR"] = "yes"
        root = tmp_path / tag / "root"
        root.mkdir(parents=True)
        env["ROOT"] = str(root)
        r = subprocess.run(
            [
                str(emerge_binary),
                "--oneshot",
                "--package-moves=n",
                "app-misc/t348-b-phaseslim",
            ],
            capture_output=True, text=True, check=False, env=env,
        )
        assert r.returncode == 0, (tag, r.stdout, r.stderr)
        assert "Auto-cleaning" not in r.stdout, tag


def test_autoclean_skipped_under_pretend_and_on_a_failed_merge(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #404 (02.346 S11): scope — Portage gates the run on a
    successful non-pretend merge (`actions.py:694-704`: `retval ==
    EX_OK and not (buildpkgonly or fetchonly or pretend)`), so
    `--pretend` and a failed merge print no auto-clean block even with
    `AUTOCLEAN=yes`.

    Expected (absence) from the Portage 3.0.82.2 captures
    `LLM/evidence/2026-10-18-404/l/cl06-autoclean-pretend-portage.stdout`
    (`--pretend --oneshot`, rc 0) and
    `cl07-autoclean-fail-portage.stdout` (scratch `s404-fail` repo,
    `die` in `src_install`, rc 1); the pin rebuilds the failing repo
    inline (no fixture touched), mirroring the oracle recipe."""
    env, root = _t404_autoclean_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [
            str(emerge_binary),
            "--pretend",
            "--oneshot",
            "--package-moves=n",
            "app-misc/t348-b-phaseslim",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "Auto-cleaning" not in r.stdout

    import hashlib

    repo = tmp_path / "repo"
    fcfg = tmp_path / "fcfg"
    (fcfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata/md5-cache/app-misc").mkdir(parents=True)
    (repo / "app-misc/s404-fail").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("s404\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text(
        "masters = testrepo\nthin-manifests = true\n"
    )
    (fcfg / "etc/portage/repos.conf").write_text(
        f"[s404]\nlocation = {repo}\n"
    )
    (fcfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    fail_ebuild = (
        'EAPI=8\nDESCRIPTION="s404 failing probe"\nSLOT="0"\nKEYWORDS="amd64"\n'
        '\nsrc_install() {\n\tdie "boom"\n}\n'
    )
    (repo / "app-misc/s404-fail/s404-fail-1.0.ebuild").write_text(fail_ebuild)
    (repo / "metadata/md5-cache/app-misc/s404-fail-1.0").write_text(
        "DEFINED_PHASES=install\nDESCRIPTION=s404 failing probe\nEAPI=8\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(fail_ebuild.encode()).hexdigest()}\n"
    )
    froot = tmp_path / "froot"
    froot.mkdir()
    fenv = dict(os.environ)
    fenv["PORTAGE_CONFIGROOT"] = str(fcfg)
    fenv["ROOT"] = str(froot)
    fenv["DISTDIR"] = str(tmp_path / "fdist")
    fenv["PORTAGE_TMPDIR"] = str(tmp_path / "fpt")
    fenv["FEATURES"] = _S5_FEATURES_BASE
    fenv["AUTOCLEAN"] = "yes"
    fenv.pop("CLEAN_DELAY", None)
    (tmp_path / "fdist").mkdir()
    (tmp_path / "fpt").mkdir()
    (fcfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "fpt"}"\n'
        f'DISTDIR="{tmp_path / "fdist"}"\n'
        f'FEATURES="{_S5_FEATURES_BASE}"\n'
        'AUTOCLEAN="yes"\n'
    )
    write_repo_categories(repo)
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "--package-moves=n", "app-misc/s404-fail"],
        capture_output=True, text=True, check=False, env=fenv,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "Auto-cleaning" not in r.stdout


def _t562_updates_env(tmp_path, fixtures_root, make_conf_extra=""):
    """Child env for the backlog #562 applied-updates-force pins: like
    `_t404_autoclean_env` but with NO `AUTOCLEAN` line anywhere (the
    make.globals default `no` applies), package moves left on, and
    `PORTAGE_RUNNING_ROOT` pinned at the fixtures (the suite
    convention) so the running-root record stays hermetic instead of
    touching the host's `/var/cache/edb`. `AUTOCLEAN` is scrubbed from
    the child env so "set nowhere" holds exactly."""
    env, cfg = _s5_configroot(tmp_path, fixtures_root, make_conf_extra=make_conf_extra)
    env.pop("CLEAN_DELAY", None)
    env.pop("AUTOCLEAN", None)
    env["NOCOLOR"] = "yes"
    env["PORTAGE_RUNNING_ROOT"] = str(Path(fixtures_root))
    root = tmp_path / "root"
    root.mkdir()
    env["ROOT"] = str(root)
    return env, root


def _t562_updates_record(root):
    """The committed `mtimedb["updates"]` map after a run, `{}` when the
    run recorded nothing."""
    import json

    mtimedb = root / "var/cache/edb/mtimedb"
    if not mtimedb.is_file():
        return {}
    return json.loads(mtimedb.read_text()).get("updates", {})


def test_applied_updates_force_prints_the_autoclean_tail(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #562: with `AUTOCLEAN` set nowhere and package moves on,
    a fresh-ROOT merge applies the fixture repo's
    `profiles/updates/2Q-2024` (two valid directives), which forces
    `AUTOCLEAN=yes` for the run -- so the post-merge tail prints.

    Expected (presence) from the live S0 oracle
    (`.superpowers/sdd/2026-10-25-557-558-560-561/task-3-report.md`:
    `probe-merge.sh` shape `14-merge-match` on Portage 3.0.83 prints
    `>>> Auto-cleaning packages...` + the `Using system` header + `>>>
    No outdated packages...` with `AUTOCLEAN` absent from the probe
    make.conf, the calling env, and make.globals defaulting to `no`).
    Portage source: `lib/_emerge/actions.py:3944-3964` (force on an
    applied-updates True) + `lib/portage/_global_updates.py:139`
    (True iff a changed updates file yields >=1 valid directive)."""
    env, root = _t562_updates_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "app-misc/t348-b-phaseslim"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    lines = r.stdout.splitlines()
    assert ">>> Auto-cleaning packages..." in lines
    assert f">>> Using system located in ROOT tree {root}/" in lines
    assert ">>> No outdated packages were found on your system." in lines
    updates = _t562_updates_record(root)
    assert any(
        k.endswith("repo/profiles/updates/2Q-2024") for k in updates
    ), updates


def test_applied_updates_force_repeats_silently_in_the_same_root(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #562, S0 Control 2: the first merge into a fresh ROOT
    records `mtimedb["updates"]`, so a second merge into the same ROOT
    finds the record current and prints no auto-clean tail.

    Expected (absence on the second run) from the S0 oracle (Portage
    3.0.83 second merge into the same ROOT: no tail; the first run's
    `mtimedb["updates"]` record suppresses the second)."""
    env, root = _t562_updates_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "app-misc/t348-b-phaseslim"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert ">>> Auto-cleaning packages..." in r.stdout.splitlines()
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "app-misc/t348-b-phases"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "Auto-cleaning" not in r.stdout


def test_applied_updates_force_skipped_under_package_moves_n(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #562, S0 Control 1: `--package-moves=n` never runs the
    updates check, so even a fresh-ROOT merge with `AUTOCLEAN` unset
    stays silent on the tail and records nothing.

    Expected (absence) from the S0 oracle (Portage 3.0.83 with
    `--package-moves=n` on a fresh root: no tail, stops at `>>>
    Completed`); Portage source: `lib/_emerge/actions.py:3944-3948`
    (the `--package-moves != n` gate around `_global_updates`)."""
    env, root = _t562_updates_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [
            str(emerge_binary),
            "--oneshot",
            "--package-moves=n",
            "app-misc/t348-b-phaseslim",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "Auto-cleaning" not in r.stdout
    assert _t562_updates_record(root) == {}


def test_applied_updates_force_overrides_explicit_autoclean_no(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #562: the applied-updates force sets `AUTOCLEAN=yes`
    unconditionally (bug #792195), so it overrides even an explicit
    `AUTOCLEAN="no"` in `make.conf` on a fresh ROOT with moves on.

    Portage source: `lib/_emerge/actions.py:3958-3963` (no
    previous-value check around the forced assignment). This does not
    contradict the #404 `AUTOCLEAN=no` silence pin
    (`test_autoclean_stays_off_without_a_userset_yes`): every shape
    there passes `--package-moves=n`, under which the check -- and
    hence the force -- never runs."""
    env, root = _t562_updates_env(
        tmp_path, fixtures_root, make_conf_extra='AUTOCLEAN="no"\n'
    )
    r = subprocess.run(
        [str(emerge_binary), "--oneshot", "app-misc/t348-b-phaseslim"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert ">>> Auto-cleaning packages..." in r.stdout.splitlines()


def _gu584_env(tmp_path, fixtures_root):
    """Child env for the backlog #584 early-action global-updates pins: a
    scratch copy of the `fixtures/global-updates` oracle template as both
    ROOT and PORTAGE_CONFIGROOT (the Task 5 capture shape), with a
    generated `repos.conf` pointing at the copied repo. The updates
    record is deliberately NOT seeded, so the run is a first run.
    `PORTAGE_RUNNING_ROOT` is the scratch ROOT itself (not the fixture
    tree): the repo paths here are per-test scratch paths no seeding
    could cover, so a fixture-tree running pass would re-fire the
    scratch updates file against the shared tree."""
    gu = Path(fixtures_root) / "global-updates"
    root = tmp_path / "root"
    shutil.copytree(
        gu / "root",
        root,
        symlinks=True,
        ignore=fixtures_copytree_ignore("mtimedb"),
    )
    repo = tmp_path / "repo"
    shutil.copytree(gu / "repo", repo, symlinks=True)
    (root / "etc/portage/repos.conf").mkdir(parents=True, exist_ok=True)
    (root / "etc/portage/repos.conf/repos.conf").write_text(
        "[DEFAULT]\nmain-repo = gutest\n\n[gutest]\nlocation = %s\n" % repo
    )
    (tmp_path / "tmp").mkdir(exist_ok=True)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(root)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "tmp")
    env["NOCOLOR"] = "yes"
    env.pop("CLEAN_DELAY", None)
    env.pop("AUTOCLEAN", None)
    return env, root


def _gu584_assert_first_run_updates(r, root):
    """The shared #584 first-run shape: the updates block printed, and
    the fixture moves applied -- the world entry rewritten and the
    `1Q-2026` mtime recorded."""
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "Performing Global Updates" in r.stdout
    assert any(
        key.endswith("repo/profiles/updates/1Q-2026")
        for key in _t562_updates_record(root)
    ), _t562_updates_record(root)
    assert "dev-libs/oldpkg" not in (root / "var/lib/portage/world").read_text()
    assert not (root / "var/db/pkg/dev-libs/oldpkg-1.0").exists()
    assert (root / "var/db/pkg/dev-libs/newpkg-1.0").is_dir()


def test_early_action_deselect_runs_global_updates_first(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #584: `emerge --deselect` on a fresh ROOT runs the global
    updates before its own output -- the world move applies, then the
    deselect line prints.

    Portage source: `run_action` (`lib/_emerge/actions.py:3933-3960`)
    calls `_global_updates` for every action except
    help/info/sync/version (and never with `--package-moves=n`), long
    before the uninstall dispatch (`:4418-4448`). S0 (host Portage
    3.0.83, `emerge --deselect dev-libs/deppkg` on a scratch copy of
    `fixtures/global-updates`, report `t584.md`): the `Performing
    Global Updates` block with the `1Q-2026..` file line and the
    `@%sSpp###***` progress, then `>>> Removing dev-libs/deppkg from
    "world" favorites file...`; world holds `dev-libs/newpkg`."""
    env, root = _gu584_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [str(emerge_binary), "--deselect", "dev-libs/deppkg"],
        capture_output=True, text=True, check=False, env=env,
    )
    _gu584_assert_first_run_updates(r, root)
    removal = '>>> Removing dev-libs/deppkg from "world" favorites file...'
    assert removal in r.stdout
    assert r.stdout.index("Performing Global Updates") < r.stdout.index(removal)
    assert (root / "var/lib/portage/world").read_text().splitlines() == [
        "dev-libs/newpkg"
    ]


def test_early_action_list_sets_runs_global_updates_first(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #584: `emerge --list-sets` on a fresh ROOT runs the global
    updates before listing the sets.

    Portage source: `run_action` (`lib/_emerge/actions.py:3933-3960`)
    calls `_global_updates` for every action except
    help/info/sync/version, long before the list-sets return
    (`:4111-4115`). S0 (host Portage 3.0.83, `emerge --list-sets` on a
    scratch copy of `fixtures/global-updates`, report `t584.md`): the
    `Performing Global Updates` block with the `1Q-2026..` file line
    and the `@%sSpp###***` progress, then the sets list; world holds
    `dev-libs/deppkg` and the moved `dev-libs/newpkg`."""
    env, root = _gu584_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [str(emerge_binary), "--list-sets"],
        capture_output=True, text=True, check=False, env=env,
    )
    _gu584_assert_first_run_updates(r, root)
    assert "\nworld\n" in r.stdout
    assert r.stdout.index("Performing Global Updates") < r.stdout.index("\nworld\n")
    assert (root / "var/lib/portage/world").read_text().splitlines() == [
        "dev-libs/deppkg",
        "dev-libs/newpkg",
    ]


def test_early_action_regen_runs_global_updates_first(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #584: `emerge --regen` on a fresh ROOT runs the global
    updates before regenerating the cache.

    Portage source: `run_action` (`lib/_emerge/actions.py:3933-3960`)
    calls `_global_updates` for every action except
    help/info/sync/version, long before the regen dispatch
    (`:4393-4400`). S0 (host Portage 3.0.83, `emerge --regen` on a
    scratch copy of `fixtures/global-updates`, report `t584.md`): the
    `Performing Global Updates` block with the `1Q-2026..` file line
    and the `@%sSpp###***` progress, then `Regenerating cache
    entries...`; world holds `dev-libs/deppkg` and the moved
    `dev-libs/newpkg`."""
    env, root = _gu584_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [str(emerge_binary), "--regen"],
        capture_output=True, text=True, check=False, env=env,
    )
    _gu584_assert_first_run_updates(r, root)
    assert "Regenerating cache entries..." in r.stdout
    assert r.stdout.index("Performing Global Updates") < r.stdout.index(
        "Regenerating cache entries..."
    )
    assert (root / "var/lib/portage/world").read_text().splitlines() == [
        "dev-libs/deppkg",
        "dev-libs/newpkg",
    ]


def test_early_action_metadata_runs_global_updates_first(
    emerge_binary, tmp_path, fixtures_root
):
    """Backlog #584: `emerge --metadata` on a fresh ROOT runs the global
    updates before the cache header.

    Portage source: `run_action` (`lib/_emerge/actions.py:3933-3960`)
    calls `_global_updates` for every action except
    help/info/sync/version, long before the metadata dispatch
    (`:4387-4392`). S0 (host Portage 3.0.83, `emerge --metadata` on a
    scratch copy of `fixtures/global-updates`, report `t584.md`): the
    `Performing Global Updates` block with the `1Q-2026..` file line
    and the `@%sSpp###***` progress, then `>>> Updating Portage
    cache`; world holds `dev-libs/deppkg` and the moved
    `dev-libs/newpkg`."""
    env, root = _gu584_env(tmp_path, fixtures_root)
    r = subprocess.run(
        [str(emerge_binary), "--metadata"],
        capture_output=True, text=True, check=False, env=env,
    )
    _gu584_assert_first_run_updates(r, root)
    assert ">>> Updating Portage cache" in r.stdout
    assert r.stdout.index("Performing Global Updates") < r.stdout.index(
        ">>> Updating Portage cache"
    )
    assert (root / "var/lib/portage/world").read_text().splitlines() == [
        "dev-libs/deppkg",
        "dev-libs/newpkg",
    ]


def test_autoclean_leaves_a_different_slot_instance_protected(
    emerge_binary, ebuild_binary, tmp_path, fixtures_root
):
    """Backlog #404 (02.346 S11): only an older same-CP+slot instance
    is outdated — an instance in another slot is protected, so the run
    reports no outdated packages and removes nothing.

    Expected rows from the Portage 3.0.82.2 capture
    `LLM/evidence/2026-10-18-404/l/cl05-autoclean-slot-portage.stdout`
    (same recipe as the leftover pin, but the restored 7 entry's
    `SLOT` is edited to `1`: its consolidated `metadata` file is
    deleted with the edit, or Portage keeps serving the stale
    `SLOT=0`, documented in `PROVENANCE.md`)."""
    env, root = _t404_autoclean_env(tmp_path, fixtures_root)
    v7 = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-7.ebuild"
    )
    v8 = str(
        Path(fixtures_root) / "repo-348/app-misc/t348-b-phases/t348-b-phases-8.ebuild"
    )
    r = subprocess.run(
        [str(ebuild_binary), v7, "merge"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (v7, r.stdout, r.stderr)
    saved = tmp_path / "saved7"
    shutil.copytree(root / "var/db/pkg/app-misc/t348-b-phases-7", saved)
    r = subprocess.run(
        [str(ebuild_binary), v8, "merge"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (v8, r.stdout, r.stderr)
    restored = root / "var/db/pkg/app-misc/t348-b-phases-7"
    shutil.copytree(saved, restored)
    (restored / "SLOT").write_text("1\n")
    (restored / "metadata").unlink(missing_ok=True)
    (root / "var/lib/portage").mkdir(parents=True, exist_ok=True)
    (root / "var/lib/portage/world").write_text(
        "app-misc/t348-b-phases\napp-misc/t348-b-phaseslim\n"
    )
    r = subprocess.run(
        [
            str(emerge_binary),
            "--oneshot",
            "--package-moves=n",
            "app-misc/t348-b-phaseslim",
        ],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    lines = r.stdout.splitlines()
    assert ">>> Auto-cleaning packages..." in lines
    assert f">>> Using system located in ROOT tree {root}/" in lines
    assert ">>> No outdated packages were found on your system." in lines
    assert not [ln for ln in lines if ln.startswith(">>> Unmerging")]
    assert restored.is_dir()
    assert (root / "var/db/pkg/app-misc/t348-b-phases-8").is_dir()


def test_ebuild_sources_the_profile_user_and_env_hook_bashrcs_like_portage(
    ebuild_binary, tmp_path
):
    """`/etc/portage/bashrc` (`PORTAGE_BASHRC`), a profile's
    `profile.bashrc` (`PORTAGE_BASHRC_FILES`) and the
    `/etc/portage/env/<cat>/<pn>` hook (`PM_EBUILD_HOOK_DIR`) are sourced
    before every phase (backlog #372). Expected sequence captured with
    host Portage 3.0.82.2 (`ebuild <file> manifest clean compile`, same
    config root; `LLM/evidence/2026-10-18-372-s0/portage-marks.txt` in
    portuale): per phase the profile bashrc first, then the user bashrc,
    then the env hook; the `depend` phase sources only the user bashrc.
    `clean` is not implemented by portuale's `ebuild`, so the compared
    sequence starts at `pretend`."""
    root = tmp_path / "cfg"
    marks = tmp_path / "marks"
    repo = root / "repo"
    profile = repo / "profiles/base"
    (repo / "metadata").mkdir(parents=True)
    profile.mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("bashrcrepo\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (profile / "eapi").write_text("8\n")
    (profile / "make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nIUSE_IMPLICIT="prefix"\n'
    )
    pkg = repo / "dev-util/bashrcprobe"
    pkg.mkdir(parents=True)
    ebuild = pkg / "bashrcprobe-1.ebuild"
    ebuild.write_text(
        'EAPI=8\nDESCRIPTION="bashrc probe"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
    )
    etc = root / "etc/portage"
    (etc / "repos.conf").mkdir(parents=True)
    (etc / "repos.conf/r.conf").write_text(
        f"[DEFAULT]\nmain-repo = bashrcrepo\n[bashrcrepo]\nlocation = {repo}\n"
    )
    (etc / "make.profile").symlink_to(profile)
    (etc / "make.conf").write_text(
        'ACCEPT_KEYWORDS="amd64"\n'
        'FEATURES="-sandbox -usersandbox -network-sandbox -pid-sandbox -ipc-sandbox"\n'
    )
    (etc / "env/dev-util").mkdir(parents=True)
    for path, tag in (
        (etc / "bashrc", "user"),
        (profile / "profile.bashrc", "profile"),
        (etc / "env/dev-util/bashrcprobe", "hook-pn"),
    ):
        path.write_text(f'echo "{tag} ${{EBUILD_PHASE:-none}}" >> {marks}\n')

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "tmp")
    env["DISTDIR"] = str(tmp_path / "dist")
    (tmp_path / "dist").mkdir()
    write_repo_categories(repo)
    result = subprocess.run(
        [str(ebuild_binary), str(ebuild), "compile"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    expected = []
    for phase in ("pretend", "setup", "unpack", "prepare", "configure", "compile"):
        expected += [f"profile {phase}", f"user {phase}", f"hook-pn {phase}"]
    lines = marks.read_text().splitlines()
    # The `depend` phase runs only when the host's depcachedir has no entry
    # for this (fresh) repo path; Portage sources the user bashrc alone there.
    assert [ln for ln in lines if "depend" in ln] in ([], ["user depend"])
    assert [ln for ln in lines if "depend" not in ln] == expected


@pytest.mark.parametrize(
    "argv, line",
    [
        (["--color"], "argument --color: expected one argument"),
        (["--exclude"], "argument --exclude/-X: expected one argument"),
        (["-X"], "argument --exclude/-X: expected one argument"),
        (["-pX"], "argument --exclude/-X: expected one argument"),
        (["--reinstall-atoms"], "argument --reinstall-atoms: expected one argument"),
        (["--useoldpkg-atoms"], "argument --useoldpkg-atoms: expected one argument"),
        (["--rebuild-exclude"], "argument --rebuild-exclude: expected one argument"),
        (["--rebuild-ignore"], "argument --rebuild-ignore: expected one argument"),
        (["--usepkg-exclude"], "argument --usepkg-exclude: expected one argument"),
        (["--usepkg-include"], "argument --usepkg-include: expected one argument"),
        (["--getbinpkg-exclude"], "argument --getbinpkg-exclude: expected one argument"),
        (["--getbinpkg-include"], "argument --getbinpkg-include: expected one argument"),
        (["--buildpkg-exclude"], "argument --buildpkg-exclude: expected one argument"),
        (["--with-bdeps"], "argument --with-bdeps: expected one argument"),
        (["--with-bdeps-auto"], "argument --with-bdeps-auto: expected one argument"),
        (["--autounmask-backtrack"], "argument --autounmask-backtrack: expected one argument"),
        (["--autounmask-use"], "argument --autounmask-use: expected one argument"),
        (["--autounmask-license"], "argument --autounmask-license: expected one argument"),
        (
            ["--rebuilt-binaries-timestamp"],
            "argument --rebuilt-binaries-timestamp: expected one argument",
        ),
        (["--quickpkg-direct"], "argument --quickpkg-direct: expected one argument"),
        (["--quickpkg-direct-root"], "argument --quickpkg-direct-root: expected one argument"),
        (["-jx"], "unrecognized arguments: -x"),
        (["-j2x"], "unrecognized arguments: -2x"),
        (["-jx2"], "unrecognized arguments: -x2"),
        (["-l2x"], "unrecognized arguments: -2x"),
        (["-lx"], "unrecognized arguments: -x"),
        (["-zp"], "unrecognized arguments: -zp"),
        (["-pzv"], "unrecognized arguments: -z"),
    ],
)
def test_emerge_option_errors_are_argparse_lines_like_portage(emerge_binary, argv, line):
    """Backlog #405 (b)(c): an option missing its value, or a malformed `-j`/`-l`
    cluster, prints Portage's argparse line and exits 2. Expected values captured
    on Portage 3.0.82.2 / Python 3.14.8 (`LLM/evidence/2026-10-18-405-s0/compare.txt`
    in portuale: last stderr line and rc of `emerge <argv>` on both PMs). Portage
    also prints a `usage:` block whose option order is hash-random; portuale omits
    it (the 347-USG cut), so only the last line is compared with Portage and the
    whole stderr is pinned here."""
    result = subprocess.run(
        [str(emerge_binary), *argv], capture_output=True, text=True, check=False
    )
    assert result.returncode == 2
    assert result.stderr == f"emerge: error: {line}\n"


def _fetchonly_root(tmp_path):
    """The throwaway config root of backlog #401's oracle: one package whose single
    distfile is fetched by a `FETCHCOMMAND` that copies a local file, so no network."""
    root = tmp_path / "cfg"
    repo = root / "repo"
    profile = repo / "profiles/base"
    pkg = repo / "dev-util/fetchprobe"
    for d in (repo / "metadata", profile, pkg, root / "etc/portage/repos.conf", tmp_path / "src"):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("fetchrepo\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (profile / "eapi").write_text("8\n")
    (profile / "make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nIUSE_IMPLICIT="prefix"\n'
    )
    (root / "etc/portage/make.profile").symlink_to(profile)
    (root / "etc/portage/repos.conf/r.conf").write_text(
        f"[DEFAULT]\nmain-repo = fetchrepo\n[fetchrepo]\nlocation = {repo}\n"
    )
    (root / "etc/portage/make.conf").write_text(
        'ACCEPT_KEYWORDS="amd64"\n'
        'FEATURES="-news -sandbox -usersandbox -network-sandbox -pid-sandbox -ipc-sandbox -userpriv"\n'
        'GENTOO_MIRRORS=""\n'
    )
    (pkg / "fetchprobe-1.ebuild").write_text(
        'EAPI=8\nDESCRIPTION="fetch probe"\n'
        'SRC_URI="https://example.invalid/probe-1.tar.gz"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    # Manifest generated by Portage's `ebuild manifest` for the 14-byte payload below.
    (pkg / "Manifest").write_text(
        "DIST probe-1.tar.gz 14 BLAKE2B ba6f1169d8188dc6b3c462e9533399b0d794e72dc71aa82e93f3"
        "991c5849d25426e2635df655e0a52b0c1935544383af2bd13e7a12fddef012bd5bbdf9695c86 SHA512 "
        "695f4a1cdbacda06507284adf4ba71649fbd0d1b85ae767ff5d5f9fad6d53cc17ea0a2fd27f7bba0c1111"
        "d6910bec1576c9bfecafa5c5a371ecbab3a4c4b5f7b\n"
    )
    (tmp_path / "src/probe-1.tar.gz").write_text("probe payload\n")
    (tmp_path / "root").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    write_repo_categories(repo)
    return root


_FETCHONLY_LISTING = (
    "\nThese are the packages that would be fetched, in order:\n\n"
    "Calculating dependencies ... done!\n"
    "Dependency resolution took 0.00 s (backtrack: 0/20).\n\n\n"
    "https://example.invalid/probe-1.tar.gz \n"
)


@pytest.mark.parametrize(
    "argv, ok",
    [
        (["-pf"], True),
        (["-pF"], True),
        (["-pfv"], True),
        (["-f"], True),
        (["-F"], True),
        (["-f"], False),
        (["--keep-going", "-f"], False),
    ],
)
def test_emerge_fetchonly_matches_portage(emerge_binary, tmp_path, argv, ok):
    """Backlog #401: `--fetchonly`/`--fetch-all-uri`. `-p` lists the candidate URIs after
    the `fetched` header with no merge rows; a real run prints `>>> Fetching (i of n)`,
    the download, and exits 1 with `>>> Failed to emerge` when the fetch fails, leaving
    the vdb alone. Every expected byte was captured from Portage 3.0.82.2 on this very
    root (`LLM/evidence/2026-10-18-401-s0/portage-cells.txt` in portuale), modulo the
    wall-clock seconds fixed to 0.00 by `PORTUALE_DETERMINISTIC` (both the `Fetching` and the `Failed to
    emerge` lines carry Portage's trailing `/` on `ROOT` since backlog #566 and
    #574).

    Fetch-only still creates the empty vdb dir: Portage takes the vdb
    lock on every gated run including fetch (`_global_updates.py:42-46`)
    and the lock ensures its directory (`dbapi/vartree.py:460-477`,
    `_dbroot` at `:410`). No entries, no world, no `mtimedb` (this repo
    carries no `profiles/updates`, and fetch paths save no resume list)."""
    root = _fetchonly_root(tmp_path)
    cmd = "cp {src} \"${{DISTDIR}}/${{FILE}}\"".format(src=tmp_path / "src/probe-1.tar.gz")
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
        ROOT=str(tmp_path / "root"),
        DISTDIR=str(tmp_path / "dist"),
        FETCHCOMMAND=cmd if ok else "/bin/false ${FILE}",
        RESUMECOMMAND=cmd if ok else "/bin/false ${FILE}",
    )
    (tmp_path / "dist").mkdir(exist_ok=True)
    result = subprocess.run(
        [str(emerge_binary), *argv, "dev-util/fetchprobe"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    root_dir = str(tmp_path / "root")
    header = (
        "Calculating dependencies ... done!\n"
        "Dependency resolution took 0.00 s (backtrack: 0/20).\n\n\n"
    )
    fetching = f">>> Fetching (1 of 1) dev-util/fetchprobe-1::fetchrepo for {root_dir}/\n"
    downloading = ">>> Downloading 'https://example.invalid/probe-1.tar.gz'\n"
    if argv[0].startswith("-p"):
        assert result.returncode == 0
        assert result.stdout == _FETCHONLY_LISTING
        assert result.stderr == ""
        assert list((tmp_path / "dist").iterdir()) == []
    elif ok:
        assert result.returncode == 0
        verify = (
            " * probe-1.tar.gz BLAKE2B SHA512 size ;-) ..."
            + " " * (80 - len("probe-1.tar.gz BLAKE2B SHA512 size ;-) ...") - 3 - 7)
            + "[ ok ]\n"
        )
        assert result.stdout == header + fetching + downloading + verify
        assert result.stderr == ""
        assert (tmp_path / "dist/probe-1.tar.gz").read_text() == "probe payload\n"
    else:
        assert result.returncode == 1
        assert result.stdout == (
            header + fetching + downloading + f"\n>>> Failed to emerge dev-util/fetchprobe-1 for {root_dir}/\n"
        )
        summary = (
            " * \n * The following package has failed to build, install, or execute postinst:\n"
            " * \n"
            f" *  (dev-util/fetchprobe-1:0/0::fetchrepo, ebuild scheduled for merge to '{root_dir}')\n"
            " * \n"
        )
        assert result.stderr == "!!! Couldn't download 'probe-1.tar.gz'. Aborting.\n" + (
            summary if "--keep-going" in argv else ""
        )
    # Fetch-only never writes vdb entries, the world file or the resume
    # list -- but the run takes the vdb lock, which ensures the (empty)
    # vdb dir on both managers (see the docstring).
    assert (tmp_path / "root/var/db/pkg").is_dir()
    assert list((tmp_path / "root/var/db/pkg").iterdir()) == []
    assert not (tmp_path / "root/var/cache").exists()
    assert not (tmp_path / "root/var/lib").exists()


def _fetchonly_extra_packages(root):
    """Backlog #415's oracle packages on top of `_fetchonly_root`: a `RESTRICT=fetch`
    one and one with a USE-conditional second distfile (the Manifest lines are those
    of the 14-byte payload, reused for the 3-byte `extra` file: Portage lists without
    checking sizes)."""
    repo = root / "repo"
    manifest = (repo / "dev-util/fetchprobe/Manifest").read_text()
    for name, extra, body in (
        ("fetchrestrict", "", 'RESTRICT="fetch"\n'),
        (
            "fetchcond",
            "DIST extra-1.tar.gz 3 " + manifest.split(" ", 3)[3],
            'IUSE="flag"\n',
        ),
    ):
        pkg = repo / "dev-util" / name
        pkg.mkdir(parents=True)
        src = "https://example.invalid/probe-1.tar.gz"
        if name == "fetchcond":
            src += " flag? ( https://example.invalid/extra-1.tar.gz )"
        (pkg / f"{name}-1.ebuild").write_text(
            f'EAPI=8\nDESCRIPTION="x"\nSRC_URI="{src}"\n{body}SLOT="0"\nKEYWORDS="amd64"\n'
        )
        (pkg / "Manifest").write_text(manifest + extra)


@pytest.mark.parametrize(
    "argv, atom, features, rc, stdout_tail, stderr",
    [
        (
            ["-pf"],
            "dev-util/fetchrestrict",
            "",
            1,
            "\n\n\n\n>>> Failed to emerge dev-util/fetchrestrict-1 for {root}/\n"
            "\n * Messages for package dev-util/fetchrestrict-1 merged to {root}/:\n\n"
            " * The following files cannot be fetched for fetchrestrict:\n"
            " *    probe-1.tar.gz\n",
            "\n!!! dev-util/fetchrestrict-1 has fetch restriction turned on.\n"
            "!!! This probably means that this ebuild's files must be downloaded\n"
            "!!! manually.  See the comments in the ebuild for more information.\n\n"
            " * The following files cannot be fetched for fetchrestrict:\n"
            " *    probe-1.tar.gz\n",
        ),
        (
            ["-f"],
            "dev-util/fetchrestrict",
            "",
            1,
            "\n\n>>> Fetching (1 of 1) dev-util/fetchrestrict-1::fetchrepo for {root}/\n"
            "\n>>> Failed to emerge dev-util/fetchrestrict-1 for {root}/\n"
            "\n * Messages for package dev-util/fetchrestrict-1 merged to {root}/:\n\n"
            " * The following files cannot be fetched for fetchrestrict:\n"
            " *    probe-1.tar.gz\n",
            "\n!!! dev-util/fetchrestrict-1 has fetch restriction turned on.\n"
            "!!! This probably means that this ebuild's files must be downloaded\n"
            "!!! manually.  See the comments in the ebuild for more information.\n\n"
            " * The following files cannot be fetched for fetchrestrict:\n"
            " *    probe-1.tar.gz\n",
        ),
        (
            ["-pf"],
            "dev-util/fetchcond",
            "mirror",
            0,
            "https://example.invalid/probe-1.tar.gz \n\nhttps://example.invalid/extra-1.tar.gz \n",
            "",
        ),
        (["-pf"], "dev-util/fetchcond", "", 0, "https://example.invalid/probe-1.tar.gz \n", ""),
    ],
)
def test_emerge_fetchonly_restrict_fetch_and_mirror_match_portage(
    emerge_binary, tmp_path, argv, atom, features, rc, stdout_tail, stderr
):
    """Backlog #415 (b)(c): `RESTRICT=fetch` prints Portage's `has fetch restriction
    turned on` notice (not `Couldn't download`), runs `pkg_nofetch`, exits 1 with the
    `Failed to emerge` block even under `-p`, and lists no URI; `FEATURES=mirror` makes
    the listing as `--fetch-all-uri` does. Captured on Portage 3.0.82.2 with the
    same root (`LLM/evidence/2026-10-19-b415/` in portuale: `setup.sh`, `cells.sh`),
    modulo the cuts the other fetchonly pin names (the `Fetching`,
    `Failed to emerge` and `merged to` lines all carry the trailing `/` on
    `ROOT` since backlog #566 and #574); the `Messages for package` block
    after `Failed to emerge` is `pkg_nofetch`'s elog summary (backlog #422)."""
    root = _fetchonly_root(tmp_path)
    _fetchonly_extra_packages(root)
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
        ROOT=str(tmp_path / "root"),
        DISTDIR=str(tmp_path / "dist"),
        NOCOLOR="yes",
        # Only the echo module: the default `save_summary` would write under <root>/var/log.
        PORTAGE_ELOG_SYSTEM="echo",
    )
    if features:
        env["FEATURES"] = features
    (tmp_path / "dist").mkdir(exist_ok=True)
    result = subprocess.run(
        [str(emerge_binary), *argv, atom],
        capture_output=True, text=True, check=False, env=env, stdin=subprocess.DEVNULL,
    )
    assert result.returncode == rc, (result.stdout, result.stderr)
    assert result.stdout.endswith(stdout_tail.format(root=tmp_path / "root")), result.stdout
    assert result.stderr == stderr
    # As in the fetchonly pin above: the vdb lock ensures the empty vdb
    # dir on both managers; nothing else is written (no entries, no
    # world, no `mtimedb`).
    assert list((tmp_path / "root/var/db/pkg").iterdir()) == []
    assert not (tmp_path / "root/var/cache").exists()
    assert not (tmp_path / "root/var/lib").exists()


@pytest.mark.parametrize("argv", [["--resume", "-f"], ["--resume", "-pf"]])
def test_emerge_resume_fetchonly_fetches_without_merging_like_portage(
    emerge_binary, tmp_path, argv
):
    """Backlog #415 (d): `--resume --fetchonly` fetches the saved list and merges
    nothing (`-p` lists the URIs); the saved resume list stays. portuale used to
    run the whole merge. Expected bytes captured on Portage 3.0.82.2
    (`LLM/evidence/2026-10-19-b415/resume-portage.txt` in portuale), modulo the
    wall-clock seconds fixed to 0.00 by `PORTUALE_DETERMINISTIC` and the colour of
    the verify line (`NOCOLOR=yes` here) — the trailing `/` Portage puts on
    `ROOT` now matches since backlog #566."""
    root = _fetchonly_root(tmp_path)
    good = "cp {src} \"${{DISTDIR}}/${{FILE}}\"".format(src=tmp_path / "src/probe-1.tar.gz")
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
        ROOT=str(tmp_path / "root"),
        DISTDIR=str(tmp_path / "dist"),
        NOCOLOR="yes",
    )
    (tmp_path / "dist").mkdir(exist_ok=True)

    def run(args, cmd):
        return subprocess.run(
            [str(emerge_binary), *args],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
            env={**env, "FETCHCOMMAND": cmd, "RESUMECOMMAND": cmd},
        )

    seed = run(["dev-util/fetchprobe"], "/bin/false ${FILE}")
    assert seed.returncode == 1
    saved = (tmp_path / "root/var/cache/edb/mtimedb").read_bytes()
    result = run(argv, good)
    assert result.returncode == 0, (result.stdout, result.stderr)
    head = "Calculating dependencies ... done!\nDependency resolution took 0.00 s.\n\n*** Resuming merge...\n"
    if "-pf" in argv:
        assert result.stdout == (
            "\nThese are the packages that would be fetched, in order:\n\n"
            + head + "\nhttps://example.invalid/probe-1.tar.gz \n"
        )
        assert list((tmp_path / "dist").iterdir()) == []
    else:
        verify = (
            " * probe-1.tar.gz BLAKE2B SHA512 size ;-) ..."
            + " " * (80 - len("probe-1.tar.gz BLAKE2B SHA512 size ;-) ...") - 3 - 7)
            + "[ ok ]\n"
        )
        root_dir = tmp_path / "root"
        assert result.stdout == (
            head + f"\n>>> Fetching (1 of 1) dev-util/fetchprobe-1::fetchrepo for {root_dir}/\n"
            ">>> Downloading 'https://example.invalid/probe-1.tar.gz'\n" + verify
        )
        assert (tmp_path / "dist/probe-1.tar.gz").is_file()
    assert result.stderr == ""
    assert (tmp_path / "root/var/cache/edb/mtimedb").read_bytes() == saved
    # The resume run fetches without merging: the vdb lock ensures the
    # empty vdb dir on both managers (see the fetchonly pin), and no
    # entries land.
    assert list((tmp_path / "root/var/db/pkg").iterdir()) == []


def test_direct_ebuild_merge_refuses_an_image_path_with_a_line_ending(
    emerge_binary, tmp_path
):
    """Backlog #380: Portage scans the image before copying and refuses a
    package that installs a file whose name holds `\\n` or `\\r`
    (`vartree.py` `paths_with_newlines`). Expected stdout, rc 1 and the
    untouched root are Portage 3.0.82.2's: portuale
    `LLM/evidence/2026-10-18-380/portage-file.txt` (`ebuild … merge` of a
    package installing `a\\nb` and `c\\rd`; `NOCOLOR=yes` pins the plain
    ` * ` shape)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["NOCOLOR"] = "yes"

    ebuild = str(
        Path(FIXTURES_ROOT)
        / "repo/dev-libs/lineendingpkg/lineendingpkg-1.0.ebuild"
    )
    ebuild_link = tmp_path / "ebuild"
    ebuild_link.symlink_to(Path(emerge_binary).resolve())
    r = subprocess.run(
        [str(ebuild_link), ebuild, "merge"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert r.stdout.splitlines()[-6:] == [
        " * This package installs one or more files containing line ending characters:",
        " * ",
        " * \t/usr/share/lineendingtest/two\\nlines",
        " * ",
        " * package dev-libs/lineendingpkg-1.0 NOT merged",
        " * ",
    ]
    assert not (root / "var/db/pkg/dev-libs/lineendingpkg-1.0").exists()
    assert not (root / "usr/share/lineendingtest").exists()


@pytest.mark.parametrize(
    "formats, expected",
    [
        ("", ["profile", "userprofile", "wild", "slot", "exact"]),
        (
            "profile-formats = profile-bashrcs\n",
            ["profile", "gated", "userprofile", "wild", "slot", "exact"],
        ),
    ],
)
def test_ebuild_sources_package_bashrc_by_atom_specificity_like_portage(
    ebuild_binary, tmp_path, formats, expected
):
    """`package.bashrc` (backlog #413): per profile node whose `profile-formats`
    name `profile-bashrcs` (the user profile `/etc/portage/profile` always),
    the files of the atoms matching the package are sourced after that node's
    `profile.bashrc`, least specific atom first, whatever the order in the
    file. Expected sequence captured with host Portage 3.0.82.2 (`ebuild <file>
    compile`, same config root; `LLM/evidence/2026-10-19-b413/` in portuale:
    `probe.py`, both PMs, with and without the format). Without the format the
    repo profile's `package.bashrc` is ignored."""
    root = tmp_path / "cfg"
    marks = tmp_path / "marks"
    repo = root / "repo"
    profile = repo / "profiles/base"
    (repo / "metadata").mkdir(parents=True)
    profile.mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("bashrcrepo\n")
    (repo / "metadata/layout.conf").write_text(
        "masters =\nthin-manifests = true\n" + formats
    )
    (profile / "eapi").write_text("8\n")
    (profile / "make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nIUSE_IMPLICIT="prefix"\n'
    )
    pkg = repo / "dev-util/bashrcprobe"
    pkg.mkdir(parents=True)
    ebuild = pkg / "bashrcprobe-1.ebuild"
    ebuild.write_text(
        'EAPI=8\nDESCRIPTION="p"\nSLOT="0"\nKEYWORDS="amd64"\nS="${WORKDIR}"\n'
    )
    etc = root / "etc/portage"
    (etc / "repos.conf").mkdir(parents=True)
    (etc / "repos.conf/r.conf").write_text(
        f"[DEFAULT]\nmain-repo = bashrcrepo\n[bashrcrepo]\nlocation = {repo}\n"
    )
    (etc / "make.profile").symlink_to(profile)
    (etc / "make.conf").write_text(
        'ACCEPT_KEYWORDS="amd64"\n'
        'FEATURES="-sandbox -usersandbox -network-sandbox -pid-sandbox -ipc-sandbox"\n'
    )
    user = etc / "profile"
    (user / "bashrc").mkdir(parents=True)
    (user / "package.bashrc").write_text(
        "=dev-util/bashrcprobe-1 exact\ndev-util/bashrcprobe slot\n"
        "dev-util/* wild\nsys-apps/other nomatch\n"
    )
    (profile / "bashrc").mkdir()
    (profile / "package.bashrc").write_text("dev-util/bashrcprobe gated\n")
    for path, tag in (
        (user / "bashrc/exact", "exact"),
        (user / "bashrc/slot", "slot"),
        (user / "bashrc/wild", "wild"),
        (user / "bashrc/nomatch", "nomatch"),
        (user / "profile.bashrc", "userprofile"),
        (profile / "profile.bashrc", "profile"),
        (profile / "bashrc/gated", "gated"),
    ):
        path.write_text(f'echo "{tag} ${{EBUILD_PHASE:-none}}" >> {marks}\n')

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "tmp")
    env["DISTDIR"] = str(tmp_path / "dist")
    (tmp_path / "dist").mkdir()
    write_repo_categories(repo)
    result = subprocess.run(
        [str(ebuild_binary), str(ebuild), "compile"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 0, result.stderr
    seen = [
        ln.split()[0]
        for ln in marks.read_text().splitlines()
        if ln.endswith(" compile")
    ]
    assert seen == expected


def _serve_dir(directory):
    """Serves `directory` over loopback HTTP on a free port; returns `(server, port)`."""
    import functools
    import http.server
    import threading

    class _Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(_Quiet, directory=str(directory))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def test_emerge_fetchonly_getbinpkg_lists_and_downloads_the_remote_binary_like_portage(
    emerge_binary, tmp_path
):
    """Backlog #424: `-f --getbinpkg` downloads a remote binary into its binrepo's
    `location` and `-pf` lists its URI (nothing once it is there); a binary already
    downloaded is still verified. Expected bytes captured on Portage 3.0.82.2 with the
    same index and fixture binary (`LLM/evidence/2026-10-19-b424/` in portuale:
    `setup.sh`, `cells.sh`), modulo the cuts the other fetchonly pins name (the
    `Fetching`-line trailing `/` on `ROOT` now matches since backlog #566); the wget
    progress block is portuale's own `wget` output (Portage ran its `FETCHCOMMAND`).
    Portage 3.0.83-r1 refuses a remote binary without both size and checksum (backlog
    #501), so the index record carries an `MD5` and the verify line names `MD5 size`."""
    import hashlib
    import shutil

    root = _fetchonly_root(tmp_path)
    (root / "repo/profiles/categories").write_text("dev-util\ndev-libs\n")
    binhost = tmp_path / "binhost"
    (binhost / "dev-libs").mkdir(parents=True)
    binary = binhost / "dev-libs/gpkgreadpkg-1.0.gpkg.tar"
    shutil.copy(Path(FIXTURES_ROOT) / "pkgdir/dev-libs/gpkgreadpkg-1.0.gpkg.tar", binary)
    (binhost / "Packages").write_text(
        "TIMESTAMP: 1\nVERSION: 0\nPACKAGES: 1\n\nBUILD_ID: 1\n"
        "CPV: dev-libs/gpkgreadpkg-1.0\nDEFINED_PHASES: -\nEAPI: 8\nKEYWORDS: amd64\n"
        "MTIME: 1000\nBUILD_TIME: 1000\nPATH: dev-libs/gpkgreadpkg-1.0.gpkg.tar\n"
        f"REPO: fetchrepo\nSIZE: {binary.stat().st_size}\n"
        f"MD5: {hashlib.md5(binary.read_bytes()).hexdigest()}\nSLOT: 0\nUSE:\n"
    )
    server, port = _serve_dir(binhost)
    try:
        location = tmp_path / "binrepo"
        (root / "etc/portage/binrepos.conf").write_text(
            f"[tmpbinhost]\nsync-uri = http://127.0.0.1:{port}\npriority = 1\n"
            f"location = {location}\n"
        )
        with (root / "etc/portage/make.conf").open("a") as conf:
            conf.write(
                f'PKGDIR="{tmp_path / "pkgdir"}"\nPORTAGE_TRUST_HELPER="/bin/true"\n'
                'FEATURES="${FEATURES} binpkg-ignore-signature -binpkg-request-signature"\n'
            )
        env = dict(os.environ)
        env.update(
            PORTAGE_CONFIGROOT=str(root),
            PORTAGE_TMPDIR=str(tmp_path / "tmp"),
            ROOT=str(tmp_path / "root"),
            DISTDIR=str(tmp_path / "dist"),
            NOCOLOR="yes",
        )

        def run(*argv):
            return subprocess.run(
                [str(emerge_binary), *argv, "dev-libs/gpkgreadpkg"],
                capture_output=True, text=True, check=False, env=env,
                stdin=subprocess.DEVNULL,
            )

        listing = (
            "\nThese are the packages that would be fetched, in order:\n\n"
            "Calculating dependencies ... done!\n"
            "Dependency resolution took 0.00 s (backtrack: 0/20).\n\n\n"
        )
        uri = f"http://127.0.0.1:{port}/dev-libs/gpkgreadpkg-1.0.gpkg.tar\n"
        result = run("-pf", "--getbinpkg")
        assert result.returncode == 0, result.stderr
        assert result.stdout == listing + uri
        assert not location.exists()

        header = (
            "Calculating dependencies ... done!\n"
            "Dependency resolution took 0.00 s (backtrack: 0/20).\n\n\n"
            f">>> Fetching (1 of 1) dev-libs/gpkgreadpkg-1.0::fetchrepo for {tmp_path / 'root'}/\n"
        )
        verify = (
            " * gpkgreadpkg-1.0.gpkg.tar MD5 size ;-) ..."
            + " " * (80 - len("gpkgreadpkg-1.0.gpkg.tar MD5 size ;-) ...") - 3 - 7)
            + "[ ok ]\n"
        )
        result = run("-f", "--getbinpkg")
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(header)
        assert result.stdout.endswith(verify)
        assert (location / "dev-libs/gpkgreadpkg-1.0.gpkg.tar").read_bytes() == binary.read_bytes()

        # Already downloaded: verified again, not fetched again, and not listed.
        result = run("-f", "--getbinpkgonly")
        assert result.returncode == 0, result.stderr
        assert result.stdout == header + verify
        result = run("-pf", "--getbinpkg")
        assert result.returncode == 0, result.stderr
        assert result.stdout == listing[:-1]
    finally:
        server.shutdown()
        server.server_close()


def test_emerge_fetchonly_getbinpkg_runs_fetchcommand_and_names_every_digest(
    emerge_binary, tmp_path
):
    """Backlog #428: a remote binary is downloaded by the configured `FETCHCOMMAND`
    (`DISTDIR` = the download directory, `FILE` = `<name>.partial`, renamed once
    verified), into `<EPREFIX>/var/cache/binhost/<name>` when the `binrepos.conf` section
    has no `location` (the test sets EPREFIX to the root via PORTAGE_OVERRIDE_EPREFIX), and the verify line names every checksum of the index record plus
    `size` (`MD5 SHA1 size`). Expected values from Portage 3.0.82.2 with the same index
    (`LLM/evidence/2026-10-20-b428/` in portuale: `setup.sh`, `cells.sh`, `f-fetchcommand`);
    the default `location` is rooted at `EPREFIX` in both (backlog #436 (b)), and
    the `Fetching`-line trailing `/` on `ROOT` now matches since backlog #566."""
    import hashlib
    import shutil

    root = _fetchonly_root(tmp_path)
    (root / "repo/profiles/categories").write_text("dev-util\ndev-libs\n")
    binhost = tmp_path / "binhost"
    (binhost / "dev-libs").mkdir(parents=True)
    binary = binhost / "dev-libs/gpkgreadpkg-1.0.gpkg.tar"
    shutil.copy(Path(FIXTURES_ROOT) / "pkgdir/dev-libs/gpkgreadpkg-1.0.gpkg.tar", binary)
    data = binary.read_bytes()
    (binhost / "Packages").write_text(
        "TIMESTAMP: 1\nVERSION: 0\nPACKAGES: 1\n\nBUILD_ID: 1\n"
        "CPV: dev-libs/gpkgreadpkg-1.0\nDEFINED_PHASES: -\nEAPI: 8\nKEYWORDS: amd64\n"
        "MTIME: 1000\nBUILD_TIME: 1000\nPATH: dev-libs/gpkgreadpkg-1.0.gpkg.tar\n"
        f"REPO: fetchrepo\nSIZE: {len(data)}\nMD5: {hashlib.md5(data).hexdigest()}\n"
        f"SHA1: {hashlib.sha1(data).hexdigest()}\nSLOT: 0\nUSE:\n"
    )
    marker = tmp_path / "fetchcommand.log"
    script = tmp_path / "fc.sh"
    script.write_text(
        f'#!/bin/bash\necho "$1 $2" >> {marker}\nexec wget -q -O "$1/$2" "$3"\n'
    )
    script.chmod(0o755)
    server, port = _serve_dir(binhost)
    try:
        (root / "etc/portage/binrepos.conf").write_text(
            f"[tmpbinhost]\nsync-uri = http://127.0.0.1:{port}\npriority = 1\n"
        )
        with (root / "etc/portage/make.conf").open("a") as conf:
            conf.write(
                f'PKGDIR="{tmp_path / "pkgdir"}"\nPORTAGE_TRUST_HELPER="/bin/true"\n'
                'FEATURES="${FEATURES} binpkg-ignore-signature -binpkg-request-signature"\n'
            )
        env = dict(os.environ)
        env.update(
            FETCHCOMMAND=f"{script} ${{DISTDIR}} ${{FILE}} ${{URI}}",
            RESUMECOMMAND=f"{script} ${{DISTDIR}} ${{FILE}} ${{URI}}",
            PORTAGE_CONFIGROOT=str(root),
            PORTAGE_TMPDIR=str(tmp_path / "tmp"),
            ROOT=str(tmp_path / "root"),
            PORTAGE_OVERRIDE_EPREFIX=str(tmp_path / "root"),
            DISTDIR=str(tmp_path / "dist"),
            NOCOLOR="yes",
        )
        result = subprocess.run(
            [str(emerge_binary), "-f", "--getbinpkg", "dev-libs/gpkgreadpkg"],
            capture_output=True, text=True, check=False, env=env, stdin=subprocess.DEVNULL,
        )
        assert result.returncode == 0, result.stderr
        name = "gpkgreadpkg-1.0.gpkg.tar MD5 SHA1 size ;-) ..."
        assert result.stdout == (
            "Calculating dependencies ... done!\n"
            "Dependency resolution took 0.00 s (backtrack: 0/20).\n\n\n"
            f">>> Fetching (1 of 1) dev-libs/gpkgreadpkg-1.0::fetchrepo for {tmp_path / 'root'}/\n"
            f" * {name}" + " " * (80 - len(name) - 3 - 7) + "[ ok ]\n"
        )
        cache = tmp_path / "root/var/cache/binhost/tmpbinhost/dev-libs"
        assert (cache / "gpkgreadpkg-1.0.gpkg.tar").read_bytes() == data
        assert not (cache / "gpkgreadpkg-1.0.gpkg.tar.partial").exists()
        assert marker.read_text() == f"{cache} gpkgreadpkg-1.0.gpkg.tar.partial\n"
        assert not (tmp_path / "pkgdir").exists() or not list((tmp_path / "pkgdir").rglob("*.gpkg.tar"))

        # Backlog #436 (a)(c)(d)(e):
        # (a) binrepos.conf per-repo `fetchcommand` overrides global FETCHCOMMAND;
        # (d) PORTAGE_CHECKSUM_FILTER="-md5" filters MD5 out of `MD5 SHA1 size` -> `SHA1 size`;
        # (e) cached index with equal TIMESTAMP prints `[tmpbinhost] Local copy of remote index is up-to-date and will be used.` on stderr;
        # (c) `--quiet` suppresses the verify line on the binary merge path.
        (cache / "gpkgreadpkg-1.0.gpkg.tar").unlink()
        repo_marker = tmp_path / "repo_fc.log"
        repo_script = tmp_path / "repo_fc.sh"
        repo_script.write_text(
            f'#!/bin/bash\necho "REPO-FC $1 $2" >> {repo_marker}\nexec wget -q -O "$1/$2" "$3"\n'
        )
        repo_script.chmod(0o755)
        (root / "etc/portage/binrepos.conf").write_text(
            f"[tmpbinhost]\nsync-uri = http://127.0.0.1:{port}\npriority = 1\n"
            f"fetchcommand = {repo_script} ${{DISTDIR}} ${{FILE}} ${{URI}}\n"
        )
        env2 = {
            **env,
            "FETCHCOMMAND": "/bin/false ${FILE}",
            "PORTAGE_CHECKSUM_FILTER": "-md5",
        }
        r2 = subprocess.run(
            [str(emerge_binary), "-f", "--getbinpkg", "dev-libs/gpkgreadpkg"],
            capture_output=True, text=True, check=False, env=env2, stdin=subprocess.DEVNULL,
        )
        assert r2.returncode == 0, (r2.stdout, r2.stderr)
        assert repo_marker.read_text() == f"REPO-FC {cache} gpkgreadpkg-1.0.gpkg.tar.partial\n"
        filtered_name = "gpkgreadpkg-1.0.gpkg.tar SHA1 size ;-) ..."
        assert (
            f" * {filtered_name}" + " " * (80 - len(filtered_name) - 3 - 7) + "[ ok ]\n"
        ) in r2.stdout
        assert (
            "[tmpbinhost] Local copy of remote index is up-to-date and will be used.\n"
            in r2.stderr
        )

        # (c) Binary merge under `--quiet` suppresses the verify line.
        (cache / "gpkgreadpkg-1.0.gpkg.tar").unlink()
        r3 = subprocess.run(
            [str(emerge_binary), "-q", "--getbinpkgonly", "dev-libs/gpkgreadpkg"],
            capture_output=True, text=True, check=False, env=env2, stdin=subprocess.DEVNULL,
        )
        assert ";-) ..." not in r3.stdout
    finally:
        server.shutdown()
        server.server_close()


def test_emerge_keep_going_endgame_matches_portage(emerge_binary, tmp_path):
    """Backlog #426: a failed source build under `--keep-going`, serial and
    foreground. Sections and order captured on Portage 3.0.82.2
    (`LLM/evidence/2026-10-19-b423/portage.txt`, cell `kg-bad-good-top`, portuale
    repo): the `Failed to emerge` block, `*** Resuming merge...` with the re-plan
    notice, the `dropped because` notice, the counter restarting at `(1 of 1)`, the
    elog `Messages for package` blocks of the failed and the dropped package, the
    stderr list of failed packages, and a `world` that holds only what merged. Cut
    here: timings and `Verifying ebuild manifests`. Every `ROOT` line carries
    Portage's trailing `/` since backlog #566/#574, including the
    `--keep-going: … dropped because` line since backlog #622 (Portage
    `Scheduler.py:2743-2749` prints `pkg.root`, which always carries the slash
    via `set_root_override`)."""
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["NOCOLOR"] = "yes"
    result = subprocess.run(
        [str(emerge_binary), "--keep-going", "dev-libs/schedbaddep", "dev-libs/schedok"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert result.returncode == 1
    import textwrap

    out = result.stdout
    log = tmp_path / "portage-tmpdir/portage/dev-libs/schedbad-1.0/temp/build.log"
    # Portage wraps the notice at 75 columns (`textwrap.wrap`, Scheduler.py).
    dropped = "".join(
        f" * {line}\n"
        for line in textwrap.wrap(
            f"emerge --keep-going: dev-libs/schedbaddep-1.0 for {root}/ dropped because"
            " it requires dev-libs/schedbad",
            75,
        )
    )
    sections = [
        f"\n>>> Failed to emerge dev-libs/schedbad-1.0 for {root}/, Log file:\n\n>>>  '{log}'\n",
        "*** Resuming merge...\nCalculating dependencies ... done!\nDependency resolution took 0.00 s.\n\n",
        dropped,
        f">>> Emerging (1 of 1) dev-libs/schedok-1.0::testrepo for {root}/\n",
        f"\n * Messages for package dev-libs/schedbad-1.0 merged to {root}/:\n\n"
        " * ERROR: dev-libs/schedbad-1.0::testrepo failed (install phase):\n",
        f"\n * Messages for package dev-libs/schedbaddep-1.0 merged to {root}/:\n\n" + dropped,
    ]
    pos = 0
    for section in sections:
        at = out.find(section, pos)
        assert at >= 0, (section, out)
        pos = at + len(section)
    assert result.stderr == (
        " * \n * The following 2 packages have failed to build, install, or execute\n"
        " * postinst:\n * \n"
        f" *  (dev-libs/schedbad-1.0:0/0::testrepo, ebuild scheduled for merge to '{root}'), Log file:\n"
        f" *   '{log}'\n"
        f" *  (dev-libs/schedbaddep-1.0:0/0::testrepo, ebuild scheduled for merge to '{root}')\n"
        " * \n"
    )
    for text in ("The resume list contains", "emerge: ", "last lines of"):
        assert text not in result.stdout + result.stderr
    world = (root / "var/lib/portage/world").read_text().split()
    assert "dev-libs/schedok" in world
    assert "dev-libs/schedbad" not in world and "dev-libs/schedbaddep" not in world


def test_emerge_keep_going_resume_checks_the_installed_copy_fully(
    emerge_binary, tmp_path
):
    """Backlog #987: under `--keep-going`, a dependent of the failed upgrade is
    kept only if an installed copy fully meets its atom (version, slot and
    sub-slot, USE deps, repo), as Portage's `_resume_depgraph` asks
    `_select_pkg_from_installed(root, atom)`.

    Expected values from the Portage 3.0.83 capture
    `LLM/evidence/02.987/s0.md` (portuale repo): `p987fail-1.1` fails in
    `src_compile`, so `p987sub` (`dev-libs/p987fail:0/2`) and `p987use`
    (`dev-libs/p987fail[flag]`) are dropped against the installed 0/1 copy,
    while `p987def` (`dev-libs/p987fail[flag(+)]`, met by the USE default) and
    `p987ok` (`>=dev-libs/p987fail-1`) merge. The charter ("the user does not
    lose work") is why a dependent that the installed copy cannot serve must not
    stay in the plan.
    """
    import shutil
    import textwrap

    root = tmp_path / "root"
    shutil.copytree(
        Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore()
    )
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "portage-tmpdir")
    env["NOCOLOR"] = "yes"
    installed = subprocess.run(
        [str(emerge_binary), "-1", "=dev-libs/p987fail-1"],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert installed.returncode == 0, (installed.stdout, installed.stderr)
    vdb = root / "var/db/pkg/dev-libs"
    assert (vdb / "p987fail-1").is_dir(), sorted(p.name for p in vdb.iterdir())

    result = subprocess.run(
        [
            str(emerge_binary), "--keep-going",
            "dev-libs/p987fail", "dev-libs/p987sub", "dev-libs/p987use",
            "dev-libs/p987def", "dev-libs/p987ok",
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    for sentence in (
        f"emerge --keep-going: dev-libs/p987sub-1 for {root}/ dropped because"
        " it requires dev-libs/p987fail:0/2",
        f"emerge --keep-going: dev-libs/p987use-1 for {root}/ dropped because"
        " it requires dev-libs/p987fail[flag]",
    ):
        # Portage wraps the notice at 75 columns (`textwrap.wrap`, Scheduler.py).
        notice = "".join(f" * {line}\n" for line in textwrap.wrap(sentence, 75))
        assert notice in result.stdout, (notice, result.stdout)
    for kept in ("p987def-1", "p987ok-1", "p987fail-1"):
        assert (vdb / kept).is_dir(), (kept, sorted(p.name for p in vdb.iterdir()))
    for dropped in ("p987sub-1", "p987use-1"):
        assert not (vdb / dropped).exists(), dropped


def test_emerge_failed_build_endgame_details_match_portage(emerge_binary, tmp_path):
    """Backlog #437 (a)(c)(d)(e). Expected values from Portage 3.0.82.2, cells of
    `LLM/evidence/2026-10-20-b437/portage.txt` in portuale (`ok-world-order`,
    `q-lone-failure`, `q-quiet-fail`, `q-keep-going`, `jobs-keep-going`), fixture
    shapes `schedok`/`schedbad`/`schedbaddep` standing for good/bad/top:
    (d) `>>> Recording <atom> in "world" favorites file...` prints between
    `Installing` and `Completed`; (e) the `--keep-going` re-plan prints no
    `Calculating dependencies` under `--quiet`; (a) a background run (`--quiet`)
    whose only failure is one build shows that build's whole log before the elog
    blocks, with no blank lines inside the `Failed to emerge` block, unless
    `--quiet-fail`; (c) in `-jN` the elog block ends with `The complete build log is
    located at '<build.log>'.` Every `ROOT` line (`Installing`, `Completed`,
    `Failed to emerge`, `merged to`) carries Portage's trailing `/` since
    backlog #566/#574."""
    import shutil

    def run(name, args):
        root = tmp_path / f"{name}-root"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"{name}-pt")
        env["NOCOLOR"] = "yes"
        result = subprocess.run(
            [str(emerge_binary), *args],
            capture_output=True, text=True, check=False, env=env, stdin=subprocess.DEVNULL,
        )
        return root, tmp_path / f"{name}-pt", result

    # (d)
    root, _, r = run("ok", ["dev-libs/schedok"])
    assert r.returncode == 0, r.stderr
    assert (
        f">>> Installing (1 of 1) dev-libs/schedok-1.0::testrepo to {root}/\n\n"
        '>>> Recording dev-libs/schedok in "world" favorites file...\n\n'
        f">>> Completed (1 of 1) dev-libs/schedok-1.0::testrepo to {root}/\n"
    ) in r.stdout, r.stdout

    # (e)
    root, _, r = run("qkg", ["-q", "--keep-going", "dev-libs/schedbaddep", "dev-libs/schedok"])
    assert r.returncode == 1
    assert "*** Resuming merge...\n" in r.stdout
    assert "Calculating dependencies" not in r.stdout
    assert "Dependency resolution took" not in r.stdout

    # (a)
    root, pt, r = run("qlone", ["-q", "dev-libs/schedbad"])
    assert r.returncode == 1
    log = pt / "portage/dev-libs/schedbad-1.0/temp/build.log"
    head = f">>> Failed to emerge dev-libs/schedbad-1.0 for {root}/, Log file:\n>>>  '{log}'\n"
    assert head + log.read_text() in r.stdout, r.stdout
    assert r.stdout.index(head) < r.stdout.index(f" * Messages for package dev-libs/schedbad-1.0 merged to {root}/:")
    root, pt, r = run("qfail", ["-q", "--quiet-fail", "dev-libs/schedbad"])
    log = pt / "portage/dev-libs/schedbad-1.0/temp/build.log"
    assert r.returncode == 1
    assert log.read_text() not in r.stdout

    # (c)
    root, pt, r = run("jkg", ["--keep-going", "--jobs=2", "dev-libs/schedbaddep", "dev-libs/schedok"])
    log = pt / "portage/dev-libs/schedbad-1.0/temp/build.log"
    elog = r.stdout[r.stdout.index(f" * Messages for package dev-libs/schedbad-1.0 merged to {root}/:"):]
    assert f" * The complete build log is located at '{log}'.\n" in elog, r.stdout


def test_emerge_merges_an_idepend_dep_into_the_running_root_only_when_allowed(
    emerge_binary, tmp_path
):
    """Backlog #352 (owner decision 2026-10-19: replicate Portage, bed only). Portage
    resolves `IDEPEND` against the running root and merges that dep there
    (`depgraph.py:4256-4288`, `EbuildMerge.py`); on a test `ROOT` that is the host
    (`d-idep8-merge` in `LLM/evidence/2026-10-12-348-s0/d-lifecycle.md`: Portage fails with
    `Read-only file system: /var/db/pkg`). portuale keeps merging everything into `ROOT`
    unless `PORTUALE_ALLOW_RUNNING_ROOT_WRITES=1` is set (the bed's disposable running
    root); then the dep lands in `PORTAGE_RUNNING_ROOT` and the package in `ROOT`.
    Here the running root is a temp dir, never the host."""
    import shutil

    def run(name, allow):
        root = tmp_path / f"{name}-root"
        running = tmp_path / f"{name}-running"
        for r in (root, running):
            shutil.copytree(Path(FIXTURES_ROOT) / "var", r / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env.update(
            PORTAGE_CONFIGROOT=FIXTURES_ROOT,
            ROOT=str(root),
            PORTAGE_RUNNING_ROOT=str(running),
            DISTDIR=str(Path(FIXTURES_ROOT) / "distfiles"),
            PORTAGE_TMPDIR=str(tmp_path / f"{name}-pt"),
        )
        if allow:
            env["PORTUALE_ALLOW_RUNNING_ROOT_WRITES"] = "1"
        r = subprocess.run(
            [str(emerge_binary), "--oneshot", "dev-libs/topidepapp"],
            capture_output=True, text=True, check=False, env=env,
        )
        assert r.returncode == 0, (r.stdout, r.stderr)
        return root, running, r.stdout

    root, running, out = run("allowed", True)
    assert (root / "var/db/pkg/dev-libs/topidepapp-1.0/CONTENTS").is_file()
    assert not (root / "var/db/pkg/dev-libs/topideplib-1.0").exists()
    assert (running / "var/db/pkg/dev-libs/topideplib-1.0/CONTENTS").is_file()
    assert not (running / "var/db/pkg/dev-libs/topidepapp-1.0").exists()
    assert f">>> Installing (1 of 2) dev-libs/topideplib-1.0::testrepo to {running}" in out
    assert f">>> Installing (2 of 2) dev-libs/topidepapp-1.0::testrepo to {root}" in out

    root, running, out = run("default", False)
    for pkg in ("topidepapp-1.0", "topideplib-1.0"):
        assert (root / f"var/db/pkg/dev-libs/{pkg}/CONTENTS").is_file()
        assert not (running / f"var/db/pkg/dev-libs/{pkg}").exists()


def test_emerge_buildpkgonly_skips_noop_source_phases_like_portage(emerge_binary, tmp_path):
    """Backlog #458 (Portage `_emerge/EbuildBuild.py` -> `EbuildExecuter._can_skip_source_phases`;
    oracle `LLM/evidence/2026-10-21-f458/` -- host `emerge` 3.0.82.2
    `--buildpkgonly dev-libs/schedparent`, default / `--quiet-build=n` cells):
    Portage's scheduler-driven `--buildpkgonly` goes through `EbuildExecuter`,
    so it skips unpack/prepare/configure/compile/test for a sourceless package
    exactly like a merge does (#456) -- the `>>> Unpacking source...`,
    `>>> Source unpacked/prepared/configured/compiled` and
    `>>> Test phase [not enabled]` lines never print (on default and on
    explicit `--quiet-build=n`; both oracle cells are byte-identical there).
    `>>> Emerging`, `>>> Install ... into`, `>>> Completed installing ...`,
    the `Final size` lines and `>>> Creating binpkg` / `>>> Done.` (stdout, #463) stay, and
    the binpkg still lands in PKGDIR. Under `--buildpkgonly` without `--deep`
    Portage drops RDEPEND, so only `schedparent` itself builds (1 of 1)."""
    skipped_markers = (
        ">>> Unpacking source...",
        ">>> Source unpacked in ",
        ">>> Preparing source",
        ">>> Source prepared.",
        ">>> Configuring source",
        ">>> Source configured.",
        ">>> Compiling source",
        ">>> Source compiled.",
        ">>> Test phase [not enabled]",
    )

    for n, args in enumerate(([], ["--quiet-build=n"])):
        basedir = tmp_path / f"skip{n}"
        basedir.mkdir(parents=True, exist_ok=True)
        env = _real_build_env(basedir)
        r = subprocess.run(
            [str(emerge_binary), *args, "--buildpkgonly", "dev-libs/schedparent"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert r.returncode == 0, (args, r.stdout, r.stderr)
        out = r.stdout
        for marker in skipped_markers:
            assert marker not in out, f"{args}: {marker!r} printed"
        assert ">>> Emerging (1 of 1) dev-libs/schedparent-1.0" in out, args
        assert ">>> Install dev-libs/schedparent-1.0 into " in out, args
        assert ">>> Completed installing dev-libs/schedparent-1.0 into " in out, args
        # `__dyn_package`'s `__vecho` writes these to stderr, but Portage's
        # phase logging pipe merges the child's streams, so they land on
        # stdout there (oracle `LLM/evidence/2026-10-21-f458/portage.txt`;
        # backlog #463).
        assert ">>> Creating binpkg" in r.stdout, args
        assert ">>> Done." in r.stdout, args
        assert ">>> Creating binpkg" not in r.stderr, args
        pkgdir = Path(env["PKGDIR"])
        assert (pkgdir / "dev-libs/schedparent-1.0.gpkg.tar").is_file() or any(
            pkgdir.rglob("schedparent-1.0.*")
        ), f"{args}: no binpkg for schedparent in {pkgdir}"


def test_emerge_buildpkgonly_quiet_build_n_still_shows_phases_for_source_packages(
    emerge_binary, tmp_path
):
    """Backlog #458 guard (same oracle + Portage
    `_emerge/EbuildExecuter.py::_can_skip_source_phases`): like the #456
    merge guard, a package that defines one of the skippable phases
    (`dev-libs/unsetcflagspkg` defines `src_compile`) still runs the full
    chain under `--buildpkgonly` -- `>>> Compiling source` prints on default
    and on explicit `--quiet-build=n`."""
    for n, args in enumerate(([], ["--quiet-build=n"])):
        basedir = tmp_path / f"guard{n}"
        basedir.mkdir(parents=True, exist_ok=True)
        env = _real_build_env(basedir)
        r = subprocess.run(
            [str(emerge_binary), *args, "--buildpkgonly", "dev-libs/unsetcflagspkg"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        assert r.returncode == 0, (args, r.stdout, r.stderr)
        assert ">>> Compiling source" in r.stdout, args
        assert ">>> Source compiled." in r.stdout, args

def test_emerge_binary_merge_prints_the_extract_lines_like_portage(emerge_binary, tmp_path):
    """Backlog #472 (Portage `BinpkgVerifier._display_success`,
    `Binpkg._unpack_metadata` / `_setup_exit`, `EbuildPhase._async_start`,
    `post_emerge`; oracle `LLM/evidence/2026-10-21-r472/` -- host `emerge`
    3.0.82.2 on the #459 root, byte-identical in all six cells): a
    foreground binary merge prints the verifier line, `>>> Extracting info`
    and `>>> Extracting <cpv>` between `Emerging binary` and `Installing`;
    under `-q` none of them reach the terminal, but the build log holds the
    extract steps with the setup phase's `Package:`/`Repository:`/`USE:`
    header, so a failing merge replays them after `Failed to install`; and
    a foreground merge whose `pkg_postinst` died still ends with the
    blank line and ` * GNU info directory index is up-to-date.`."""
    import shutil

    def _run(tag, *args):
        root = tmp_path / f"root{tag}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(tmp_path / f"pt{tag}")
        r = subprocess.run(
            [str(emerge_binary), "--usepkgonly", *args],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        return r.stdout.splitlines()

    for flavour, pkg in (("ok", "f459-good"), ("fail", "f459-postinstfail")):
        out = _run(f"{flavour}-fg", f"dev-util/{pkg}")
        i = next(k for k, l in enumerate(out) if l.startswith(">>> Emerging binary"))
        assert out[i + 1].startswith(f" * {pkg}-1.tbz2 MD5 SHA1 size ;-) ...")
        assert out[i + 1].endswith("[ ok ]")
        assert out[i + 2] == ">>> Extracting info"
        assert out[i + 3] == f">>> Extracting dev-util/{pkg}-1"
        assert out[i + 4] == ""
        assert out[i + 5].startswith(">>> Installing")
        assert out[-2:] == ["", " * GNU info directory index is up-to-date."], out[-4:]

        quiet = _run(f"{flavour}-q", "-q", f"dev-util/{pkg}")
        if flavour == "ok":
            assert not any("Extracting" in l or "MD5 SHA1" in l for l in quiet), quiet
        else:
            j = next(k for k, l in enumerate(quiet) if l.startswith(">>> Failed to install"))
            tail = quiet[j + 2 :]
            assert tail[0] == ">>> Extracting info"
            assert tail[1].endswith("Package:    dev-util/f459-postinstfail-1:0")
            assert tail[2].endswith("Repository: testrepo")
            assert tail[3].endswith("USE:        ")
            assert "FEATURES:   " in tail[4]
            assert tail[5] == ">>> Extracting dev-util/f459-postinstfail-1"
            assert "\x1b[32m * \x1b[39;49;00mPackage:" in tail[1]


def test_emerge_failed_binpkg_postinst_matches_portage(emerge_binary, tmp_path):
    """Backlog #459 (Portage `vartree.py::dblink.merge` `_postinst_failure`
    + `EbuildMerge._merge_exit`, `PackageMerge._install_exit`,
    `Scheduler._do_merge_exit`; oracle `LLM/evidence/2026-10-21-f459/` --
    host `emerge` 3.0.82.2 on a hermetic root whose three `f459-*` binpkgs
    were built with real `emerge --buildpkgonly`, merged here with
    `--usepkgonly`): a binary merge whose `pkg_postinst` dies behaves like
    the source shape of #444 -- the merge lands (files and vdb entry) and
    prints `>>> Completed`, then reports `>>> Failed to install <cpv> to
    <root>, Log file:` (never `Failed to emerge`), replays the die log
    with `FAILED postinst: 1`, and flushes a single end-of-run `Messages`
    block with `FAILED postinst` first. Nothing is recorded in the world
    file, the builddir is kept, the summary row carries no `(postinst
    failed)` suffix (that suffix is the returncode-OK arm, which never
    fires for a postinst failure in 3.0.82.2) and names the entry `binary
    scheduled for merge`, and under `--keep-going` the dependents
    (`f459-top`) merge in a resumed pass instead of being dropped."""
    import shutil

    n = [0]

    def _run(*args):
        tag = n[0]
        n[0] += 1
        root = tmp_path / f"root{tag}"
        shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
        ptdir = tmp_path / f"pt{tag}"
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
        env["ROOT"] = str(root)
        env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
        env["PORTAGE_TMPDIR"] = str(ptdir)
        r = subprocess.run(
            [str(emerge_binary), "--usepkgonly", *args],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        return r, root, ptdir

    # Lone serial failure: the merge lands but nothing is world-recorded.
    r, root, ptdir = _run("dev-util/f459-postinstfail")
    assert r.returncode == 1, r.stderr
    out = r.stdout
    assert (
        f">>> Completed (1 of 1) dev-util/f459-postinstfail-1::testrepo to {root}"
        in out
    )
    assert (
        f">>> Failed to install dev-util/f459-postinstfail-1 to {root}/, Log file:"
        in out
    )
    assert "Failed to emerge" not in out
    # #468: the die block ends with the build-log line and the red
    # ` * FAILED postinst: 1` bullet has no stray space (host `emerge`
    # 3.0.82.2, `LLM/evidence/2026-10-21-r468/`).
    assert f"The complete build log is located at '{ptdir}/portage/dev-util/f459-postinstfail-1/temp/build.log'." in out
    assert "\x1b[31;01m * \x1b[39;49;00mFAILED postinst: 1" in out
    assert "FAILED postinst: 1" in out
    # The follow-up fix in this slice: binary hooks export
    # `PORTAGE_REPO_NAME`, so the `die` handler names the repo (was an
    # empty `::`).
    assert "=dev-util/f459-postinstfail-1::testrepo" in out
    # The binary hooks run with the binpkg record's repo, like real's
    # `doebuild_environment` (`PORTAGE_REPO_NAME`), so the `die` handler
    # names it (`isolated-functions.sh`).
    assert "::testrepo failed (postinst phase)" in out
    assert out.count("Messages for package dev-util/f459-postinstfail-1") == 1
    assert "Recording dev-util/f459-postinstfail" not in out
    assert "dev-util/f459-postinstfail" not in (
        root / "var/lib/portage/world"
    ).read_text().split()
    assert (
        root / "var/db/pkg/dev-util/f459-postinstfail-1/CONTENTS"
    ).is_file(), "the vdb entry must land"
    assert list(ptdir.rglob("f459-postinstfail-1")), "the builddir must be kept"

    # `--keep-going`: the good and dependent packages still merge, the
    # dependent is not dropped, and the summary names only the failed one.
    r, root, ptdir = _run(
        "--keep-going",
        "dev-util/f459-postinstfail",
        "dev-util/f459-good",
        "dev-util/f459-top",
    )
    assert r.returncode == 1, r.stderr
    out = r.stdout
    assert "*** Resuming merge..." in out
    assert "dropped because" not in out
    assert (
        f">>> Completed (1 of 3) dev-util/f459-postinstfail-1::testrepo to {root}"
        in out
    )
    assert (
        f">>> Failed to install dev-util/f459-postinstfail-1 to {root}/, Log file:"
        in out
    )
    assert (
        root / "var/db/pkg/dev-util/f459-top-1/CONTENTS"
    ).is_file(), "the dependent must merge, not be dropped"
    world = (root / "var/lib/portage/world").read_text().split()
    assert "dev-util/f459-good" in world
    assert "dev-util/f459-top" in world
    assert "dev-util/f459-postinstfail" not in world
    assert "(postinst failed)" not in (out + r.stderr)
    row = (
        f"(dev-util/f459-postinstfail-1:0/0::testrepo, binary scheduled for merge to "
        f"'{root}'), Log file:"
    )
    assert row in r.stderr, r.stderr

def test_emerge_resume_pretend_marks_installed_entry_reinstall(emerge_binary, tmp_path):
    """Backlog #460 (Portage `_emerge/depgraph.py::_loadResumeCommand`
    re-resolution; oracle `LLM/evidence/2026-10-21-f460/` -- host `emerge`
    3.0.82.2 on the b444-shape root): after a run whose `pkg_postinst`
    died, the landed entry IS installed, so `emerge --resume --pretend`
    shows it as `[ebuild R]` and the never-merged entry as `[ebuild N]`.
    The plain `emerge --resume` still retries the failed entry and fails
    again (rc 1) -- Portage does the same, contradicting the entry's
    "nothing to resume" premise."""
    import json
    import shutil

    root = tmp_path / "root"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")

    r = subprocess.run(
        [str(emerge_binary), "dev-util/postinstfail", "dev-util/postinstgood"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, r.stderr
    assert (root / "var/db/pkg/dev-util/postinstfail-1/CONTENTS").is_file()
    assert not (root / "var/db/pkg/dev-util/postinstgood-1.0").exists()

    r = subprocess.run(
        [str(emerge_binary), "--resume", "--pretend"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert f"[ebuild   R    ] dev-util/postinstfail-1 to {root}" in r.stdout
    assert f"[ebuild  N     ] dev-util/postinstgood-1 to {root}" in r.stdout
    saved = json.loads((root / "var/cache/edb/mtimedb").read_text())
    assert [x[2] for x in saved["resume"]["mergelist"]] == [
        "dev-util/postinstfail-1",
        "dev-util/postinstgood-1",
    ]

    r = subprocess.run(
        [str(emerge_binary), "--resume"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 1, r.stderr
    assert ">>> Failed to install dev-util/postinstfail-1" in r.stdout


def test_ebuild_merge_no_iuse_runs_post_install_qa_without_ebuild_phase(
    ebuild_binary, tmp_path
):
    """Backlog #516: a standalone `ebuild <file> merge` of an ebuild without
    `IUSE="test"` passes. Portage runs the post-`install` QA sequence on every
    path (`doebuild()` reaches `_PostPhaseCommands` through its synchronous
    `EbuildPhase`), but the QA spawn is a `MiscFunctionsProcess`, which pops
    `EBUILD_PHASE` (`_emerge/EbuildPhase.py`), so `use()`'s `IUSE`-membership
    gate stays off there and a repo-local check like `60noop-testsuites`'
    `use test` checks `USE` instead of dying with
    `USE Flag 'test' not in IUSE`. Portuale used to keep `EBUILD_PHASE`
    set and died exactly there (rc 1, `60noop-testsuites` line in the call
    stack). Grounding: the same shape (EAPI 8, no `IUSE`, repo-local
    `install-qa-check.d` check calling `use test`) merges rc 0 under host
    Portage 3.0.83-r1 and, post-fix, under portuale; the pre-fix binary
    dies rc 1 on this overlay."""
    overlay = tmp_path / "overlay516"
    (overlay / "profiles").mkdir(parents=True)
    (overlay / "profiles/repo_name").write_text("probeoverlay\n")
    (overlay / "metadata").mkdir()
    (overlay / "metadata/layout.conf").write_text(
        "masters = testrepo\nprofile-formats = portage-2\n"
    )
    checks = overlay / "metadata/install-qa-check.d"
    checks.mkdir()
    (checks / "65probe-noiuse").write_text(
        "# probe: `use test` must not die without EBUILD_PHASE\n"
        "probe_noiuse_check() {\n"
        '\techo "EBUILD_PHASE=[${EBUILD_PHASE-unset}]" > "${T}/qa-ebuild-phase"\n'
        "\tif use test; then\n"
        '\t\t: > "${T}/qa-probe-ran"\n'
        "\telse\n"
        '\t\t: > "${T}/qa-probe-skip"\n'
        "\tfi\n"
        "}\n"
        "probe_noiuse_check\n"
        ": # guarantee successful exit\n"
    )
    pkg_dir = overlay / "app-misc/noiuseqa"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "noiuseqa-1.0.ebuild").write_text(
        'EAPI=8\nDESCRIPTION="probe: no IUSE"\nHOMEPAGE="https://example.invalid"\n'
        'LICENSE="GPL-2"\nSLOT="0"\nKEYWORDS="amd64"\nS="${WORKDIR}"\n'
        "src_install() {\n\techo probe > \"${T}/hi\"\n\tinsinto /usr/share/noiuseqa\n\tdoins \"${T}/hi\"\n}\n"
    )
    clientetc = _write_tmp_clientetc(tmp_path, tmp_path / "pkgdir")
    with open(clientetc / "etc/portage/repos.conf/repos.conf", "a") as f:
        f.write("\n[probeoverlay]\nlocation = %s\nmasters = testrepo\n" % overlay)
    root = tmp_path / "root516"
    (root / "var/db/pkg").mkdir(parents=True)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(clientetc)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt516")
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    ebuild = str(pkg_dir / "noiuseqa-1.0.ebuild")
    (overlay / "metadata").mkdir(parents=True, exist_ok=True)
    (overlay / "metadata/layout.conf").write_text("thin-manifests = true\n")
    write_repo_categories(overlay)
    r = subprocess.run(
        [str(ebuild_binary), ebuild, "merge"],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert (root / "var/db/pkg/app-misc/noiuseqa-1.0/CONTENTS").is_file()
    assert (root / "usr/share/noiuseqa/hi").is_file()


def _fixture_ebuild(rel):
    return str(Path(__file__).resolve().parent.parent / "fixtures" / rel)


def test_ebuild_clean_removes_the_build_dir(ebuild_binary, tmp_path):
    """`unpack clean` in one list runs both: the build tree and its empty
    parents are gone afterwards (Portage EbuildBuildDir.async_unlock removes
    the empty category; portuale also removes the empty portage/ dir)."""
    result = subprocess.run(
        [str(ebuild_binary), _fixture_ebuild("repo/dev-libs/phasepkg/phasepkg-1.0.ebuild"), "unpack", "clean"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PORTAGE_TMPDIR": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert list(tmp_path.iterdir()) == []


def test_ebuild_help_prints_portage_help_text(ebuild_binary, tmp_path):
    """The vendored bin/phase-functions.sh __dyn_help text, as Portage prints it."""
    result = subprocess.run(
        [str(ebuild_binary), _fixture_ebuild("repo/dev-libs/phasepkg/phasepkg-1.0.ebuild"), "help"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PORTAGE_TMPDIR": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert "How to use the ebuild command:" in result.stdout
    assert "  clean       : clean up all source and temporary files" in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_ebuild_fetchall_fetches_the_use_conditional_file_too(ebuild_binary, tmp_path):
    """Portage doebuild.py:980-982: fetchall = every SRC_URI file whatever USE;
    plain fetch gets only the USE set."""
    mirror = Path(__file__).resolve().parent.parent / "fixtures" / "distfiles"
    ebuild = _fixture_ebuild("repo/dev-libs/p863fetch/p863fetch-1.0.ebuild")
    env = {**os.environ, "PORTAGE_TMPDIR": str(tmp_path), "GENTOO_MIRRORS": str(mirror)}
    for command, expected in (
        ("fetch", ["p863-a-1.0.tar.gz"]),
        ("fetchall", ["p863-a-1.0.tar.gz", "p863-b-1.0.tar.gz"]),
    ):
        distdir = tmp_path / command
        result = subprocess.run(
            [str(ebuild_binary), ebuild, command],
            capture_output=True,
            text=True,
            check=False,
            env={**env, "DISTDIR": str(distdir)},
        )
        assert result.returncode == 0, result.stderr
        assert sorted(p.name for p in distdir.iterdir()) == expected


def _digest_scratch_repo(tmp_path, layout):
    """A scratch repo with the fixture package dev-libs/p863digest (no Manifest)."""
    fixtures = Path(__file__).resolve().parent.parent / "fixtures"
    repo = tmp_path / "repo"
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True)
    (repo / "profiles").mkdir()
    (repo / "metadata/layout.conf").write_text(layout)
    (repo / "profiles/repo_name").write_text("p863scratch\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    for version in ("1.0", "2.0"):
        shutil.copy(fixtures / f"repo/metadata/md5-cache/dev-libs/p863digest-{version}", cache)
    shutil.copytree(fixtures / "repo/dev-libs/p863digest", repo / "dev-libs/p863digest")
    return repo, fixtures


@pytest.mark.parametrize(
    "kind,layout",
    [("thin", "thin-manifests = true\n"), ("thick", "profile-formats = portage-2\n")],
)
@pytest.mark.parametrize("command", ["digest", "manifest"])
def test_ebuild_digest_creates_the_manifest_portage_wrote(ebuild_binary, tmp_path, kind, layout, command):
    """digest and manifest are one command. The expected Manifest is what host
    Portage 3.0.83 wrote for the same package (fixtures/digest-expected, captured
    by LLM/evidence/02.863/s0-portage-run.sh): hash names sorted, entries sorted by
    type then name; thin repos get DIST lines only."""
    repo, fixtures = _digest_scratch_repo(tmp_path, layout)
    ebuild = repo / "dev-libs/p863digest/p863digest-1.0.ebuild"
    result = subprocess.run(
        [str(ebuild_binary), str(ebuild), command],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PORTAGE_TMPDIR": str(tmp_path),
            "DISTDIR": str(tmp_path / "distdir"),
            "GENTOO_MIRRORS": str(fixtures / "distfiles"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert f">>> Creating Manifest for {ebuild.parent}\n" in result.stdout
    expected = (fixtures / f"digest-expected/{kind}.Manifest").read_text()
    assert (ebuild.parent / "Manifest").read_text() == expected


def test_ebuild_skip_manifest_with_digest_is_refused(ebuild_binary):
    result = subprocess.run(
        [str(ebuild_binary), "--skip-manifest", "foo-1.0.ebuild", "digest"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == (
        "ebuild: --skip-manifest has no meaning with digest/manifest; use --force to replace entries\n"
    )


MANIFEST_SIGNED_ROOT = Path(__file__).resolve().parent.parent / "fixtures" / "manifest-signed"


def _clearsigned_manifest_body(text):
    """The cleartext entries of a clearsigned Manifest: the armor and the
    `Hash:` header are dropped, so the body compares with a plain Manifest."""
    header = "-----BEGIN PGP SIGNED MESSAGE-----\n"
    assert text.startswith(header), text[:80]
    hash_header, separator, rest = text[len(header) :].partition("\n\n")
    assert separator and hash_header.startswith("Hash: "), hash_header
    body, _, _ = rest.partition("-----BEGIN PGP SIGNATURE-----")
    return body


def _gpg_key_in(home):
    """A throwaway RSA signing key in `home` (no passphrase, no agent), as
    `gpg --gen-key` with `%no-protection`; returns its fingerprint."""
    home.mkdir(mode=0o700)
    params = home.parent / "gen-params"
    params.write_text(
        "Key-Type: RSA\nKey-Length: 2048\n"
        "Name-Real: Portuale Contract Test\n"
        "Name-Email: portuale-944-contract@example.invalid\n"
        "Expire-Date: 0\n%no-protection\n%commit\n"
    )
    generated = subprocess.run(
        [
            "gpg", "--batch", "--pinentry-mode", "loopback",
            "--homedir", str(home), "--gen-key", str(params),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert generated.returncode == 0, generated.stderr
    listed = subprocess.run(
        [
            "gpg", "--batch", "--homedir", str(home),
            "--with-colons", "--list-keys", "portuale-944-contract@example.invalid",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert listed.returncode == 0, listed.stderr
    fingerprints = [
        line.split(":")[9]
        for line in listed.stdout.splitlines()
        if line.startswith("fpr:") and len(line.split(":")[9]) == 40
    ]
    assert fingerprints, listed.stdout
    return fingerprints[0]


def test_signed_manifest_bytes_portage_wrote_verify_with_the_pinned_key(tmp_path):
    """GLEP 74 signed Manifest, cross-implementation bytes: this file is what
    host Portage 3.0.83 wrote (`egencache --update-manifests --sign-manifests=y`,
    capture in LLM/evidence/02.944/pmtest-pin-capture.txt) for the same
    dev-libs/p863digest package, and the vendored public key verifies it with
    the same `gpg --verify` Portage's ManifestTask runs. The cleartext body is
    the thick Manifest Portage's own `ebuild digest` wrote."""
    if shutil.which("gpg") is None:
        pytest.skip("gpg is not installed")
    manifest = MANIFEST_SIGNED_ROOT / "thick.Manifest.asc"
    signed = manifest.read_text()
    assert signed.startswith("-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n")
    expected = Path(FIXTURES_ROOT) / "digest-expected" / "thick.Manifest"
    assert _clearsigned_manifest_body(signed) == expected.read_text()
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    imported = subprocess.run(
        ["gpg", "--batch", "--homedir", str(home), "--import",
         str(MANIFEST_SIGNED_ROOT / "pubkey.asc")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert imported.returncode == 0, imported.stderr
    verified = subprocess.run(
        ["gpg", "--batch", "--homedir", str(home), "--status-fd", "2",
         "--verify", str(manifest)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    # Locale-independent verdict, not gpg's translated "Good signature" line.
    assert "[GNUPG:] GOODSIG" in verified.stderr, verified.stderr
    _kill_gpg_agent(home)


def test_ebuild_fetch_reads_a_portage_signed_manifest(ebuild_binary, tmp_path):
    """Portage strips the armor (`ManifestTask._strip_sig`) before reading the
    entries; fetch over a signed Manifest must find the DIST entries, not
    refuse them as unverifiable. The Manifest is Portage's signed bytes, the
    distfile is fetched from the fixture mirror by the digest it carries."""
    repo, fixtures = _digest_scratch_repo(tmp_path, "profile-formats = portage-2\n")
    shutil.copy(
        MANIFEST_SIGNED_ROOT / "thick.Manifest.asc",
        repo / "dev-libs/p863digest/Manifest",
    )
    ebuild = repo / "dev-libs/p863digest/p863digest-1.0.ebuild"
    result = subprocess.run(
        [str(ebuild_binary), str(ebuild), "fetch"],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PORTAGE_TMPDIR": str(tmp_path),
            "DISTDIR": str(tmp_path / "distdir"),
            "GENTOO_MIRRORS": str(fixtures / "distfiles"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "distdir/p863-a-1.0.tar.gz").is_file()


def test_ebuild_digest_signs_the_manifest_portages_shape(ebuild_binary, tmp_path):
    """`sign-manifests = true` (the S1 extension of Portage's `digest`, which
    writes `mf.write(sign=False)`): digest clear-signs the package Manifest
    inline, and what it signs is Portage's cleartext byte for byte. Skipped
    with a note when gpg is missing."""
    if shutil.which("gpg") is None:
        pytest.skip("gpg is not installed")
    repo, fixtures = _digest_scratch_repo(
        tmp_path, "profile-formats = portage-2\nsign-manifests = true\n"
    )
    home = tmp_path / "gnupg"
    fingerprint = _gpg_key_in(home)
    ebuild = repo / "dev-libs/p863digest/p863digest-1.0.ebuild"
    result = subprocess.run(
        [str(ebuild_binary), str(ebuild), "digest"],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PORTAGE_TMPDIR": str(tmp_path),
            "DISTDIR": str(tmp_path / "distdir"),
            "GENTOO_MIRRORS": str(fixtures / "distfiles"),
            "PORTAGE_GPG_KEY": fingerprint,
            "PORTAGE_GPG_DIR": str(home),
        },
    )
    assert result.returncode == 0, result.stderr
    signed = (ebuild.parent / "Manifest").read_text()
    assert signed.startswith("-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n")
    portage_signed = (MANIFEST_SIGNED_ROOT / "thick.Manifest.asc").read_text()
    assert _clearsigned_manifest_body(signed) == _clearsigned_manifest_body(portage_signed)
    verified = subprocess.run(
        ["gpg", "--batch", "--homedir", str(home), "--status-fd", "2",
         "--verify", str(ebuild.parent / "Manifest")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    assert "[GNUPG:] GOODSIG" in verified.stderr, verified.stderr
    _kill_gpg_agent(home)


def test_vdb_records_pkguse_from_user_package_use(emerge_binary, ebuild_binary, tmp_path):
    """Backlog #955: a source-built package's VDB entry records `PKGUSE`
    with the user `package.use` tokens that matched it, so gentoolkit
    `enalyze analyze pkguse` (which reads the file through
    `vartree.dbapi.aux_get(cpv, ["PKGUSE"])`,
    `gentoolkit/flag.py:53-57`) reports the same flags it reports for a
    Portage-built package. Hermetically: copy the fixture configroot and
    append the S0 scratch lines (`LLM/evidence/02.955/README.md` in the
    portuale checkout) to the copy's `package.use`; merge
    `app-misc/pkgusepkg` (whose `IUSE` declares the S0 flags) into a
    throwaway ROOT, then run a standalone `install` of the same ebuild.
    Both the VDB file and the standalone `build-info/PKGUSE` must read
    `aflag -beta python_targets_python3_13 gamma`: the USE_EXPAND
    shorthand expanded, the slot atom last, the `*/*` line folded into
    global USE (absent), the non-matching atom absent."""
    import shutil

    cfg = tmp_path / "cfg955"
    shutil.copytree(Path(FIXTURES_ROOT), cfg, symlinks=True, ignore=fixtures_copytree_ignore())
    with (cfg / "etc" / "portage" / "package.use").open("a") as fh:
        fh.write("app-misc/pkgusepkg aflag\n")
        fh.write("app-misc/pkgusepkg -beta\n")
        fh.write("app-misc/pkgusepkg:1 gamma\n")
        fh.write("app-misc/pkgusepkg PYTHON_TARGETS: python3_13\n")
        fh.write("*/* delta\n")
        fh.write("app-misc/nomatchpkg aflag\n")
    root = tmp_path / "root955"
    shutil.copytree(Path(FIXTURES_ROOT) / "var", root / "var", ignore=fixtures_copytree_ignore())
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt955")
    seed_updates_record(root, configroot_updates_dirs(cfg))
    result = subprocess.run(
        [str(emerge_binary), "app-misc/pkgusepkg"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    vdb = root / "var/db/pkg/app-misc/pkgusepkg-1"
    assert (vdb / "PKGUSE").read_text().strip() == "aflag -beta python_targets_python3_13 gamma"

    standalone_tmp = tmp_path / "pt955-standalone"
    standalone = subprocess.run(
        [str(ebuild_binary), str(cfg / "repo/app-misc/pkgusepkg/pkgusepkg-1.ebuild"), "install"],
        capture_output=True,
        text=True,
        check=False,
        env={**env, "PORTAGE_TMPDIR": str(standalone_tmp)},
    )
    assert standalone.returncode == 0, standalone.stderr
    build_info = standalone_tmp / "portage/app-misc/pkgusepkg-1/build-info/PKGUSE"
    assert build_info.read_text().strip() == "aflag -beta python_targets_python3_13 gamma"


def test_binhost_index_cache_is_replaced_atomically(emerge_binary, tmp_path):
    """The cached `Packages` of a remote index is written to a temporary
    file and renamed over the old one, so a concurrent run never reads a
    torn file: a refresh gives the cache a new inode and leaves no
    temporary file beside it."""
    env = _signed_binhost_env(tmp_path, tmp_path / "home")
    binhost = tmp_path / "binhost"
    root = Path(env["ROOT"])
    args = [str(emerge_binary), "--getbinpkg", "--pretend", "dev-libs/gpgsignedpkg"]
    first = subprocess.run(args, capture_output=True, text=True, check=False, env=env)
    assert first.returncode == 0, first.stdout + first.stderr
    cache_dir = root / "var/cache/edb/binhost"
    cached = sorted(cache_dir.rglob("Packages"))
    assert len(cached) == 1, cached
    inode = cached[0].stat().st_ino
    index = binhost / "Packages"
    index.write_text(index.read_text().replace("TIMESTAMP: 0", "TIMESTAMP: 5", 1))
    second = subprocess.run(args, capture_output=True, text=True, check=False, env=env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "TIMESTAMP: 5" in cached[0].read_text()
    assert cached[0].stat().st_ino != inode
    assert [p.name for p in cached[0].parent.iterdir()] == ["Packages"]


# ---------------------------------------------------------------------------
# `mrg --pretend --remote-*` previews the plan the client would receive
# (portuale backlog #1021; owner contract 2026-12-08, evidence in
# LLM/evidence/02.1021/findings.md). Each pin runs the real remote run and
# the pretend run on the same scenario and compares the pretend outcome with
# the real run's, so the expected text comes from the real run, not from the
# preview's own output.
# ---------------------------------------------------------------------------


def _remote_pretend_run(mrg_binary, fixture_env, tmp_path, tag, *, pretend,
                        clientetc, extra=(), getbinpkgonly=True,
                        remote_root=None, atom="dev-libs/binpkgrmpkg",
                        seed_ledger=None):
    """One local-transport remote run in a fresh client ROOT and client bin
    dir under `tmp_path/tag` (so real and pretend runs never leak
    installed packages or an installed client binary into each other).
    Returns (result, root, bindir)."""
    base = tmp_path / tag
    root = base / "root"
    (root / "var" / "db" / "pkg").mkdir(parents=True)
    if seed_ledger is not None:
        (root / "var" / "db" / "remote-repos").write_text(seed_ledger)
    bindir = base / "bin"
    bindir.mkdir()
    env = _remote_resolve_env(fixture_env, root, clientetc)
    argv = [str(mrg_binary)]
    if pretend:
        argv.append("--pretend")
    if getbinpkgonly:
        argv.append("--getbinpkgonly")
    argv += [
        "--remote-hostname", "localtest",
        "--remote-transport", "local",
        "--remote-root", str(remote_root or root),
        "--remote-workdir", str(base / "work"),
        "--remote-etc-portage", f"server:{clientetc}",
        "--remote-portuale-dir", str(bindir),
        *extra,
        atom,
    ]
    result = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    return result, root, bindir


def _ledger_files(clientetc):
    ledger_dir = clientetc / "pkgdir/remote-ledger"
    if not ledger_dir.exists():
        return []
    return sorted(str(p.relative_to(ledger_dir)) for p in ledger_dir.rglob("*"))


def test_mrg_pretend_remote_clean_plan_frames_the_rows(
    mrg_binary, fixture_env, tmp_path
):
    """Owner contract 2026-12-08, point 3 (findings.md case A/B pair):
    `--pretend --remote-*` prints `Remote: <host>` before the usual pretend
    rows and `would ship 1 unit(s)` after them, exit 0 like the real run;
    `Remote summary` stays real-run only."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    real, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "real", pretend=False, clientetc=clientetc)
    assert real.returncode == 0, real.stderr
    assert "Remote summary" in real.stdout
    pre, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "pre", pretend=True, clientetc=clientetc)
    assert pre.returncode == real.returncode, pre.stderr
    lines = pre.stdout.splitlines()
    remote = next(i for i, l in enumerate(lines) if l.strip() == "Remote: localtest")
    row = next(i for i, l in enumerate(lines) if "dev-libs/binpkgrmpkg-1.0" in l)
    ship = next(i for i, l in enumerate(lines) if "would ship 1 unit(s)" in l)
    assert remote < row < ship, pre.stdout
    assert "Remote summary" not in pre.stdout


def test_mrg_pretend_remote_without_getbinpkgonly_exits_like_the_real_run(
    mrg_binary, fixture_env, tmp_path
):
    """Owner contract 2026-12-08, point 2 (findings.md case E/F pair): the
    real run refuses a remote run without `--getbinpkgonly` (exit 2), and
    the preview used to print a row for it with exit 0. It must now fail
    with the real run's code and message."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    real, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "real", pretend=False,
        clientetc=clientetc, getbinpkgonly=False)
    assert real.returncode == 2, real.stderr
    pre, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "pre", pretend=True,
        clientetc=clientetc, getbinpkgonly=False)
    assert pre.returncode == real.returncode, pre.stdout + pre.stderr
    assert "--getbinpkgonly" in pre.stderr
    assert pre.stderr.strip() == real.stderr.strip()
    assert "would ship" not in pre.stdout


def test_mrg_pretend_remote_ledger_mismatch_exits_like_the_real_run(
    mrg_binary, fixture_env, tmp_path
):
    """Owner contract 2026-12-08, point 1 (ledger match is one of the
    read-only gates that run under `--pretend`; findings.md lists it as
    not capturable before the change): with
    `--remote-require-ledger-match` and a client ledger the server never
    shipped, the preview fails with the real run's exit code and the same
    client/server lines on stderr, and prints no `would ship`."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    ledger = "1700000000 otherrepo deadbeef dev-libs/ghost-9.9\n"
    common = dict(clientetc=clientetc, extra=["--remote-require-ledger-match"],
                  seed_ledger=ledger)
    real, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "real", pretend=False, **common)
    assert real.returncode == 1, real.stderr
    pre, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "pre", pretend=True, **common)
    assert pre.returncode == real.returncode, pre.stdout + pre.stderr
    assert "--remote-require-ledger-match" in pre.stderr
    assert "client: 1700000000 otherrepo deadbeef dev-libs/ghost-9.9" in pre.stderr
    assert "server: (no ledger)" in pre.stderr
    assert "would ship" not in pre.stdout


def test_mrg_pretend_remote_preflight_failure_fails_the_preview(
    mrg_binary, fixture_env, tmp_path
):
    """Owner contract 2026-12-08, point 2: a failed client preflight fails
    the preview with the real run's exit code (no degrade to the local
    plan). The client ROOT `/proc` is never writable, so the local
    transport fails the `not writable` gate (same trigger as the
    loopback-sshd pin `test_mrg_remote_unwritable_root_fails_preflight`)."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    common = dict(clientetc=clientetc, remote_root=Path("/proc"))
    real, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "real", pretend=False, **common)
    assert real.returncode == 1, real.stdout + real.stderr
    assert "not writable" in real.stderr
    pre, _, _ = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "pre", pretend=True, **common)
    assert pre.returncode == real.returncode, pre.stdout + pre.stderr
    assert "not writable" in pre.stderr
    assert "would ship" not in pre.stdout
    assert "[ebuild" not in pre.stdout, "no degrade to the local plan"


def test_mrg_pretend_remote_leaves_client_and_server_ledger_untouched(
    mrg_binary, fixture_env, tmp_path
):
    """Owner contract 2026-12-08, point 1 (`ensure_client_binary`, the
    ledger write and unit shipping do not run; findings.md case A shows the
    real run's `install-bin` and VDB entry): after a clean preview the
    client bin dir is empty, the client ROOT has no installed vdb entry
    and no client ledger, and the server ledger dir has no new file. The
    server-side binhost index cache under `root/var/cache/edb/binhost` is
    the `--getbinpkg` refresh and is allowed."""
    binhost = _write_tmp_binhost(tmp_path)
    clientetc = _write_tmp_clientetc(tmp_path, binhost)
    ledger_before = _ledger_files(clientetc)
    pre, root, bindir = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "pre", pretend=True, clientetc=clientetc)
    assert pre.returncode == 0, pre.stdout + pre.stderr
    assert "would ship 1 unit(s)" in pre.stdout
    assert list(bindir.iterdir()) == []
    assert list((root / "var/db/pkg").iterdir()) == []
    assert not (root / "var/db/remote-repos").exists()
    assert not (root / "usr").exists()
    assert _ledger_files(clientetc) == ledger_before
    # Control: the real run on the same scenario does all of these.
    real, rroot, rbin = _remote_pretend_run(
        mrg_binary, fixture_env, tmp_path, "real", pretend=False, clientetc=clientetc)
    assert real.returncode == 0, real.stderr
    assert list(rbin.iterdir()) != []
    assert (rroot / "var/db/pkg/dev-libs/binpkgrmpkg-1.0").is_dir()
    assert _ledger_files(clientetc) != ledger_before
