"""Backlog #1447: `--solver=pubgrub` keeps the USE dependency of a virtual atom.

`app/p` depends on `virtual/x[foo]`. The default solver checks the flag
against the virtual ebuild: missing IUSE reports no ebuild with that USE,
an available flag without it asks for the USE change, and with the flag
enabled the plan merges virtual/x with `foo` enabled. The pubgrub path
must resolve `virtual/x[foo]`, not `virtual/x`.
"""

import pytest

from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


def _world(tmp_path, emerge_binary, *, iuse="", use=""):
    return Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "app/p-1": {"RDEPEND": "virtual/x[foo]"},
            "virtual/x-1": {"IUSE": iuse, "RDEPEND": "app/a"},
            "app/a-1": {},
        },
        profile={
            "make.defaults": (
                'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
                f'USE="{use}"'
            )
        },
    )


@SOLVERS
def test_virtual_use_dep_with_missing_iuse_is_refused(
    tmp_path, emerge_binary, solver
):
    world = _world(tmp_path, emerge_binary)
    run = world.run(*solver, "app/p")
    assert run.returncode != 0, run.out
    assert "virtual/x[foo]" in run.out, run.out


@SOLVERS
def test_virtual_use_dep_without_the_flag_asks_for_the_change(
    tmp_path, emerge_binary, solver
):
    world = _world(tmp_path, emerge_binary, iuse="foo")
    run = world.run(*solver, "app/p")
    assert run.returncode != 0, run.out
    assert "virtual/x-1" in run.out and "foo" in run.out, run.out


@SOLVERS
def test_virtual_use_dep_with_the_flag_enabled_resolves(
    tmp_path, emerge_binary, solver
):
    world = _world(tmp_path, emerge_binary, iuse="foo", use="foo")
    assert world.plan(*solver, "app/p") == [
        "[ebuild] app/a-1",
        "[ebuild] virtual/x-1",
        "[ebuild] app/p-1",
    ]
