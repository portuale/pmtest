"""Backlog #1180: an upgrade that removes a blocked version merges before the
package that blocks it, whichever is named first.

With `app` blocking `<lib-2`, `lib-1` installed and `app` named first, `app`
was listed and merged before `lib-2`. If `lib-2` then failed, `app` and
`lib-1` were both installed. Portage 3.0.84 lists `lib-2` first, for `!` and
`!!` alike: `_emerge/depgraph.py`, `_validate_blockers` makes the removal of
`lib-1` a child of `app`, and `_serialize_tasks` merges `lib-2` in its place.

When `lib-2` itself needs `app` at run time the order cannot be had, and
Portage merges `app` first (on a `ROOT` other than `/`).

Temporary roots and a generated repository. The oracle is the printed rows and
the installed database.
"""

import pytest

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _rows,
)
from test_1167_remote_unmerge import _mrg
from test_1176_blockers_stop_a_real_run import APP, LIB, _binpkgs, _setup


def _ebuilds(blocker="!!", die_in=None, app_needs="", lib2=None, slot=None):
    """`app` blocks `<lib-2`; `app_needs="mid"` moves the blocker to a
    dependency of `app`."""
    atom = f"{blocker}<c/p1176lib-2"
    app = atom if app_needs != "mid" else "c/p1176mid"
    lib2 = dict(lib2 or {})
    lib1 = {}
    if die_in:
        lib2["die_in"] = die_in
    if slot:
        lib1["SLOT"], lib2["SLOT"] = slot
    ebuilds = [("app", "1", {"RDEPEND": app}), ("lib", "1", lib1), ("lib", "2", lib2)]
    if app_needs == "mid":
        ebuilds.append(("mid", "1", {"RDEPEND": atom}))
    return ebuilds


def _names(out):
    """The merge rows' package names, in order."""
    return [
        line.split(f"{CATEGORY}/p1176")[1].split("-")[0]
        for line in _rows(out)
        if line.startswith("[ebuild") or line.startswith("[binary")
    ]


ORDERS = {"owner_first": [APP, LIB], "upgrade_first": [LIB, APP]}

SHAPES = {
    "strong": ({"blocker": "!!"}, ["lib", "app"]),
    "weak": ({"blocker": "!"}, ["lib", "app"]),
    "subslot": ({"slot": ("0/1", "0/2")}, ["lib", "app"]),
    "dependency": ({"app_needs": "mid"}, ["lib", "mid", "app"]),
}


@pytest.mark.parametrize("flags", [[], ["--tree"], ["--solver=pubgrub"]],
                         ids=["flat", "tree", "pubgrub"])
@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("shape", SHAPES)
def test_the_upgrade_is_listed_first(emerge_binary, tmp_path, shape, order, flags):
    kwargs, expected = SHAPES[shape]
    _, env = _setup(emerge_binary, tmp_path, _ebuilds(**kwargs), ["lib-1"], ["lib"])
    rc, out = _emerge(emerge_binary, env, "--pretend", *flags, *ORDERS[order])
    assert rc == 0, out
    names = _names(out)
    # A tree prints parents above their dependencies.
    assert sorted(names) == sorted(expected), out
    if "--tree" not in flags:
        assert names == expected, out


@pytest.mark.parametrize("flags", [[], ["--jobs=2"], ["--usepkg"]],
                         ids=["serial", "jobs", "usepkg"])
@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("blocker", ["!!", "!"])
def test_a_failed_upgrade_leaves_no_blocked_pair(
    emerge_binary, tmp_path, blocker, order, flags
):
    ebuilds = _ebuilds(blocker, die_in="preinst")
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["lib-1"], ["lib"])
    if flags == ["--usepkg"]:
        _binpkgs(emerge_binary, env, APP, f"={LIB}-2")
    rc, out = _emerge(emerge_binary, env, *flags, *ORDERS[order])
    assert rc == 1, out
    assert _installed(root, "p1176lib-1"), out
    assert not _installed(root, "p1176app-1"), out


@pytest.mark.parametrize("order", ORDERS)
def test_keep_going_and_resume_keep_the_pair_apart(emerge_binary, tmp_path, order):
    ebuilds = _ebuilds(die_in="preinst")
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["lib-1"], ["lib"])
    for flags in (["--keep-going", *ORDERS[order]], ["--resume"]):
        rc, out = _emerge(emerge_binary, env, *flags)
        assert rc == 1, out
        assert _installed(root, "p1176lib-1"), out
        assert not _installed(root, "p1176app-1"), out


@pytest.mark.parametrize("order", ORDERS)
def test_a_remote_install_merges_the_upgrade_first(
    emerge_binary, mrg_binary, tmp_path, order
):
    ebuilds = _ebuilds(die_in="preinst")
    client, env = _setup(emerge_binary, tmp_path, ebuilds, ["lib-1"], ["lib"])
    _binpkgs(emerge_binary, env, APP, f"={LIB}-2")
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client, "--getbinpkgonly", *ORDERS[order]
    )
    assert rc != 0, out
    assert _installed(client, "p1176lib-1"), out
    assert not _installed(client, "p1176app-1"), out


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("blocker", ["!!", "!"])
def test_the_blocker_owner_goes_first_when_the_upgrade_needs_it(
    emerge_binary, tmp_path, blocker, order
):
    ebuilds = _ebuilds(blocker, lib2={"RDEPEND": "c/p1176app"})
    root, env = _setup(emerge_binary, tmp_path, ebuilds, ["lib-1"], ["lib"])
    rc, out = _emerge(emerge_binary, env, "--pretend", *ORDERS[order])
    assert rc == 0, out
    assert _names(out) == ["app", "lib"], out
    rc, out = _emerge(emerge_binary, env, *ORDERS[order])
    assert rc == 0, out
    assert _installed(root, "p1176app-1"), out
    assert _installed(root, "p1176lib-2"), out
    assert not _installed(root, "p1176lib-1"), out
