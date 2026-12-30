"""Charter: a rebuild the user asks for is done although a consumer holds the package at its
installed version, and every solver reaches that same end state."""

import pytest

from playground_support import Playground, both_solvers

X = "dev-libs/p1507x"


def _rows(tmp_path, emerge_binary, args, installed_x=None):
    ebuilds = {
        f"{X}-1": {"RDEPEND": "dev-libs/p1507y"},
        f"{X}-2": {},
        "dev-libs/p1507y-1": {},
        "dev-libs/p1507a-1": {"RDEPEND": f"={X}-1"},
    }
    installed = {cpv: ebuilds[cpv] for cpv in ebuilds if cpv != f"{X}-2"}
    installed[f"{X}-1"] = installed[f"{X}-1"] | {"BUILD_TIME": 5} | (installed_x or {})
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed=installed,
        world=["dev-libs/p1507a", X],
        binaries={f"{X}-1": {"RDEPEND": "dev-libs/p1507y", "BUILD_TIME": "100"}},
    )
    run = playground.run("--getbinpkg=n", *args, "@world")
    assert run.returncode == 0, run.out
    return Playground.rows(run)


@both_solvers
@pytest.mark.parametrize("options", [["-u"], ["-uD"], ["-D"]], ids=["u", "uD", "D"])
def test_1507_a_held_package_takes_its_rebuilt_binary(emerge_binary, tmp_path, solver, options):
    rows = _rows(tmp_path, emerge_binary,
                 [*solver, *options, "--usepkg", "--rebuilt-binaries=y"])
    assert f"[binary] {X}-1" in rows, rows


CHANGED = [
    ("--changed-deps=y", {"RDEPEND": ""}),
    ("--changed-slot=y", {"SLOT": "0/old"}),
    ("--newrepo", {"repository": "other"}),
]
CHANGED_IDS = ["changed-deps", "changed-slot", "newrepo"]


@both_solvers
@pytest.mark.parametrize("option,installed_x", CHANGED, ids=CHANGED_IDS)
def test_1507_a_held_package_is_rebuilt_when_asked(
    emerge_binary, tmp_path, solver, option, installed_x
):
    rows = _rows(tmp_path, emerge_binary, [*solver, "-uD", option], installed_x)
    assert f"[ebuild] {X}-1" in rows, rows


def _unheld(tmp_path, emerge_binary, installed_x, *args):
    """`x` installed and current, needed by the world package `a`."""
    ebuilds = {
        f"{X}-1": {"RDEPEND": "dev-libs/p1507y"},
        "dev-libs/p1507y-1": {},
        "dev-libs/p1507a-1": {"RDEPEND": X},
    }
    installed = dict(ebuilds)
    installed[f"{X}-1"] = ebuilds[f"{X}-1"] | installed_x
    playground = Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds, installed=installed,
        world=["dev-libs/p1507a"],
    )
    run = playground.run("--getbinpkg=n", *args)
    assert run.returncode == 0, run.out
    return Playground.rows(run)


@both_solvers
@pytest.mark.parametrize("option,installed_x", CHANGED, ids=CHANGED_IDS)
@pytest.mark.parametrize(
    "args", [["-uD", "@world"], ["-D", "@world"], [X]], ids=["uD", "D", "named"]
)
def test_1515_a_reached_package_is_rebuilt_when_asked(
    emerge_binary, tmp_path, solver, option, installed_x, args
):
    rows = _unheld(tmp_path, emerge_binary, installed_x, *solver, option, *args)
    assert rows == [f"[ebuild] {X}-1"], rows


@both_solvers
@pytest.mark.parametrize("option,installed_x", CHANGED, ids=CHANGED_IDS)
def test_1515_a_dependency_out_of_reach_is_left_alone(
    emerge_binary, tmp_path, solver, option, installed_x
):
    rows = _unheld(tmp_path, emerge_binary, installed_x, *solver, option, "-u", "@world")
    assert rows == [], rows
