"""A package the user asks for is rebuilt even when a consumer pins its version.

`x-2` is visible but `a` needs `=x-1`, so the plan holds `x` at `x-1`. A request
for `x` that is not selective still reinstalls it."""

import pytest

from playground_support import Playground, both_solvers

REINSTALL = "[ebuild] dev-libs/p1501x-1"


def _rows(tmp_path, emerge_binary, solver, request_args, newer=True):
    ebuilds = {
        "dev-libs/p1501x-1": {},
        "dev-libs/p1501a-1": {"RDEPEND": "=dev-libs/p1501x-1"},
    }
    if newer:
        ebuilds["dev-libs/p1501x-2"] = {}
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={
            "dev-libs/p1501x-1": {},
            "dev-libs/p1501a-1": ebuilds["dev-libs/p1501a-1"],
        },
        world=["dev-libs/p1501a", "dev-libs/p1501x"],
    )
    run = playground.run(*solver, *request_args)
    assert run.returncode == 0, run.out
    return run


@both_solvers
@pytest.mark.parametrize("newer", [True, False], ids=["held", "control-no-newer"])
@pytest.mark.parametrize(
    "request_args",
    [
        ["dev-libs/p1501x"],
        ["--oneshot", "dev-libs/p1501x:0"],
        ["@world"],
        ["--emptytree", "dev-libs/p1501x"],
    ],
    ids=["atom", "slot-atom", "world", "emptytree"],
)
def test_a_requested_held_package_is_reinstalled(
    emerge_binary, tmp_path, solver, request_args, newer
):
    run = _rows(tmp_path, emerge_binary, solver, request_args, newer)
    assert REINSTALL in Playground.rows(run), run.out


@both_solvers
@pytest.mark.parametrize(
    "request_args",
    [
        ["--update", "dev-libs/p1501x"],
        ["--noreplace", "dev-libs/p1501x"],
        ["--update", "--deep", "@world"],
        ["dev-libs/p1501a"],
    ],
    ids=["update", "noreplace", "update-world", "other-atom"],
)
def test_a_provider_not_asked_to_merge_again_is_left_alone(
    emerge_binary, tmp_path, solver, request_args
):
    run = _rows(tmp_path, emerge_binary, solver, request_args)
    assert REINSTALL not in Playground.rows(run), run.out
