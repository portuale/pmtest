"""Backlog #1449: `--solver=pubgrub --update --deep=N` stops at level N.

An installed chain `a -> b -> c` has newer versions of all three. With
`--deep=1` the default solver updates a and its direct dependency b but
keeps c; `--deep=2` updates c too. The pubgrub path must not update the
dependencies past the bound.
"""

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


def _world(tmp_path, emerge_binary):
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/a-1": {"RDEPEND": "dev-libs/b"},
            "dev-libs/a-2": {"RDEPEND": "dev-libs/b"},
            "dev-libs/b-1": {"RDEPEND": "dev-libs/c"},
            "dev-libs/b-2": {"RDEPEND": "dev-libs/c"},
            "dev-libs/c-1": {},
            "dev-libs/c-2": {},
        },
        installed={
            "dev-libs/a-1": {"RDEPEND": "dev-libs/b"},
            "dev-libs/b-1": {"RDEPEND": "dev-libs/c"},
            "dev-libs/c-1": {},
        },
        world=["dev-libs/a"],
    )


@SOLVERS
@pytest.mark.parametrize("target", ["dev-libs/a", "@world"])
def test_deep_one_keeps_the_dependency_past_the_bound(
    tmp_path, emerge_binary, solver, target
):
    world = _world(tmp_path, emerge_binary)
    assert world.plan("--update", "--deep=1", *solver, target) == [
        "[ebuild] dev-libs/b-2",
        "[ebuild] dev-libs/a-2",
    ]


@SOLVERS
def test_deep_two_reaches_the_second_dependency_level(tmp_path, emerge_binary, solver):
    world = _world(tmp_path, emerge_binary)
    assert world.plan("--update", "--deep=2", *solver, "dev-libs/a") == [
        "[ebuild] dev-libs/c-2",
        "[ebuild] dev-libs/b-2",
        "[ebuild] dev-libs/a-2",
    ]
