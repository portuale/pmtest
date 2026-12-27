"""An installed package without a usable ebuild stays; a virtual is no level
of `--deep=N`."""

import pytest
from playground_support import Playground, both_solvers


def _only_masked(tmp_path, emerge):
    return Playground(
        tmp_path,
        emerge,
        ebuilds={
            "dev-libs/a-1": {"KEYWORDS": "~amd64"},
            "dev-libs/a-2": {"KEYWORDS": "~amd64", "SLOT": "2"},
            "dev-libs/a-3": {"SLOT": "3"},
        },
        installed={"dev-libs/a-1": {}},
        world=["dev-libs/a:0"],
    )


@both_solvers
@pytest.mark.parametrize("option", ["--update", "--noreplace", "--newuse"])
def test_nothing_to_merge_keeps_the_installed_version(
    tmp_path, emerge_binary, solver, option
):
    world = _only_masked(tmp_path, emerge_binary)
    run = world.run(*solver, option, "dev-libs/a:0")
    assert (run.returncode, world.rows(run)) == (0, []), run.out


@both_solvers
@pytest.mark.parametrize(
    "args",
    [["dev-libs/a:0"], ["--update", "dev-libs/a:2"], ["--update", "=dev-libs/a-2"]],
    ids=["reinstall", "slot-not-installed", "version-not-installed"],
)
def test_a_masked_version_that_must_be_merged_is_an_error(
    tmp_path, emerge_binary, solver, args
):
    run = _only_masked(tmp_path, emerge_binary).run(*solver, *args)
    assert run.returncode != 0
    assert "masked" in run.out


@both_solvers
@pytest.mark.parametrize(
    "category, depth, updated",
    [
        ("virtual", 1, {"q"}),
        ("virtual", 2, {"q", "l"}),
        ("dev-libs", 1, set()),
        ("dev-libs", 2, {"q"}),
        ("dev-libs", 3, {"q", "l"}),
    ],
)
def test_a_virtual_adds_no_level_to_deep(
    tmp_path, emerge_binary, solver, category, depth, updated
):
    installed = {
        "app-misc/p-1": {"RDEPEND": f"{category}/v"},
        f"{category}/v-1": {"RDEPEND": "dev-libs/q"},
        "dev-libs/q-1": {"RDEPEND": "dev-libs/l"},
        "dev-libs/l-1": {},
    }
    newer = {"dev-libs/q-2": {"RDEPEND": "dev-libs/l"}, "dev-libs/l-2": {}}
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=installed | newer,
        installed=installed,
        world=["app-misc/p"],
    )
    plan = set(world.plan(*solver, "--update", f"--deep={depth}", "@world"))
    wanted = {f"[ebuild] dev-libs/{name}-2" for name in updated}
    if solver:
        # It also updates what an updated package needs, past the limit.
        assert plan >= wanted
    else:
        assert plan == wanted
