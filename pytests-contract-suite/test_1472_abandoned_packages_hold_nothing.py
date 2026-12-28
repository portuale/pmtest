"""#1472: a package that `emerge --depclean` would remove never holds an update.

Charter property 1, the abandoned-package paragraph (owner, 2026-12-28): a
package that neither @world, @system, @profile nor this run's requests need,
once the plan is done, is named and the upgrade goes on. The same for both
solvers. A package that a depclean keeps is protected as before."""

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)

LIB1 = "=dev-libs/lib-1*"


def _playground(tmp_path, emerge_binary, *, ebuilds=None, installed=None, meta=2, world=("meta",), **kwargs):
    """`old-1` pins `lib` 1 and `meta-1` needs it; `meta-2` does not. The tree
    offers `lib-2`."""
    base = {
        "lib-1": {}, "lib-2": {},
        "meta-1": {"RDEPEND": "dev-libs/old dev-libs/lib"},
        "meta-2": {"RDEPEND": "dev-libs/lib"},
        "old-1": {"RDEPEND": LIB1},
    } | (ebuilds or {})
    have = ["lib-1", f"meta-{meta}", "old-1", *(installed or ())]
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds={f"dev-libs/{pf}": md for pf, md in base.items()},
        installed={f"dev-libs/{pf}": base[pf] for pf in have},
        world=[f"dev-libs/{n}" for n in world],
        **kwargs,
    )


def _plan(playground, solver, *args):
    run = playground.run(*solver, *args)
    assert run.returncode == 0, run.out
    return sorted(row.split("/")[1] for row in playground.rows(run)), run.out


def _named(out, cpv="old-1"):
    return f"\n  dev-libs/{cpv}: its dependency" in out and "emerge --depclean" in out


@SOLVERS
def test_a_package_this_plan_abandons_holds_nothing(emerge_binary, tmp_path, solver):
    playground = _playground(tmp_path, emerge_binary, meta=1)
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == ["lib-2", "meta-2"], out
    assert _named(out), out


@SOLVERS
@pytest.mark.parametrize(
    "args", [["-uD", "@world"], ["-u", "dev-libs/lib"]], ids=["world", "atom"]
)
def test_a_package_already_abandoned_holds_nothing(emerge_binary, tmp_path, solver, args):
    playground = _playground(tmp_path, emerge_binary)
    rows, out = _plan(playground, solver, *args)
    assert rows == ["lib-2"], out
    assert _named(out), out


@SOLVERS
def test_a_package_that_stays_needed_holds(emerge_binary, tmp_path, solver):
    """`meta-1` stays, so `old` stays needed."""
    playground = _playground(tmp_path, emerge_binary, meta=1)
    rows, out = _plan(playground, solver, "-u", "dev-libs/lib")
    assert rows == [], out


@SOLVERS
@pytest.mark.parametrize("line", ["*dev-libs/base", "dev-libs/base"], ids=["system", "profile"])
def test_a_package_a_base_set_needs_holds(emerge_binary, tmp_path, solver, line):
    playground = _playground(
        tmp_path,
        emerge_binary,
        ebuilds={"base-1": {"RDEPEND": "dev-libs/old"}},
        installed=["base-1"],
        profile={"packages": line},
    )
    layout = playground.repo() / "metadata/layout.conf"
    layout.write_text(layout.read_text() + "profile-formats = profile-set\n")
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == [], out


@SOLVERS
def test_adding_the_package_to_world_protects_it(emerge_binary, tmp_path, solver):
    """Installed with `--oneshot`, `old` holds nothing (the cases above); in
    @world it does."""
    playground = _playground(tmp_path, emerge_binary, world=("meta", "old"))
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == [], out


@SOLVERS
def test_a_requested_package_is_not_abandoned(emerge_binary, tmp_path, solver):
    playground = _playground(tmp_path, emerge_binary)
    rows, out = _plan(playground, solver, "-u", "dev-libs/lib", "dev-libs/old")
    assert "lib-2" not in rows, out


@SOLVERS
def test_the_unused_arm_of_a_group_holds_nothing(emerge_binary, tmp_path, solver):
    """`meta` is content with `first`; a depclean removes `old`."""
    group = {"RDEPEND": "|| ( dev-libs/first dev-libs/old ) dev-libs/lib"}
    playground = _playground(
        tmp_path,
        emerge_binary,
        ebuilds={"first-1": {}, "meta-2": group},
        installed=["first-1"],
    )
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == ["lib-2"], out
    assert _named(out), out


@SOLVERS
def test_a_package_left_broken_does_not_hold_the_next_update(emerge_binary, tmp_path, solver):
    """A first run moved `lib` to 2 and left `old` broken. A second moves `qt`."""
    ebuilds = {
        "qt-1": {}, "qt-2": {},
        "meta-2": {"RDEPEND": "dev-libs/lib dev-libs/qt"},
        "old-1": {"RDEPEND": f"{LIB1} <dev-libs/qt-2"},
    }
    playground = _playground(tmp_path, emerge_binary, ebuilds=ebuilds, installed=["qt-1", "lib-2"])
    lib1 = playground.root / "var/db/pkg/dev-libs/lib-1"
    for entry in lib1.iterdir():
        entry.unlink()
    lib1.rmdir()
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == ["qt-2"], out
    assert _named(out), out


