"""Charter property 5: a held update names the command that lets it move, also when the conflict
warning is its only report."""

import pytest

from playground_support import Playground, both_solvers


@both_solvers
def test_1524_the_only_report_of_a_hold_gives_a_command(emerge_binary, tmp_path, solver):
    ebuilds = {
        "dev-libs/p1522p-1.0": {"SLOT": "1"},
        "dev-libs/p1522p-1.1": {"SLOT": "1"},
        "dev-libs/p1522h-1": {"RDEPEND": "=dev-libs/p1522p-1.0"},
    }
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in ("dev-libs/p1522p-1.0", "dev-libs/p1522h-1")},
        world=["dev-libs/p1522h", "dev-libs/p1522p:1"],
    )
    run = playground.run("--getbinpkg=n", *solver, "--update", "--deep", "@world")
    assert run.returncode == 0, run.out
    assert run.out.count("To let it move: emerge --unmerge dev-libs/p1522h\n") == 1, run.out
