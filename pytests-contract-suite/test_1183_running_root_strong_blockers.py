"""Backlog #1183: on the running root a `!!` blocker allows no temporary
overlap, so a plan that needs one is refused.

Portage 3.0.84 (`_emerge/depgraph.py`, `_serialize_tasks`) never schedules the
removal a `!!` blocker asks for when the package sits on the running root. A
removal by itself is refused, and so is an order in which the blocker owner has
to merge before the upgrade. An upgrade that merges first still solves the
blocker, `!` still overlaps, and a `ROOT` that is not the running root still
allows both.

`PORTAGE_RUNNING_ROOT` (a portuale-only override) makes the temporary root the
running root: nothing here touches the host's `/`.

Temporary roots and a generated repository. The oracle is the installed
database, the files under the root and the printed rows.
"""

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed
from test_1167_remote_unmerge import _mrg
from test_1176_blockers_stop_a_real_run import (
    APP,
    LIB,
    OLD,
    _assert_names_the_blocker,
    _binpkgs,
    _ebuild,
    _setup,
    _state,
)

APP_OLD = [("app", "1", {"RDEPEND": "!!c/p1176old"}), ("old", "1", {})]
BLOCK_LIB = "!!<c/p1176lib-2"


def _lib(app_rdepend, lib2=None):
    return [
        ("app", "1", {"RDEPEND": app_rdepend}),
        ("lib", "1", {}),
        ("lib", "2", lib2 or {}),
    ]


# name: (ebuilds, installed, world, atoms, (blocking, blocked))
REFUSED = {
    "removal": (APP_OLD, ["old-1"], [], [APP], (APP, OLD)),
    "removal_world": (APP_OLD, ["old-1"], ["old"], [APP], (APP, OLD)),
    # The installed package declares the blocker and would be removed.
    "installed_declares": (
        [("app", "1", {}), ("old", "1", {"RDEPEND": "!!c/p1176app"})],
        ["old-1"], [], [APP], (OLD, APP),
    ),
    # lib-2 needs app at run time, so app would have to merge beside lib-1.
    "order_impossible": (
        _lib(BLOCK_LIB, {"RDEPEND": "c/p1176app"}),
        ["lib-1"], ["lib"], [APP, LIB], (APP, LIB),
    ),
}

ACCEPTED = {
    # name: (ebuilds, installed, world, atoms, expected installed, gone)
    "upgrade_first": (
        _lib(BLOCK_LIB), ["lib-1"], ["lib"], [APP, LIB],
        ["app-1", "lib-2"], ["lib-1"],
    ),
    "upgrade_pulled_in": (
        _lib(f"{BLOCK_LIB} >=c/p1176lib-2"), ["lib-1"], [], [APP],
        ["app-1", "lib-2"], ["lib-1"],
    ),
    "weak_removal": (
        [("app", "1", {"RDEPEND": "!c/p1176old"}), ("old", "1", {})],
        ["old-1"], [], [APP], ["app-1"], ["old-1"],
    ),
}

FLAGS = [[], ["--tree"], ["--solver=pubgrub"]]
FLAG_IDS = ["flat", "tree", "pubgrub"]


def _running(emerge_binary, tmp_path, ebuilds, installed, world):
    root, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    return root, dict(env, PORTAGE_RUNNING_ROOT=str(root))


@pytest.mark.parametrize("flags", FLAGS, ids=FLAG_IDS)
@pytest.mark.parametrize("case", REFUSED)
def test_the_running_root_refuses_the_overlap(emerge_binary, tmp_path, case, flags):
    ebuilds, installed, world, atoms, blocker = REFUSED[case]
    root, env = _running(emerge_binary, tmp_path, ebuilds, installed, world)
    before = _state(root)
    for extra in (["--pretend"], []):
        rc, out = _emerge(emerge_binary, env, *extra, *flags, *atoms)
        assert rc == 1, out
        _assert_names_the_blocker(out, *blocker)
        assert "[uninstall" not in out, out
        assert _state(root) == before, out


# `removal_world` is left out: portuale refuses it on every root.
@pytest.mark.parametrize("case", [c for c in REFUSED if c != "removal_world"])
def test_another_root_still_allows_the_overlap(emerge_binary, tmp_path, case):
    ebuilds, installed, world, atoms, _ = REFUSED[case]
    _, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    rc, out = _emerge(emerge_binary, env, *atoms)
    assert rc == 0, out


@pytest.mark.parametrize("flags", FLAGS, ids=FLAG_IDS)
@pytest.mark.parametrize("case", ACCEPTED)
def test_the_running_root_still_solves(emerge_binary, tmp_path, case, flags):
    ebuilds, installed, world, atoms, present, gone = ACCEPTED[case]
    root, env = _running(emerge_binary, tmp_path, ebuilds, installed, world)
    rc, out = _emerge(emerge_binary, env, *flags, *atoms)
    assert rc == 0, out
    for pf in present:
        assert _installed(root, f"p1176{pf}"), out
    for pf in gone:
        assert not _installed(root, f"p1176{pf}"), out


def test_a_resumed_list_is_refused_on_the_running_root(emerge_binary, tmp_path):
    rdepend = "c/p1176lib !!c/p1176old"
    ebuilds = [("app", "1", {"RDEPEND": rdepend}), ("lib", "1", {}), ("old", "1", {})]
    root, env = _running(emerge_binary, tmp_path, ebuilds, [], [])
    repo = tmp_path / "repo"
    # The first run fails in `lib`, and `old` appears before the resume.
    _ebuild(repo, "p1176lib", die_in="preinst")
    rc, out = _emerge(emerge_binary, env, APP)
    assert rc == 1, out
    _ebuild(repo, "p1176lib")
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", OLD)
    assert rc == 0, out
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 1, out
    assert _state(root) == before, out
    assert _installed(root, "p1176old-1"), out


@pytest.mark.parametrize("case", REFUSED)
def test_a_remote_install_is_refused(emerge_binary, mrg_binary, tmp_path, case):
    ebuilds, installed, world, atoms, _ = REFUSED[case]
    client, env = _setup(emerge_binary, tmp_path, ebuilds, installed, world)
    _binpkgs(emerge_binary, env, *(f"={CATEGORY}/p1176{n}-{v}" for n, v, _ in ebuilds))
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    before = _state(client)
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--getbinpkgonly", *atoms)
    assert rc != 0, out
    assert _state(client) == before, out
