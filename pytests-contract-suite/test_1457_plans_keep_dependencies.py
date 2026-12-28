"""#1457: a plan with exit status 0 leaves no dependency unmet.

Charter property 1: every package that stays installed has its runtime
dependencies; property 2: a package is built after what it needs to build. A
request that cannot have both is refused. The cases come from random trees
(`random_trees.py`), reduced by hand; the last test keeps trying new ones."""

import pytest

import random_trees
from playground_support import Playground

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


def _run(tmp_path, emerge_binary, ebuilds, installed, world, solver, *args):
    def full(packages):
        return {f"dev-libs/{pf}": {"EAPI": "8", "SLOT": f"0/{pf[-1]}", **md} for pf, md in packages.items()}

    playground = Playground(
        tmp_path, emerge_binary, ebuilds=full(ebuilds),
        installed=full({pf: {**ebuilds[pf], **md} for pf, md in installed.items()}),
        world=[f"dev-libs/{n}" for n in world],
    )
    run = playground.run("--pretend", "-uD", "--with-bdeps=y", *solver, *args)
    rows = [ln.split("] ")[1].split()[0] for ln in run.out.splitlines() if ln.startswith("[ebuild")]
    return run, rows


@SOLVERS
@pytest.mark.parametrize("key", ["DEPEND", "RDEPEND"])
def test_a_need_already_waived_for_an_installed_package_still_counts(emerge_binary, tmp_path, solver, key):
    """Installed `a` can live without its build dependency `>=e-2`, which does
    not exist. A new `b` cannot, so `b` is not planned."""
    ebuilds = {"a-2": {"BDEPEND": ">=dev-libs/e-2", "DEPEND": "dev-libs/b:="}, "b-1": {key: ">=dev-libs/e-2"}}
    run, rows = _run(tmp_path, emerge_binary, ebuilds, {"a-2": {}}, ["a"], solver, "dev-libs/a")
    assert (run.returncode, rows) == (0, []), run.out


@SOLVERS
def test_a_need_met_after_the_first_clash_counts(emerge_binary, tmp_path, solver):
    """`a` needs `<e-2`; `c`, which `a` also needs, needs `>=e-2`: impossible."""
    ebuilds = {
        "a-1": {"RDEPEND": "<dev-libs/c-2 <dev-libs/e-2"},
        "c-1": {"RDEPEND": ">=dev-libs/e-2"},
        "e-1": {}, "e-2": {},
    }
    run, _ = _run(tmp_path, emerge_binary, ebuilds, {"e-1": {}}, ["e"], solver, "@world", "dev-libs/a")
    assert run.returncode == 1, run.out
    assert "<dev-libs/e-2 required by (dev-libs/a-1:" in run.out
    assert ">=dev-libs/e-2 required by (dev-libs/c-1:" in run.out


@SOLVERS
def test_a_build_need_of_a_merge_beats_one_of_an_installed_package(emerge_binary, tmp_path, solver):
    """`b-2` needs `>=d-2` to build; installed `a` would need `<d-2` only if it
    were built again."""
    ebuilds = {
        "a-2": {"BDEPEND": "<dev-libs/d-2", "DEPEND": "dev-libs/b:="},
        "b-2": {"BDEPEND": ">=dev-libs/d-2"},
        "d-1": {}, "d-2": {},
    }
    run, rows = _run(tmp_path, emerge_binary, ebuilds, {"d-1": {}, "a-2": {}}, ["a", "d"], solver, "@world")
    assert (run.returncode, rows) == (0, ["dev-libs/d-2", "dev-libs/b-2"]), run.out


@SOLVERS
def test_one_package_with_two_opposite_needs_is_not_planned(emerge_binary, tmp_path, solver):
    """`c-2` needs `<e-2` and `>=e-2` in one build: it cannot be rebuilt."""
    ebuilds = {
        "a-2": {"DEPEND": ">=dev-libs/e-2"},
        "c-2": {"RDEPEND": "dev-libs/d:=", "BDEPEND": "<dev-libs/e-2", "DEPEND": ">=dev-libs/e-2"},
        "d-1": {}, "d-2": {}, "e-1": {}, "e-2": {},
    }
    installed = {"e-2": {}, "d-1": {}, "c-2": {"RDEPEND": "dev-libs/d:0/1="}, "a-2": {}}
    run, rows = _run(tmp_path, emerge_binary, ebuilds, installed, ["a", "c"], solver, "@world")
    assert run.returncode == 1 or "dev-libs/c-2" not in rows, run.out


@SOLVERS
def test_an_upgrade_that_clashes_with_a_new_package_is_skipped_by_name(emerge_binary, tmp_path, solver):
    """`b-2` needs `<e-2` to build, the requested `c` leads to `e-2`: `b` stays."""
    ebuilds = {
        "b-1": {}, "b-2": {"DEPEND": "dev-libs/d <dev-libs/e-2"},
        "c-2": {"RDEPEND": "dev-libs/e:="}, "d-2": {"DEPEND": ">=dev-libs/e-2"},
        "e-1": {}, "e-2": {},
    }
    run, rows = _run(tmp_path, emerge_binary, ebuilds, {"b-1": {}}, ["b"], solver, "@world", "dev-libs/c")
    assert (run.returncode, rows) == (0, ["dev-libs/e-2", "dev-libs/c-2"]), run.out
    if not solver:
        assert "\ndev-libs/b:0 for" in run.out


@SOLVERS
@pytest.mark.parametrize("first", range(0, 240, 30))
def test_random_trees_get_sound_plans(emerge_binary, tmp_path, solver, first):
    options = ("-uD", "--with-bdeps=y", *solver)
    for seed in range(first, first + 30):
        wrong = random_trees.check(seed, emerge_binary, tmp_path / str(seed), options)
        assert wrong is None, f"case {seed}: {wrong}"


@SOLVERS
@pytest.mark.parametrize("first", range(0, 240, 30))
def test_random_trees_with_use_dependencies_get_sound_plans(emerge_binary, tmp_path, solver, first):
    options = ("-uD", "--with-bdeps=y", *solver)
    for seed in range(first, first + 30):
        wrong = random_trees.check(seed, emerge_binary, tmp_path / str(seed), options, use=True)
        assert wrong is None, f"case {seed}: {wrong}"


@SOLVERS
@pytest.mark.parametrize("seed", [20054, 20198, 20260, 20417, 20434, 20503])
def test_random_tree_plans_keep_build_and_runtime_dependencies(emerge_binary, tmp_path, solver, seed):
    options = ("-uD", "--with-bdeps=y", *solver)
    wrong = random_trees.check(seed, emerge_binary, tmp_path / str(seed), options)
    assert wrong is None, f"case {seed}: {wrong}"
