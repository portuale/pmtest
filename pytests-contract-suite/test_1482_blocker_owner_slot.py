"""When one slot of a package merges, its other installed slots are judged on
their own.

Charter property 1: an installed slot that no set and no request needs, once the
plan is done, holds nothing, although another slot of the same package merges. A
slot that is needed keeps every package it depends on."""

import pytest

from playground_support import Playground, both_solvers

#: Whether `q-2` is installed before the run (a reinstall) or new.
MERGES = pytest.mark.parametrize("installed_two", [False, True], ids=["new", "reinstall"])


def _removed(run):
    return [row for row in Playground.rows(run) if row.startswith("[uninstall]")]


@both_solvers
def test_an_abandoned_slot_holds_nothing(emerge_binary, tmp_path, solver):
    """`p1231x:1` blocks `p1231b` and nothing needs it."""
    ebuilds = {
        "dev-libs/p1231b-1": {},
        "dev-libs/p1231x-1": {"SLOT": "1", "RDEPEND": "!dev-libs/p1231b"},
        "dev-libs/p1231x-2": {"SLOT": "2"},
    }
    installed = {cpv: ebuilds[cpv] for cpv in ("dev-libs/p1231x-1", "dev-libs/p1231x-2")}
    playground = Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds, installed=installed,
        world=["dev-libs/p1231x:2"],
    )
    run = playground.run(*solver, "dev-libs/p1231b", "dev-libs/p1231x:2")
    assert run.returncode == 0, run.out
    assert _removed(run) == ["[uninstall] dev-libs/p1231x-1"], run.out


def _staying(tmp_path, emerge_binary, ebuilds, installed_two):
    """`q:1` and `q:2` are in @world; `q-1` needs `dev-libs/t`."""
    ebuilds = {
        "dev-libs/b-1": {},
        "dev-libs/t-1": {},
        "dev-libs/q-1": {"SLOT": "1", "RDEPEND": "dev-libs/t"},
        "dev-libs/q-2": {"SLOT": "2"},
    } | ebuilds
    have = ["dev-libs/q-1", "dev-libs/t-1", *(["dev-libs/q-2"] if installed_two else [])]
    return Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in have},
        world=["dev-libs/q:1", "dev-libs/q:2"],
    )


@both_solvers
@MERGES
def test_a_staying_slot_still_parents(emerge_binary, tmp_path, solver, installed_two):
    """`b` blocks `t`, which the staying `q:1` needs."""
    playground = _staying(
        tmp_path, emerge_binary, {"dev-libs/b-1": {"RDEPEND": "!dev-libs/t"}}, installed_two
    )
    run = playground.run(*solver, "dev-libs/b", "dev-libs/q:2")
    assert run.returncode == 1, run.out
    assert "soft blocking dev-libs/b-1)" in run.out, run.out
    assert not _removed(run), run.out


@both_solvers
@MERGES
def test_a_staying_slot_keeps_a_blocking_owner(emerge_binary, tmp_path, solver, installed_two):
    """`t` blocks `b`, and the staying `q:1` needs `t`."""
    playground = _staying(
        tmp_path, emerge_binary, {"dev-libs/t-1": {"RDEPEND": "!dev-libs/b"}}, installed_two
    )
    run = playground.run(*solver, "dev-libs/b", "dev-libs/q:2")
    assert run.returncode == 1, run.out
    assert "soft blocking dev-libs/t-1)" in run.out, run.out
    assert not _removed(run), run.out


@both_solvers
@MERGES
def test_a_slot_only_a_merging_package_needs_keeps_its_deps(
    emerge_binary, tmp_path, solver, installed_two
):
    """`q:1` is in no set; the new `app` needs it, and it needs `t`."""
    ebuilds = {
        "dev-libs/app-1": {"RDEPEND": "dev-libs/q:1"},
        "dev-libs/b-1": {"RDEPEND": "!dev-libs/t"},
        "dev-libs/t-1": {},
        "dev-libs/q-1": {"SLOT": "1", "RDEPEND": "dev-libs/t"},
        "dev-libs/q-2": {"SLOT": "2"},
    }
    have = ["dev-libs/q-1", "dev-libs/t-1", *(["dev-libs/q-2"] if installed_two else [])]
    playground = Playground(
        tmp_path, emerge_binary, ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in have}, world=["dev-libs/q:2"],
    )
    run = playground.run(*solver, "dev-libs/app", "dev-libs/b", "dev-libs/q:2")
    assert run.returncode == 1, run.out
    assert not _removed(run), run.out
