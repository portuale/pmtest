"""Backlog #1450: `--onlydeps` does not count the requested package in slots.

The target is not merged, so a dependency may select another version in
its slot, and a new sub-slot of the target rebuilds no consumer. Two
dependency versions still collide when both are actually needed.
"""

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


@SOLVERS
def test_onlydeps_target_does_not_conflict_with_its_dependency(
    tmp_path, emerge_binary, solver
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/app-1": {"RDEPEND": "dev-libs/dep"},
            "dev-libs/app-2": {},
            "dev-libs/dep-1": {"RDEPEND": "=dev-libs/app-2"},
        },
    )
    assert world.plan("--onlydeps", *solver, "=dev-libs/app-1") == [
        "[ebuild] dev-libs/app-2",
        "[ebuild] dev-libs/dep-1",
    ]


@SOLVERS
def test_two_required_versions_in_one_slot_still_conflict(
    tmp_path, emerge_binary, solver
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/app-1": {"RDEPEND": "dev-libs/dep dev-libs/other"},
            "dev-libs/app-2": {},
            "dev-libs/dep-1": {"RDEPEND": "=dev-libs/app-2"},
            "dev-libs/other-1": {"RDEPEND": "=dev-libs/app-1"},
        },
    )
    run = world.run("--onlydeps", *solver, "=dev-libs/app-1")
    assert run.returncode != 0, run.out
    assert "slot conflict" in run.out, run.out


@SOLVERS
def test_onlydeps_target_new_subslot_rebuilds_nothing(
    tmp_path, emerge_binary, solver
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/app-1": {},
            "dev-libs/app-2": {"SLOT": "0/2", "RDEPEND": "dev-libs/dep"},
            "dev-libs/dep-1": {},
            "dev-libs/user-1": {"RDEPEND": "dev-libs/app:="},
        },
        installed={
            "dev-libs/app-1": {},
            "dev-libs/user-1": {"RDEPEND": "dev-libs/app:0/0="},
        },
        world=["dev-libs/user"],
    )
    assert world.plan("--onlydeps", *solver, "dev-libs/app") == [
        "[ebuild] dev-libs/dep-1"
    ]
    assert world.plan(*solver, "dev-libs/app") == [
        "[ebuild] dev-libs/dep-1",
        "[ebuild] dev-libs/app-2",
        "[ebuild] dev-libs/user-1",
    ]
