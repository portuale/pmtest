"""Breaking a dependency cycle: which packages may be used, in which order.

Correct here means: a build-time dependency is there before the build, and a
package in use is not replaced while its new dependencies are missing.
"""

import pytest
from playground_support import Playground

FLAG_CYCLE = {
    "dev-libs/a-1": {"IUSE": "+x", "DEPEND": "x? ( dev-libs/b )"},
    "dev-libs/b-1": {"DEPEND": "dev-libs/a"},
}
NOTE = "merged before their runtime"


def _index(plan, cpv, which=0):
    return [i for i, row in enumerate(plan) if row.endswith(cpv)][which]


@pytest.mark.parametrize("target", ["dev-libs/a", "dev-libs/b"])
def test_an_older_binary_without_ebuild_breaks_the_cycle(
    tmp_path, emerge_binary, target
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/a-2": {"DEPEND": "dev-libs/b"},
            "dev-libs/b-1": {"DEPEND": "dev-libs/a"},
        },
        binaries={"dev-libs/a-1": {}},
    )
    assert world.plan("--usepkg", target)[0] == "[binary] dev-libs/a-1"


def test_a_newer_ebuild_still_wins_over_the_old_binary(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-2": {}},
        binaries={"dev-libs/a-1": {}},
    )
    assert world.plan("--usepkg", "dev-libs/a") == ["[ebuild] dev-libs/a-2"]


@pytest.mark.parametrize("installed", [True, False])
def test_the_temporary_build_may_need_what_is_installed(
    tmp_path, emerge_binary, installed
):
    ebuilds = FLAG_CYCLE | {
        "dev-libs/a-1": {
            "IUSE": "+x",
            "DEPEND": "x? ( dev-libs/b ) !x? ( dev-libs/c )",
        },
        "dev-libs/c-1": {},
    }
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=ebuilds,
        installed={"dev-libs/c-1": {}} if installed else {},
    )
    run = world.run("--cycle-break=y", "dev-libs/a")
    if installed:
        assert run.returncode == 0, run.out
        cpvs = [row.split()[1] for row in world.rows(run)]
        assert cpvs == ["dev-libs/a-1", "dev-libs/b-1", "dev-libs/a-1"]
    else:
        assert run.returncode != 0


def test_a_consumer_outside_the_cycle_waits_for_the_complete_build(
    tmp_path, emerge_binary
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=FLAG_CYCLE
        | {
            "dev-libs/top-1": {"RDEPEND": "dev-libs/middle"},
            "dev-libs/middle-1": {"RDEPEND": "dev-libs/a"},
        },
    )
    run = world.run("dev-libs/top")
    assert run.returncode == 0, run.out
    plan = world.rows(run)
    complete = _index(plan, "dev-libs/a-1", 1)
    assert _index(plan, "dev-libs/b-1") < complete
    assert complete < _index(plan, "dev-libs/middle-1") < _index(plan, "dev-libs/top-1")
    assert NOTE not in run.out


def test_no_merge_note_when_the_cycle_has_no_solution(tmp_path, emerge_binary):
    unsolvable = {
        "dev-libs/a-1": {"DEPEND": "dev-libs/b"},
        "dev-libs/b-1": {"RDEPEND": "dev-libs/a"},
    }
    run = Playground(tmp_path, emerge_binary, ebuilds=unsolvable).run("dev-libs/a")
    assert run.returncode != 0
    assert "circular dependencies" in run.out
    assert NOTE not in run.out


@pytest.mark.parametrize("name", ["sys-apps/portage", "dev-libs/tool"])
def test_a_package_in_use_waits_for_its_new_dependency(tmp_path, emerge_binary, name):
    installed = {f"{name}-1": {}}
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            f"{name}-2": {"RDEPEND": "dev-libs/a"},
            "dev-libs/a-1": {"RDEPEND": name},
        },
        installed=installed,
    )
    run = world.run(name)
    assert world.rows(run) == ["[ebuild] dev-libs/a-1", f"[ebuild] {name}-2"], run.out
    assert NOTE not in run.out
