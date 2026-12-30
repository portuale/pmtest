"""Charter: every solver reaches the same end state. A package held by a consumer is still
rebuilt when its USE changed and `--newuse` asks for it."""

import pytest

from playground_support import Playground, both_solvers


@both_solvers
@pytest.mark.parametrize(
    "options",
    [["-uDN"], ["-uN"], ["-DN"], ["--update", "--deep", "--changed-use"]],
    ids=["uDN", "uN", "DN", "changed-use"],
)
def test_1506_a_held_package_is_rebuilt_for_its_use(emerge_binary, tmp_path, solver, options):
    ebuilds = {
        "dev-libs/p1506x-1": {"IUSE": "f"},
        "dev-libs/p1506x-2": {"IUSE": "f"},
        "dev-libs/p1506a-1": {"RDEPEND": "=dev-libs/p1506x-1"},
    }
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={
            "dev-libs/p1506x-1": {"IUSE": "f", "USE": "f"},
            "dev-libs/p1506a-1": {"RDEPEND": "=dev-libs/p1506x-1"},
        },
        world=["dev-libs/p1506a", "dev-libs/p1506x"],
    )
    run = playground.run("--getbinpkg=n", *solver, *options, "@world")
    assert run.returncode == 0, run.out
    assert Playground.rows(run) == ["[ebuild] dev-libs/p1506x-1"], run.out
