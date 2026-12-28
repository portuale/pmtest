"""#1454: two packages that ask opposite USE of the same version of a third.

`a` needs `b[foo]`, which the installed `b` has; another package needs
`b[-foo]`. No plan can satisfy both, so none may be offered, whatever the
order of the arguments, and the report names both sides."""

import itertools

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)

EBUILDS = {
    "dev-libs/a-1": {"EAPI": "8", "RDEPEND": "dev-libs/b[foo]"},
    "dev-libs/b-1": {"EAPI": "8", "IUSE": "foo"},
    "dev-libs/c-1": {"EAPI": "8", "IUSE": "foo", "RDEPEND": "dev-libs/b[foo=]"},
    "dev-libs/d-1": {"EAPI": "8", "RDEPEND": "dev-libs/b[-foo]"},
    "dev-libs/w-1": {"EAPI": "8", "RDEPEND": "dev-libs/x"},
    "dev-libs/x-1": {"EAPI": "8", "RDEPEND": "dev-libs/c"},
    "dev-libs/x-2": {"EAPI": "8", "RDEPEND": "dev-libs/missing"},
}
INSTALLED = {
    "dev-libs/b-1": {"EAPI": "8", "IUSE": "foo", "USE": "foo"},
    "dev-libs/c-1": {"EAPI": "8", "IUSE": "foo", "USE": "foo", "RDEPEND": "dev-libs/b[foo]"},
}


def _run(tmp_path, emerge_binary, installed, *args):
    world = Playground(tmp_path, emerge_binary, ebuilds=EBUILDS, installed=installed, world=[])
    return world.run("--pretend", *args)


@SOLVERS
@pytest.mark.parametrize(
    "order", list(itertools.permutations(["dev-libs/a", "dev-libs/d"])), ids=lambda o: o[0][-1]
)
def test_opposite_use_deps_are_a_conflict(emerge_binary, tmp_path, order, solver):
    got = _run(tmp_path, emerge_binary, INSTALLED, *solver, *order)
    assert got.returncode == 1, got.out
    assert "dev-libs/b[foo] required by (dev-libs/a-1:" in got.out
    assert "dev-libs/b[-foo] required by (dev-libs/d-1:" in got.out


@SOLVERS
@pytest.mark.parametrize(
    "order", list(itertools.permutations(["dev-libs/a", "dev-libs/c"])), ids=lambda o: o[0][-1]
)
def test_a_use_dep_that_follows_the_parent_counts_too(emerge_binary, tmp_path, order, solver):
    """`c` is rebuilt with `-foo`, so its `b[foo=]` asks for `-foo`."""
    got = _run(tmp_path, emerge_binary, INSTALLED, *solver, *order)
    assert got.returncode == 1, got.out
    assert "dev-libs/b[foo] required by (dev-libs/a-1:" in got.out
    assert "dev-libs/b[foo=] required by (dev-libs/c-1:" in got.out
    assert "- dev-libs/b-1 (Change USE: +foo)" in got.out
    assert "- dev-libs/c-1 (Change USE: +foo)" in got.out


@SOLVERS
def test_the_way_out_is_shown_when_only_a_later_try_finds_it(emerge_binary, tmp_path, solver):
    """`x-2` cannot be installed; the try with `x-1` meets the conflict."""
    installed = {"dev-libs/b-1": INSTALLED["dev-libs/b-1"]}
    got = _run(tmp_path, emerge_binary, installed, *solver, "dev-libs/a", "dev-libs/w")
    assert got.returncode == 1, got.out
    assert "It might be possible to solve this slot collision" in got.out
    assert "- dev-libs/c-1 (Change USE: +foo)" in got.out


@SOLVERS
def test_installed_world_consumer_keeps_its_use_dep(emerge_binary, tmp_path, solver):
    """An installed world package keeps requiring its USE dependency."""
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/b-1": {"IUSE": "foo"},
            "dev-libs/d-1": {"RDEPEND": "dev-libs/b[-foo]"},
            "dev-libs/z-1": {"RDEPEND": "dev-libs/b[foo]"},
        },
        installed={
            "dev-libs/b-1": {"IUSE": "foo", "USE": "foo"},
            "dev-libs/z-1": {"RDEPEND": "dev-libs/b[foo]"},
        },
        world=["dev-libs/z"],
    )
    got = world.run("--pretend", *solver, "dev-libs/d")
    assert got.returncode == 1, got.out
    assert "dev-libs/b[foo] required by (dev-libs/z-1:" in got.out
    assert "dev-libs/b[-foo] required by (dev-libs/d-1:" in got.out
