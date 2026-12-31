"""`--changed-deps-report` lists the installed versions the run reaches whose ebuild has other
dependencies now, and every solver lists the same ones. A version nothing could rebuild (its
ebuild is masked) is not listed, as `--changed-deps` leaves it alone."""

import re

import pytest

from playground_support import Playground, both_solvers

X = "dev-libs/p1519x"


def _report(tmp_path, emerge_binary, *args, profile=None, world=("p1519d", "p1519c")):
    """`x-1` was installed without the dependency its ebuild has now. `d` needs `a`, `a`
    needs `x`; `c` has an update and `b` is new, both needing `x`."""
    ebuilds = {
        f"{X}-1": {"RDEPEND": "dev-libs/p1519y"},
        "dev-libs/p1519y-1": {},
        "dev-libs/p1519a-1": {"RDEPEND": X},
        "dev-libs/p1519b-1": {"RDEPEND": X},
        "dev-libs/p1519c-1": {},
        "dev-libs/p1519c-2": {"RDEPEND": X},
        "dev-libs/p1519d-1": {"RDEPEND": "dev-libs/p1519a"},
    }
    installed = {
        f"{X}-1": {},
        "dev-libs/p1519y-1": {},
        "dev-libs/p1519a-1": ebuilds["dev-libs/p1519a-1"],
        "dev-libs/p1519c-1": {},
        "dev-libs/p1519d-1": ebuilds["dev-libs/p1519d-1"],
    }
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed=installed,
        world=[f"dev-libs/{name}" for name in world],
        profile=profile,
    )
    run = playground.run("--getbinpkg=n", "--changed-deps-report", *args)
    assert run.returncode == 0, run.out
    return re.findall(r"^    (\S+)::test", run.stderr, re.M)


@both_solvers
@pytest.mark.parametrize(
    "args",
    [
        [X],
        ["dev-libs/p1519a"],
        ["dev-libs/p1519b"],
        ["@world"],
        ["-u", "@world"],
        ["-uD", "@world"],
        ["-D", "@world"],
        ["-u", "--deep=2", "@world"],
        ["-u", "dev-libs/p1519c"],
    ],
    ids=["named", "consumer", "new", "world", "u", "uD", "D", "deep2", "update"],
)
def test_1519_a_reached_package_is_reported(emerge_binary, tmp_path, solver, args):
    assert _report(tmp_path, emerge_binary, *solver, *args) == [f"{X}-1"]


@both_solvers
def test_1519_a_complete_graph_reaches_the_whole_world(emerge_binary, tmp_path, solver):
    args = [*solver, "-u", "--complete-graph", "@world"]
    assert _report(tmp_path, emerge_binary, *args, world=["p1519d"]) == [f"{X}-1"]


@both_solvers
@pytest.mark.parametrize(
    "args",
    [["dev-libs/p1519d"], ["--changed-deps", "-uD", "@world"]],
    ids=["out-of-reach", "changed-deps-given"],
)
def test_1519_nothing_to_report(emerge_binary, tmp_path, solver, args):
    assert _report(tmp_path, emerge_binary, *solver, *args) == []


@both_solvers
def test_1519_a_masked_version_is_not_reported(emerge_binary, tmp_path, solver):
    mask = {"package.mask": f"={X}-1"}
    assert _report(tmp_path, emerge_binary, *solver, "-uD", "@world", profile=mask) == []
