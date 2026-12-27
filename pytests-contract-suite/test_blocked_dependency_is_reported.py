"""A dependency refused for its blocker is reported as blocked, not as masked.

Nobody masked it: trying an older version is portuale's own second attempt, and
a failed attempt may not replace the first answer.
"""

import pytest
from playground_support import Playground

BLOCKED = {
    "dev-libs/app-1": {"RDEPEND": "dev-libs/lib"},
    "dev-libs/lib-1": {"RDEPEND": "!!dev-libs/old"},
    "dev-libs/old-1": {},
}


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]])
@pytest.mark.parametrize("backtrack", [[], ["--backtrack=0"]])
@pytest.mark.parametrize("target", ["dev-libs/app", "dev-libs/lib"])
def test_the_blocker_is_named(tmp_path, emerge_binary, solver, backtrack, target):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=BLOCKED,
        installed={"dev-libs/old-1": {}},
        world=["dev-libs/old"],
    )
    run = world.run(*solver, *backtrack, target)
    assert run.returncode == 1
    assert "masked" not in run.out
    assert '"dev-libs/old" is hard blocking dev-libs/lib-1' in run.out


def test_an_older_version_that_does_not_block_is_used(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=BLOCKED | {"dev-libs/lib-0": {}},
        installed={"dev-libs/old-1": {}},
        world=["dev-libs/old"],
    )
    assert world.plan("dev-libs/app") == [
        "[ebuild] dev-libs/lib-0",
        "[ebuild] dev-libs/app-1",
    ]
