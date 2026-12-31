"""Charter property 5: a masked installed package that the request names is reported, with every
solver."""

import pytest

from playground_support import Playground, both_solvers

X = "dev-libs/p1520x"


@both_solvers
@pytest.mark.parametrize("args", [["-u", X], ["--noreplace", X]], ids=["u-named", "noreplace"])
def test_1523_a_named_masked_installed_package_is_reported(emerge_binary, tmp_path, solver, args):
    ebuilds = {
        f"{X}-1": {"RDEPEND": "dev-libs/p1520y"},
        "dev-libs/p1520y-1": {},
        "dev-libs/p1520a-1": {"RDEPEND": X},
    }
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed=ebuilds,
        world=["dev-libs/p1520a"],
        profile={"package.mask": f"={X}-1"},
    )
    run = playground.run("--getbinpkg=n", *solver, *args)
    assert run.returncode == 0, run.out
    assert "The following installed packages are masked:" in run.out, run.out
    assert run.out.count(f"- {X}-1::test (masked by: package.mask)") == 1, run.out
