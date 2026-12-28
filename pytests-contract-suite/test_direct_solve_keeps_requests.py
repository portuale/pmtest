"""Solving a slot conflict in place must not lose what the user asked for.

The expected plans come from the charter, not from a Portage run: a requested
package is installed, an unneeded one is not, the same command gives the same
plan, and a dependency on `virtual/x[flag]` is met or reported.

Every scenario pits `x-2` against `x-1`: `d/a` wants any `x`, `d/b` wants an
older one, so `x-2` and what only it needs leave the plan.
"""

import pytest

from small_world_support import SmallWorld

SOLVERS = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)


def _conflict(x2_needs, w2_needs="", extra=()):
    return [
        {"cpv": "dev-libs/a-1", "rdepend": "dev-libs/x dev-libs/w dev-libs/b"},
        {"cpv": "dev-libs/b-1", "rdepend": "<dev-libs/x-2 <dev-libs/w-2"},
        {"cpv": "dev-libs/x-1"},
        {"cpv": "dev-libs/x-2", "rdepend": x2_needs},
        {"cpv": "dev-libs/w-1"},
        {"cpv": "dev-libs/w-2", "rdepend": w2_needs},
        *extra,
    ]


@SOLVERS
def test_a_requested_package_stays_when_the_loser_needed_it(emerge_binary, tmp_path, solver):
    world = SmallWorld(
        tmp_path, emerge_binary, _conflict("dev-libs/y", extra=[{"cpv": "dev-libs/y-1"}])
    )
    for order in (["dev-libs/a", "dev-libs/y"], ["dev-libs/y", "dev-libs/a"]):
        plan = world.plan(*solver, "--backtrack=0", *order)
        assert "dev-libs/y-1" in plan, plan
        assert "dev-libs/x-2" not in plan, plan
    assert "dev-libs/y-1" not in world.plan(*solver, "--backtrack=0", "dev-libs/a")


@SOLVERS
def test_what_two_losers_shared_leaves_the_plan_every_time(emerge_binary, tmp_path, solver):
    """`c` is needed by both losers over paths of different length."""
    extra = [
        {"cpv": "dev-libs/p1-1", "rdepend": "dev-libs/c"},
        {"cpv": "dev-libs/p2-1", "rdepend": "dev-libs/q"},
        {"cpv": "dev-libs/q-1", "rdepend": "dev-libs/c"},
        {"cpv": "dev-libs/c-1"},
    ]
    world = SmallWorld(
        tmp_path, emerge_binary, _conflict("dev-libs/p1", "dev-libs/p2", extra=extra)
    )
    plans = {tuple(world.plan(*solver, "--backtrack=0", "dev-libs/a")) for _ in range(20)}
    assert len(plans) == 1, plans
    assert sorted(plans.pop()) == ["dev-libs/a-1", "dev-libs/b-1", "dev-libs/w-1", "dev-libs/x-1"]


def test_a_use_dependency_on_a_virtual_is_not_dropped(emerge_binary, tmp_path):
    """The lower slot wins the ranking, but has the flag off as well."""
    ebuilds = [
        {"cpv": "app-misc/app-1", "rdepend": "virtual/jdk[headless]"},
        {"cpv": "virtual/jdk-1", "slot": "1", "iuse": "headless", "rdepend": "dev-java/old"},
        {"cpv": "virtual/jdk-2", "slot": "2", "iuse": "headless", "rdepend": "dev-java/none"},
        {"cpv": "dev-java/old-1"},
    ]
    world = SmallWorld(tmp_path, emerge_binary, ebuilds)
    run = world.run("--backtrack=0", "app-misc/app")
    assert run.returncode != 0, run.stdout + run.stderr


