"""#1451: a row of the running root shows what that root has installed.

`lib-1` is in the target root only, so `lib-2` is new on the running root;
`old-1` is on the running root, so `old-2` is an update there."""

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)

EBUILDS = {
    "dev-libs/app-1": {"EAPI": "8", "BDEPEND": "dev-libs/lib >=dev-libs/old-2"},
    "dev-libs/lib-1": {"EAPI": "8"},
    "dev-libs/lib-2": {"EAPI": "8"},
    "dev-libs/old-1": {"EAPI": "8"},
    "dev-libs/old-2": {"EAPI": "8"},
}


@SOLVERS
@pytest.mark.parametrize("options", [[], ["--root-deps"]], ids=["default", "root-deps"])
def test_a_row_reads_its_own_root(emerge_binary, tmp_path, options, solver):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=EBUILDS,
        installed={"dev-libs/lib-1": {"EAPI": "8"}},
        host={"dev-libs/old-1": {"EAPI": "8"}},
    )
    got = world.run("--pretend", *options, *solver, "dev-libs/app")
    assert got.returncode == 0, got.out
    rows = [line.strip() for line in got.out.splitlines() if line.startswith("[ebuild")]
    assert rows == [
        f"[ebuild  N     ] dev-libs/lib-2 to {world.host}",
        f"[ebuild     U  ] dev-libs/old-2 [1] to {world.host}",
        f"[ebuild  N     ] dev-libs/app-1 to {world.root}",
    ]
