"""Charter property 1: a plan that holds a provider names the consumer. Under `--deep` this is
true for a provider that only a `@world` package depends on, with either solver."""

import pytest

from playground_support import Playground, both_solvers

PROV = "dev-libs/p1502prov"
_NOTE = "\n  not merged: 2 (dev-libs/p1502h-1 needs =dev-libs/p1502prov-1)\n"


def _run(tmp_path, emerge_binary, *args):
    ebuilds = {
        f"{PROV}-1": {},
        f"{PROV}-2": {},
        "dev-libs/p1502h-1": {"RDEPEND": f"={PROV}-1"},
        "dev-libs/p1502other-1": {},
    }
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in (f"{PROV}-1", "dev-libs/p1502h-1")},
        world=["dev-libs/p1502h"],
    )
    run = playground.run("--getbinpkg=n", *args)
    assert run.returncode == 0, run.out
    return run


@both_solvers
def test_1502_a_held_dependency_of_a_world_package_is_named(emerge_binary, tmp_path, solver):
    run = _run(tmp_path, emerge_binary, *solver, "--update", "--deep", "@world")
    assert run.out.count(_NOTE) == 1, run.out


@both_solvers
def test_1502_another_request_says_nothing_about_it(emerge_binary, tmp_path, solver):
    run = _run(tmp_path, emerge_binary, *solver, "--update", "--deep", "dev-libs/p1502other")
    assert _NOTE not in run.out, run.out