@SOLVERS
@pytest.mark.parametrize("meta", [1, 2], ids=["abandoned-now", "already-abandoned"])
@pytest.mark.parametrize("pin", [LIB1, ""], ids=["pin-recorded", "binding-only"])
def test_a_rebuild_of_an_abandoned_package_holds_nothing(emerge_binary, tmp_path, solver, meta, pin):
    """`old` recorded the sub-slot it was built against, and its ebuild still
    pins `lib` 1: rebuilding it must not keep `lib` back."""
    ebuilds = {
        "lib-1": {"SLOT": "0/1"}, "lib-2": {"SLOT": "0/2"},
        "old-1": {"RDEPEND": f"{LIB1} dev-libs/lib:="},
    }
    playground = _playground(tmp_path, emerge_binary, ebuilds=ebuilds, meta=meta)
    recorded = playground.root / "var/db/pkg/dev-libs/old-1/RDEPEND"
    recorded.write_text(f"{pin} dev-libs/lib:0/1=\n")
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == (["lib-2", "meta-2"] if meta == 1 else ["lib-2"]), out
    assert _named(out), out


@SOLVERS
def test_an_abandoned_package_follows_when_that_costs_nothing(emerge_binary, tmp_path, solver):
    playground = _playground(
        tmp_path, emerge_binary, ebuilds={"old-2": {"RDEPEND": "=dev-libs/lib-2*"}}
    )
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == ["lib-2", "old-2"], out
    assert "its dependency" not in out, out


@SOLVERS
def test_following_keeps_the_removals_a_blocker_causes(emerge_binary, tmp_path, solver):
    """`new` blocks `gone`, so the plan unmerges `gone` and `user`, which needs
    it. That `old` follows `lib` must not lose the removal of `user`."""
    ebuilds = {
        "old-2": {"RDEPEND": "=dev-libs/lib-2*"},
        "meta-3": {"RDEPEND": "dev-libs/lib dev-libs/new"},
        "new-1": {"RDEPEND": "!dev-libs/gone"},
        "gone-1": {},
        "user-1": {"RDEPEND": "dev-libs/gone"},
    }
    playground = _playground(
        tmp_path, emerge_binary, ebuilds=ebuilds, installed=["gone-1", "user-1"]
    )
    run = playground.run(*solver, "-uD", "@world")
    assert run.returncode == 0, run.out
    assert "] dev-libs/old-2 " in run.out, run.out
    for removed in ("user-1", "gone-1"):
        assert f"[uninstall     ] dev-libs/{removed} " in run.out, run.out


@SOLVERS
def test_a_package_this_plan_abandons_does_not_follow(emerge_binary, tmp_path, solver):
    playground = _playground(
        tmp_path, emerge_binary, ebuilds={"old-2": {"RDEPEND": "=dev-libs/lib-2*"}}, meta=1
    )
    rows, out = _plan(playground, solver, "-uD", "@world")
    assert rows == ["lib-2", "meta-2"], out
    assert _named(out), out


@SOLVERS
@pytest.mark.parametrize(
    "newer",
    ["=dev-libs/lib-2* dev-libs/gone", "=dev-libs/lib-2* <dev-libs/meta-2"],
    ids=["impossible", "costs-another-update"],
)
def test_an_abandoned_package_that_cannot_follow_is_named(emerge_binary, tmp_path, solver, newer):
    ebuilds = {"old-2": {"RDEPEND": newer}}
    playground = _playground(tmp_path, emerge_binary, ebuilds=ebuilds, meta=1)
    # `old` was already abandoned: `meta-2` is installed beside `meta-1`'s record.
    already = _playground(tmp_path / "b", emerge_binary, ebuilds=ebuilds)
    for playground, wanted in ((playground, ["lib-2", "meta-2"]), (already, ["lib-2"])):
        rows, out = _plan(playground, solver, "-uD", "@world")
        assert rows == wanted, out
        assert _named(out), out


@SOLVERS
def test_an_abandoned_package_of_the_running_root_holds_nothing(emerge_binary, tmp_path, solver):
    """The new `app` needs `lib-2` to build; `old` of the running root, in no
    set there, pins `lib` 1."""
    ebuilds = {
        "lib-1": {}, "lib-2": {},
        "app-1": {"BDEPEND": ">=dev-libs/lib-2"},
        "keep-1": {},
        "old-1": {"RDEPEND": LIB1},
    }
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={f"dev-libs/{pf}": md for pf, md in ebuilds.items()},
        host={f"dev-libs/{pf}": ebuilds[pf] for pf in ("lib-1", "keep-1", "old-1")},
    )
    world = playground.host / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text("dev-libs/keep\n")
    run = playground.run(*solver, "dev-libs/app")
    assert run.returncode == 0, run.out
    assert "dev-libs/lib-2" in run.out and _named(run.out), run.out
