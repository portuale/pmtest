"""Charter property 5: a package the plan leaves out or keeps because an installed consumer
holds a provider is not reported as "masked or don't exist", and the consumer is named."""

import pytest

from playground_support import Playground, both_solvers

_MASKED = "masked or don't exist"


def _run(tmp_path, emerge_binary, ebuilds, installed, world, *args):
    playground = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={cpv: ebuilds[cpv] for cpv in installed},
        world=world,
    )
    run = playground.run("--getbinpkg=n", *args, "@world")
    assert run.returncode == 0, run.out
    return run


@both_solvers
@pytest.mark.parametrize("member", ["only", "dep"], ids=["world-member", "needs-a-held-one"])
def test_1504_a_package_that_needs_a_held_provider_names_the_holder(
    emerge_binary, tmp_path, solver, member
):
    """The only version of the world package needs a newer provider that `virt` pins."""
    ebuilds = {
        "dev-libs/p1504prov-1": {},
        "dev-libs/p1504prov-2": {},
        "dev-libs/p1504virt-1": {"RDEPEND": "=dev-libs/p1504prov-1"},
        "dev-libs/p1504only-1": {"RDEPEND": ">=dev-libs/p1504prov-2"},
        "dev-libs/p1504dep-1": {"RDEPEND": "dev-libs/p1504only"},
    }
    run = _run(
        tmp_path,
        emerge_binary,
        ebuilds,
        ["dev-libs/p1504prov-1", "dev-libs/p1504virt-1"],
        [f"dev-libs/p1504{member}", "dev-libs/p1504virt"],
        *solver,
        "--update",
    )
    assert _MASKED not in run.out, run.out
    assert Playground.rows(run) == [], run.out
    assert (
        f"\n  dev-libs/p1504{member}: it needs >=dev-libs/p1504prov-2, "
        "and dev-libs/p1504virt-1 needs =dev-libs/p1504prov-1\n"
        "  To let it move: emerge --unmerge dev-libs/p1504virt\n"
    ) in run.out, run.out


@pytest.mark.parametrize("deep", [[], ["--deep"]], ids=["shallow", "deep"])
def test_1504_an_installed_holder_is_not_reported_as_missing(emerge_binary, tmp_path, deep):
    """`a-2` needs a newer `prov:1` that the installed world package `h` pins."""
    ebuilds = {
        "dev-libs/p1504p-1.0": {"SLOT": "1"},
        "dev-libs/p1504p-1.1": {"SLOT": "1"},
        "dev-libs/p1504h-1": {"RDEPEND": "=dev-libs/p1504p-1.0"},
        "dev-libs/p1504a-1": {},
        "dev-libs/p1504a-2": {"RDEPEND": ">=dev-libs/p1504p-1.1:1"},
    }
    run = _run(
        tmp_path,
        emerge_binary,
        ebuilds,
        ["dev-libs/p1504p-1.0", "dev-libs/p1504h-1", "dev-libs/p1504a-1"],
        ["dev-libs/p1504h", "dev-libs/p1504a"],
        "--update",
        *deep,
    )
    assert _MASKED not in run.out, run.out
    assert "dev-libs/p1504h-1" in run.out, run.out


def test_1504_a_world_member_with_no_ebuild_stays_reported(emerge_binary, tmp_path):
    run = _run(tmp_path, emerge_binary, {"dev-libs/p1504a-1": {}}, [], ["dev-libs/p1504gone"],
               "--update")
    assert _MASKED in run.out, run.out
