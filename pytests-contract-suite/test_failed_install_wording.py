"""A failure says which half failed: building a package or installing it."""

import pytest
from playground_support import Playground

FEATURES = (
    'FEATURES="-news -network-sandbox -ipc-sandbox -pid-sandbox'
    ' -usersandbox -userpriv -sandbox"\n'
)


def _merge(tmp_path, emerge_binary, phase, *args):
    ebuild = {
        "S": "${WORKDIR}",
        "DEFINED_PHASES": phase.removeprefix("src_").removeprefix("pkg_"),
        "functions": f"{phase}() {{\n\tdie broken\n}}\n",
    }
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/app-1": ebuild},
        config={"make.conf": FEATURES},
    )
    (tmp_path / "build").mkdir()
    run = world.run("dev-libs/app", *args, pretend=False)
    assert run.returncode == 1, run.out
    return world, run.out


@pytest.mark.parametrize("jobs", [[], ["--jobs=2"]])
@pytest.mark.parametrize(
    "phase,said,not_said",
    [
        ("src_install", "Failed to emerge", "Failed to install"),
        ("pkg_preinst", "Failed to install", "Failed to emerge"),
    ],
)
def test_the_failed_half_is_named(
    tmp_path, emerge_binary, jobs, phase, said, not_said
):
    world, out = _merge(tmp_path, emerge_binary, phase, *jobs)
    assert f">>> {said} dev-libs/app-1" in out
    assert f">>> {not_said}" not in out
    assert "build.log" in out
    assert not (world.root / "var/db/pkg/dev-libs/app-1").exists()


def test_a_binary_that_cannot_be_installed_says_so(tmp_path, emerge_binary):
    world, _ = _merge(tmp_path, emerge_binary, "pkg_preinst", "--buildpkg")
    run = world.run("--usepkgonly", "dev-libs/app", pretend=False)
    assert run.returncode == 1
    assert ">>> Failed to install dev-libs/app-1" in run.out
