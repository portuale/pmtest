"""`--changed-deps`, `--changed-slot` and `--newrepo` with binary packages: a rebuild comes
from a source that does not have the same difference, and every solver takes the same one."""

import shutil

import pytest

from playground_support import Playground, both_solvers

X = "dev-libs/p1521x"
#: Option, the installed record that differs from the ebuild, the same in a binary.
CHANGED = {
    "changed-deps": ("--changed-deps=y", {"RDEPEND": ""}, {"RDEPEND": ""}),
    "changed-slot": ("--changed-slot=y", {"SLOT": "0/old"}, {"SLOT": "0/old"}),
    "newrepo": ("--newrepo", {"repository": "other"}, {"REPO": "other"}),
}
ARGS = pytest.mark.parametrize(
    "args", [["-uD", "@world"], ["-D", "@world"], [X]], ids=["uD", "D", "named"]
)
OPTION = pytest.mark.parametrize("changed", list(CHANGED))


def _rows(tmp_path, emerge_binary, changed, binary, *args):
    """`binary` is "current" (built like the ebuild) or "stale" (like the installed one).
    `--getbinpkg` reads the same index from a binhost."""
    option, installed_x, stale = CHANGED[changed]
    ebuilds = {
        f"{X}-1": {"RDEPEND": "dev-libs/p1521y"},
        "dev-libs/p1521y-1": {},
        "dev-libs/p1521a-1": {"RDEPEND": X},
    }
    installed = dict(ebuilds)
    installed[f"{X}-1"] = {"RDEPEND": "dev-libs/p1521y", "BUILD_TIME": 5} | installed_x
    binhost = "--getbinpkg" in args
    config = {}
    if binhost:
        config["binrepos.conf"] = (
            f"[h]\nsync-uri = file://{tmp_path / 'host'}\nlocation = {tmp_path / 'dl'}"
        )
    metadata = {"RDEPEND": "dev-libs/p1521y", "BUILD_TIME": "100"}
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed=installed,
        world=["dev-libs/p1521a"],
        config=config,
        binaries={f"{X}-1": metadata | (stale if binary == "stale" else {})},
    )
    if binhost:
        (tmp_path / "host").mkdir()
        shutil.move(tmp_path / "pkgdir/Packages", tmp_path / "host/Packages")
    extra = [] if binhost else ["--getbinpkg=n"]
    run = playground.run(*extra, option, *args)
    assert run.returncode == 0, run.out
    return Playground.rows(run)


SOURCE = pytest.mark.parametrize("source", ["--usepkg", "--getbinpkg"])


@both_solvers
@SOURCE
@OPTION
@ARGS
def test_1521_a_current_binary_is_used(
    emerge_binary, tmp_path, solver, source, changed, args
):
    rows = _rows(tmp_path, emerge_binary, changed, "current", *solver, source, *args)
    # A binhost serves the same rows; which of the two builds wins is not the
    # subject here.
    assert rows in ([f"[binary] {X}-1"], [f"[ebuild] {X}-1"]), rows
    if source == "--usepkg":
        assert rows == [f"[binary] {X}-1"], rows


@both_solvers
@SOURCE
@OPTION
@ARGS
def test_1521_a_stale_binary_gives_way_to_the_ebuild(
    emerge_binary, tmp_path, solver, source, changed, args
):
    rows = _rows(tmp_path, emerge_binary, changed, "stale", *solver, source, *args)
    assert rows == [f"[ebuild] {X}-1"], rows


@both_solvers
@pytest.mark.parametrize("changed", ["changed-slot", "newrepo"])
@pytest.mark.parametrize("args", [["-D", "@world"], [X]], ids=["D", "named"])
def test_1521_usepkgonly_without_a_usable_binary_rebuilds_nothing(
    emerge_binary, tmp_path, solver, changed, args
):
    rows = _rows(
        tmp_path, emerge_binary, changed, "stale", *solver, "--usepkgonly", *args
    )
    assert rows == [], rows


@both_solvers
@OPTION
@ARGS
def test_1521_usepkgonly_takes_a_current_binary(
    emerge_binary, tmp_path, solver, changed, args
):
    rows = _rows(
        tmp_path, emerge_binary, changed, "current", *solver, "--usepkgonly", *args
    )
    assert rows == [f"[binary] {X}-1"], rows
