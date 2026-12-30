"""A merging slot does not stop another installed slot needing its dependencies.

Charter property 1: `foo:1` stays in @world, so what `aiuto` (needed only by
`foo:1`) requires of `base` still counts when the plan merges `foo:2`."""

import pytest

from playground_support import Playground, both_solvers

#: How the request reaches the newer `base`.
REQUESTS = pytest.mark.parametrize(
    "request_args",
    [
        ["dev-libs/p1499base"],
        ["--update", "dev-libs/p1499base"],
        ["--update", "--deep", "@world"],
    ],
    ids=["atom", "update", "world"],
)
MERGES = pytest.mark.parametrize("merges_two", [False, True], ids=["control", "new-slot"])


def _run(tmp_path, emerge_binary, solver, request_args, merges_two, installed_dep, tree_dep, subs):
    ebuilds = {
        "dev-libs/p1499base-1": {"SLOT": subs[0]},
        "dev-libs/p1499base-2": {"SLOT": subs[1]},
        "dev-libs/p1499aiuto-1": {"RDEPEND": tree_dep},
        "dev-libs/p1499lib-1": {"SLOT": "1", "RDEPEND": "dev-libs/p1499aiuto"},
        "dev-libs/p1499lib-2": {"SLOT": "2"},
    }
    installed = {
        "dev-libs/p1499base-1": ebuilds["dev-libs/p1499base-1"],
        "dev-libs/p1499aiuto-1": {"RDEPEND": installed_dep},
        "dev-libs/p1499lib-1": ebuilds["dev-libs/p1499lib-1"],
    }
    playground = Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds, installed=installed,
        world=["dev-libs/p1499lib:1"],
    )
    extra = ["dev-libs/p1499lib:2"] if merges_two else []
    return playground.run(*solver, *request_args, *extra)


@both_solvers
@REQUESTS
@MERGES
def test_a_version_pin_behind_a_staying_slot(
    emerge_binary, tmp_path, solver, request_args, merges_two
):
    dep = "=dev-libs/p1499base-1"
    run = _run(tmp_path, emerge_binary, solver, request_args, merges_two, dep, dep, ("0", "0"))
    moved = "[ebuild] dev-libs/p1499base-2" in Playground.rows(run)
    assert not moved or run.returncode == 1, run.out


@both_solvers
@REQUESTS
@MERGES
def test_a_slot_binding_behind_a_staying_slot(
    emerge_binary, tmp_path, solver, request_args, merges_two
):
    run = _run(
        tmp_path, emerge_binary, solver, request_args, merges_two,
        "dev-libs/p1499base:0/1=", "dev-libs/p1499base:=", ("0/1", "0/2"),
    )
    rows = Playground.rows(run)
    if "[ebuild] dev-libs/p1499base-2" in rows and run.returncode == 0:
        assert "[ebuild] dev-libs/p1499aiuto-1" in rows, run.out


@both_solvers
@MERGES
def test_without_the_pin_base_moves(emerge_binary, tmp_path, solver, merges_two):
    """The tests above discriminate only if an unpinned `base` is updated."""
    run = _run(
        tmp_path, emerge_binary, solver, ["--update", "--deep", "@world"], merges_two,
        "dev-libs/p1499base", "dev-libs/p1499base", ("0", "0"),
    )
    assert "[ebuild] dev-libs/p1499base-2" in Playground.rows(run), run.out
