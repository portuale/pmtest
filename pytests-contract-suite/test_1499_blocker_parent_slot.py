"""A merging slot does not replace the other installed slots of its package.

Charter property 1: a blocker may not remove an installed slot that a staying
package needs, although the plan merges another slot of the same package."""

import pytest

from playground_support import Playground, both_solvers


@both_solvers
@pytest.mark.parametrize("merges_two", [False, True], ids=["blocker-only", "new-slot"])
def test_a_needed_slot_is_not_uninstalled(emerge_binary, tmp_path, solver, merges_two):
    """`old` needs `foo:1`; `new` blocks it, with or without pulling `foo:2`."""
    depend = "!dev-libs/p1499foo:1"
    if merges_two:
        depend = f"dev-libs/p1499foo:2 {depend}"
    ebuilds = {
        "dev-libs/p1499foo-1": {"SLOT": "1"},
        "dev-libs/p1499foo-2": {"SLOT": "2"},
        "app-misc/p1499old-1": {"RDEPEND": "dev-libs/p1499foo:1"},
        "app-misc/p1499new-1": {"RDEPEND": depend},
    }
    installed = {cpv: ebuilds[cpv] for cpv in ("dev-libs/p1499foo-1", "app-misc/p1499old-1")}
    playground = Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds, installed=installed,
        world=["app-misc/p1499old"],
    )
    run = playground.run(*solver, "app-misc/p1499new")
    removed = [row for row in Playground.rows(run) if row.startswith("[uninstall]")]
    assert not removed, run.out
    assert run.returncode == 1, run.out


@both_solvers
@pytest.mark.parametrize("merges_two", [False, True], ids=["blocker-only", "new-slot"])
def test_a_slot_needed_only_behind_a_new_package(emerge_binary, tmp_path, solver, merges_two):
    """`old` is in no set: only the new package reaches it."""
    depend = "app-misc/p1499old !dev-libs/p1499foo:1"
    if merges_two:
        depend = f"dev-libs/p1499foo:2 {depend}"
    ebuilds = {
        "dev-libs/p1499foo-1": {"SLOT": "1"},
        "dev-libs/p1499foo-2": {"SLOT": "2"},
        "app-misc/p1499old-1": {"RDEPEND": "dev-libs/p1499foo:1"},
        "app-misc/p1499new-1": {"RDEPEND": depend},
    }
    installed = {cpv: ebuilds[cpv] for cpv in ("dev-libs/p1499foo-1", "app-misc/p1499old-1")}
    playground = Playground(tmp_path, emerge_binary, ebuilds=ebuilds, installed=installed)
    run = playground.run(*solver, "app-misc/p1499new")
    removed = [row for row in Playground.rows(run) if row.startswith("[uninstall]")]
    assert not removed, run.out
    assert run.returncode == 1, run.out
