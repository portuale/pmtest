"""`--pretend --fetchonly`: the same refusals as the run it announces."""

import pytest
from playground_support import Playground

FETCH = ["--fetchonly", "--fetch-all-uri"]
SPLIT = {
    "dev-libs/a-1": {"RDEPEND": "=dev-libs/c-1"},
    "dev-libs/b-1": {"RDEPEND": "=dev-libs/c-2"},
    "dev-libs/c-1": {},
    "dev-libs/c-2": {},
}


@pytest.mark.parametrize("flag", FETCH)
def test_packages_that_block_each_other_are_shown_and_refused(
    tmp_path, emerge_binary, flag
):
    blocking = {
        "dev-libs/a-1": {"RDEPEND": "!!dev-libs/b"},
        "dev-libs/b-1": {"RDEPEND": "!!dev-libs/a"},
    }
    world = Playground(tmp_path, emerge_binary, ebuilds=blocking)
    run = world.run(flag, "dev-libs/a", "dev-libs/b")
    assert run.returncode == 1
    assert "hard blocking" in run.out
    assert "installed at the same time" in run.out
    assert world.run(flag, "dev-libs/a").returncode == 0


@pytest.mark.parametrize("flag", FETCH + ["--buildpkgonly"])
@pytest.mark.parametrize("output", [[], ["--json"]])
def test_without_backtracking_a_slot_conflict_does_not_stop_a_fetch(
    tmp_path, emerge_binary, flag, output
):
    world = Playground(tmp_path, emerge_binary, ebuilds=SPLIT)
    targets = [*output, "dev-libs/a", "dev-libs/b"]
    assert world.run("--backtrack=0", flag, *targets).returncode == 0
    assert world.run("--backtrack=0", *targets).returncode == 1
    if flag != "--buildpkgonly":
        assert world.run(flag, *targets).returncode == 1
