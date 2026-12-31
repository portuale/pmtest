"""Charter property 5: an update listed as "skipped due to unsatisfied dependencies" because an
installed consumer holds one of them names that consumer and the command that lets it move."""

import re

import pytest

from playground_support import Playground, both_solvers

_SKIPPED = "skipped due to unsatisfied dependencies"


def _run(tmp_path, emerge_binary, *args, needs="dev-libs/p1514p"):
    ebuilds = {
        "dev-libs/p1514p-1.0": {"SLOT": "1"},
        "dev-libs/p1514p-1.1": {"SLOT": "1"},
        "dev-libs/p1514h-1": {"RDEPEND": "=dev-libs/p1514p-1.0"},
        "dev-libs/p1514a-1": {},
        "dev-libs/p1514a-2": {"RDEPEND": f">={needs}-1.1:1"},
    }
    installed = ("dev-libs/p1514p-1.0", "dev-libs/p1514h-1", "dev-libs/p1514a-1")
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=["dev-libs/p1514h", "dev-libs/p1514a"],
    )
    run = playground.run("--getbinpkg=n", *args, "@world")
    assert run.returncode == 0, run.out
    assert Playground.rows(run) == [], run.out
    return run


@both_solvers
@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1514_the_skipped_row_names_its_holder(emerge_binary, tmp_path, solver, deep):
    run = _run(tmp_path, emerge_binary, *solver, "--update", *deep)
    holder = r", and dev-libs/p1514h-1 needs =dev-libs/p1514p-1\.0"
    # Under --deep the default solver's conflict warning shows the holder's
    # constraint, so the row does not repeat it.
    if deep and not solver:
        assert "    needs: =dev-libs/p1514p-1.0\n    by:    dev-libs/p1514h-1 (installed)\n" in run.out
        holder = ""
    assert re.search(
        r"\ndev-libs/p1514a:0 for \S+\n"
        r"  it needs >=dev-libs/p1514p-1\.1:1" + holder + r"\n"
        r"  To let it move: emerge --unmerge dev-libs/p1514h\n",
        run.out,
    ), run.out


@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1514_a_dependency_nobody_holds_is_still_listed(emerge_binary, tmp_path, deep):
    run = _run(tmp_path, emerge_binary, "--update", *deep, needs="dev-libs/p1514gone")
    assert _SKIPPED in run.out, run.out
    assert "it needs" not in run.out, run.out


@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1514_pubgrub_says_nothing_of_a_package_without_a_newer_version(
    emerge_binary, tmp_path, deep
):
    """Only a package whose own update is stopped is listed."""
    run = _run(tmp_path, emerge_binary, "--solver=pubgrub", "--update", *deep)
    assert "dev-libs/p1514h:0 for" not in run.out, run.out
