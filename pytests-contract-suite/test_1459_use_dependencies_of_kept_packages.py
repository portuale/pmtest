"""#1459: a plan respects the USE dependencies of every package.

Charter property 1. An installed package may need a flag of another one, and a
merged package may need a flag the plan turned off for someone else."""

import pytest

from playground_support import Playground

FLAG = {"EAPI": "8", "IUSE": "foo"}


def _run(tmp_path, emerge_binary, ebuilds, installed, *args, world=("z",)):
    playground = Playground(
        tmp_path, emerge_binary,
        ebuilds={f"dev-libs/{pf}": {"EAPI": "8", **md} for pf, md in ebuilds.items()},
        installed={f"dev-libs/{pf}": {"EAPI": "8", **md} for pf, md in installed.items()},
        world=[f"dev-libs/{n}" for n in world],
    )
    return playground.run("--pretend", "--verbose", *args)


@pytest.mark.parametrize("kept", [True, False], ids=["in-world", "in-no-set"])
def test_an_installed_package_keeps_the_flag_it_needs_while_it_stays_needed(emerge_binary, tmp_path, kept):
    """#1472: in no set, `a` is only named."""
    ebuilds = {"a-1": {"RDEPEND": "dev-libs/b[foo]"}, "b-1": FLAG, "b-2": FLAG, "z-1": {}}
    installed = {"a-1": ebuilds["a-1"], "b-1": {**FLAG, "USE": "foo"}, "z-1": {}}
    world = ("z", "a") if kept else ("z",)
    run = _run(tmp_path, emerge_binary, ebuilds, installed, "-u", "dev-libs/b", world=world)
    if not kept:
        assert run.returncode == 0, run.out
        assert "\n  dev-libs/a-1: its dependency dev-libs/b" in run.out, run.out
        return
    assert run.returncode == 1, run.out
    assert "dev-libs/b[foo] required by (dev-libs/a-1:0/0::test, installed" in run.out
    assert "   - dev-libs/b-2 (Change USE: +foo)" in run.out


def test_two_packages_that_need_opposite_flags_are_refused(emerge_binary, tmp_path):
    ebuilds = {
        "a-1": {"RDEPEND": "dev-libs/b[foo]"},
        "c-1": {"BDEPEND": "dev-libs/b[-foo]", "RDEPEND": "dev-libs/a"},
        "b-1": FLAG, "z-1": {},
    }
    run = _run(tmp_path, emerge_binary, ebuilds, {"z-1": {}}, "dev-libs/c")
    assert run.returncode == 1, run.out


def test_the_flags_of_the_version_that_wins_are_shown(emerge_binary, tmp_path):
    """`b` first leads to `c-2`; `a` needs `c[foo]`, on in `c-1` only."""
    on = {"IUSE": "+foo"}
    ebuilds = {
        "a-1": {}, "a-2": {"RDEPEND": "dev-libs/c[foo]"}, "b-2": {"RDEPEND": "dev-libs/c dev-libs/d[foo]"},
        "c-1": on, "c-2": {"IUSE": "foo", "RDEPEND": "dev-libs/d[-foo]"}, "d-1": on, "d-2": {"IUSE": "foo"},
    }
    run = _run(tmp_path, emerge_binary, ebuilds, {"a-1": {}}, "-u", "dev-libs/a", "dev-libs/b")
    rows = [line.split("] ")[1] for line in run.out.splitlines() if line.startswith("[ebuild") and "/c-" in line]
    assert len(rows) == 1 and "c-1" in rows[0] and 'USE="foo"' in rows[0], run.out
