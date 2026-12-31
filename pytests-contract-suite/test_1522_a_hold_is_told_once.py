"""Charter property 5: a held update is told once, with its cause, the package it stops and the
command that lets it move."""

import pytest

from playground_support import Playground, both_solvers


@both_solvers
@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1522_one_hold_is_told_once(emerge_binary, tmp_path, solver, deep):
    ebuilds = {
        "dev-libs/p1522p-1.0": {"SLOT": "1"},
        "dev-libs/p1522p-1.1": {"SLOT": "1"},
        "dev-libs/p1522h-1": {"RDEPEND": "=dev-libs/p1522p-1.0"},
        "dev-libs/p1522a-1": {},
        "dev-libs/p1522a-2": {"RDEPEND": ">=dev-libs/p1522p-1.1:1"},
    }
    installed = ("dev-libs/p1522p-1.0", "dev-libs/p1522h-1", "dev-libs/p1522a-1")
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=["dev-libs/p1522h", "dev-libs/p1522a"],
    )
    run = playground.run("--getbinpkg=n", *solver, "--update", *deep, "@world")
    assert run.returncode == 0, run.out
    assert run.out.count("dev-libs/p1522h-1") == 1, run.out
    assert run.out.count("emerge --unmerge dev-libs/p1522h") == 1, run.out
    assert "dev-libs/p1522a:0 for " in run.out, run.out
    assert "\n  it needs >=dev-libs/p1522p-1.1:1" in run.out, run.out
    assert run.out.count("=dev-libs/p1522p-1.0\n") == 1, run.out
