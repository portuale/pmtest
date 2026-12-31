"""A plan holds only what can be built and is accepted: `--changed-deps`, `--changed-slot` and
`--newrepo` leave an installed version alone when its ebuild is masked, with every solver."""

import pytest

from playground_support import Playground, both_solvers

X = "dev-libs/p1520x"
CHANGED = [
    ("--changed-deps=y", {"RDEPEND": ""}),
    ("--changed-slot=y", {"SLOT": "0/old"}),
    ("--newrepo", {"repository": "other"}),
]


@both_solvers
@pytest.mark.parametrize("mask", ["package.mask", "keyword"])
@pytest.mark.parametrize(
    "option,installed_x", CHANGED, ids=["changed-deps", "changed-slot", "newrepo"]
)
@pytest.mark.parametrize(
    "args",
    [["-uD", "@world"], ["-D", "@world"], ["-u", X], ["--noreplace", X]],
    ids=["uD", "D", "u-named", "noreplace"],
)
def test_1520_a_masked_installed_version_is_not_rebuilt(
    emerge_binary, tmp_path, solver, mask, option, installed_x, args
):
    ebuilds = {
        f"{X}-1": {"RDEPEND": "dev-libs/p1520y"}
        | ({"KEYWORDS": "~amd64"} if mask == "keyword" else {}),
        "dev-libs/p1520y-1": {},
        "dev-libs/p1520a-1": {"RDEPEND": X},
    }
    installed = dict(ebuilds)
    installed[f"{X}-1"] = {"RDEPEND": "dev-libs/p1520y"} | installed_x
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed=installed,
        world=["dev-libs/p1520a"],
        profile={"package.mask": f"={X}-1"} if mask == "package.mask" else None,
    )
    run = playground.run("--getbinpkg=n", *solver, option, *args)
    assert run.returncode == 0, run.out
    assert f"[ebuild] {X}-1" not in Playground.rows(run), run.out
