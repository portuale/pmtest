"""The USE changes a run asks for and the plan it shows agree.

A change that nothing needs ends up in package.use for good, and a plan that
shows other flags than the changes give cannot be judged.
"""

import pytest
from playground_support import Playground


def _needs(atom, **more):
    return {"RDEPEND": atom} | more


@pytest.mark.parametrize("order", [["a", "c"], ["c", "a"]])
def test_the_plan_shows_every_change_it_asks_for(tmp_path, emerge_binary, order):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/l-1": {"IUSE": "x z"},
            "dev-libs/a-1": _needs("dev-libs/l[x]"),
            "dev-libs/c-1": _needs("dev-libs/l[z]"),
        },
    )
    run = world.run("-v", *(f"dev-libs/{name}" for name in order))
    assert run.returncode == 1
    assert 'USE="x z"' in run.stdout
    line = next(ln for ln in run.stderr.splitlines() if ln.startswith(">=dev-libs/l-1"))
    assert sorted(line.split()[1:]) == ["x", "z"]


def test_only_the_version_that_needs_a_change_gets_it(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/l-1": {"IUSE": "x"},
            "dev-libs/l-2": {"IUSE": "x"},
            "dev-libs/a-1": _needs("dev-libs/l[x]"),
            "dev-libs/b-1": _needs("=dev-libs/l-1"),
            "dev-libs/c-1": _needs("=dev-libs/l-2"),
        },
    )
    run = world.run("-v", "dev-libs/a", "dev-libs/b", "dev-libs/c")
    assert run.returncode == 1
    assert ">=dev-libs/l-2 x\n" in run.stderr
    assert "=dev-libs/l-1 x\n" not in run.stderr
    old = next(ln for ln in run.stdout.splitlines() if "] dev-libs/l-1" in ln)
    assert 'USE="-x"' in old


ONE_OF = {"IUSE": "foo +bar", "REQUIRED_USE": "^^ ( foo bar )"}
IMPLIED = {"IUSE": "foo bar", "REQUIRED_USE": "foo? ( bar )"}


@pytest.mark.parametrize("solver", ["portage", "pubgrub"])
@pytest.mark.parametrize("options", [[], ["--autounmask"]])
def test_a_change_that_breaks_required_use_says_so(
    tmp_path, emerge_binary, solver, options
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/b-1": ONE_OF, "dev-libs/a-1": _needs("dev-libs/b[foo]")},
    )
    run = world.run(f"--solver={solver}", *options, "dev-libs/a")
    assert run.returncode == 1
    assert (
        "(Change USE: +foo, this change violates use flag constraints defined by"
        " dev-libs/b-1: 'exactly-one-of ( foo bar )')"
    ) in run.stdout + run.stderr


@pytest.mark.parametrize("solver", ["portage", "pubgrub"])
@pytest.mark.parametrize(
    "metadata, note",
    [
        (IMPLIED, "It also needs USE +foo, which breaks its REQUIRED_USE: foo? ( bar )"),
        ({"IUSE": "foo"}, "It also needs USE +foo"),
        ({"IUSE": "+foo"}, None),
    ],
)
def test_a_masked_package_says_what_else_it_needs(
    tmp_path, emerge_binary, solver, metadata, note
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/b-1": metadata | {"KEYWORDS": "~amd64"},
            "dev-libs/a-1": _needs("dev-libs/b[foo]"),
        },
    )
    run = world.run(f"--solver={solver}", "dev-libs/a")
    out = run.stdout + run.stderr
    assert run.returncode == 1
    row = "- dev-libs/b-1::test (masked by: ~amd64 keyword)\n"
    assert (f"{row}  {note}\n" if note else row) in out
    assert ("It also needs" in out) is bool(note)