def test_many_overlapping_any_of_groups_resolve_quickly(emerge_binary, tmp_path):
    count = 20
    groups = " ".join(f"|| ( dev-libs/common dev-libs/p{i} )" for i in range(count))
    ebuilds = [
        {"cpv": "app-misc/app-1", "rdepend": groups},
        {"cpv": "dev-libs/common-1"},
        *({"cpv": f"dev-libs/p{i}-1"} for i in range(count)),
    ]
    world = SmallWorld(tmp_path, emerge_binary, ebuilds)
    assert world.run("app-misc/app", timeout=30).returncode == 0


@SOLVERS
def test_the_kept_version_brings_its_own_dependency(emerge_binary, tmp_path, solver):
    """Both versions of `x` need `w`; dropping `x-2` must not drop it."""
    ebuilds = [
        {"cpv": "dev-libs/a-1", "rdepend": "dev-libs/x"},
        {"cpv": "dev-libs/x-1", "rdepend": "dev-libs/w"},
        {"cpv": "dev-libs/x-2", "rdepend": "dev-libs/w"},
        {"cpv": "dev-libs/w-1", "rdepend": "=dev-libs/x-1"},
    ]
    world = SmallWorld(tmp_path, emerge_binary, ebuilds)
    plan = world.plan(*solver, "--update", "--deep", "dev-libs/a")
    assert sorted(plan) == ["dev-libs/a-1", "dev-libs/w-1", "dev-libs/x-1"]


BUDGETS = pytest.mark.parametrize("budget", [[], ["--backtrack=0"]], ids=["search", "none"])


@BUDGETS
def test_the_kept_versions_own_dependencies_are_planned(emerge_binary, tmp_path, budget):
    """`x-1` was only named, by `w`; keeping it brings `q` and leaves `w` out."""
    ebuilds = [
        {"cpv": "dev-libs/a-1", "rdepend": "dev-libs/x"},
        {"cpv": "dev-libs/x-1", "rdepend": "dev-libs/q"},
        {"cpv": "dev-libs/x-2", "rdepend": "dev-libs/w"},
        {"cpv": "dev-libs/w-1", "rdepend": "=dev-libs/x-1"},
        {"cpv": "dev-libs/q-1"},
    ]
    world = SmallWorld(tmp_path, emerge_binary, ebuilds)
    plan = world.plan(*budget, "dev-libs/a")
    assert sorted(plan) == ["dev-libs/a-1", "dev-libs/q-1", "dev-libs/x-1"]


@BUDGETS
def test_the_kept_version_gets_the_versions_it_accepts(emerge_binary, tmp_path, budget):
    ebuilds = [
        {"cpv": "dev-libs/a-1", "rdepend": "dev-libs/x"},
        {"cpv": "dev-libs/x-1", "rdepend": "=dev-libs/w-1"},
        {"cpv": "dev-libs/x-2", "rdepend": "dev-libs/w"},
        {"cpv": "dev-libs/w-1"},
        {"cpv": "dev-libs/w-2", "rdepend": "=dev-libs/x-1"},
    ]
    world = SmallWorld(tmp_path, emerge_binary, ebuilds)
    plan = world.plan(*budget, "dev-libs/a")
    assert sorted(plan) == ["dev-libs/a-1", "dev-libs/w-1", "dev-libs/x-1"]


@BUDGETS
def test_a_kept_version_that_cannot_be_built_is_no_solution(emerge_binary, tmp_path, budget):
    ebuilds = [
        {"cpv": "dev-libs/a-1", "rdepend": "dev-libs/x"},
        {"cpv": "dev-libs/x-1", "rdepend": "dev-libs/gone"},
        {"cpv": "dev-libs/x-2", "rdepend": "dev-libs/w"},
        {"cpv": "dev-libs/w-1", "rdepend": "=dev-libs/x-1"},
    ]
    world = SmallWorld(tmp_path, emerge_binary, ebuilds)
    run = world.run(*budget, "dev-libs/a")
    assert run.returncode == 1
    assert "dev-libs/gone" in run.stdout + run.stderr
