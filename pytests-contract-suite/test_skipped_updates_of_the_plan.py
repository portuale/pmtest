"""A plan that leaves a newer version out says which packages refuse it.

The rows depend on the plan, not on the order in which the search met the
requests (charter property 5). The same plan used to name one of two packages,
or none.
"""

import pytest
from playground_support import Playground

SKIPPED = "updates/rebuilds have been skipped due to a dependency conflict"


def _world(tmp_path, emerge_binary, tree, **more):
    return Playground(tmp_path, emerge_binary, ebuilds=tree, **more)


@pytest.mark.parametrize("options", [[], ["--backtrack=0"]])
def test_every_package_left_behind_is_named(tmp_path, emerge_binary, options):
    world = _world(
        tmp_path,
        emerge_binary,
        {
            "dev-libs/a-1": {"RDEPEND": "dev-libs/x dev-libs/z dev-libs/b"},
            "dev-libs/b-1": {"RDEPEND": "<dev-libs/x-2"},
            "dev-libs/x-1": {"RDEPEND": "<dev-libs/z-2"},
            "dev-libs/x-2": {},
            "dev-libs/z-1": {},
            "dev-libs/z-2": {},
        },
    )
    run = world.run("dev-libs/a", *options)
    assert run.returncode == 0, run.out
    for newest, atom, parent in (
        ("x-2", "<dev-libs/x-2", "b-1"),
        ("z-2", "<dev-libs/z-2", "x-1"),
    ):
        assert (
            f"  dev-libs/{newest} (ebuild)\n    needs: {atom}\n"
            f"    by:    dev-libs/{parent} (ebuild, to be merged)\n" in run.stdout
        ), run.out


@pytest.mark.parametrize("options", [[], ["--nodeps"]])
def test_an_argument_can_hold_a_version_back(tmp_path, emerge_binary, options):
    world = _world(tmp_path, emerge_binary, {"dev-libs/a-1": {}, "dev-libs/a-2": {}})
    run = world.run(*options, "dev-libs/a", "=dev-libs/a-1")
    assert run.returncode == 0, run.out
    assert (
        "  dev-libs/a-2 (ebuild)\n    needs: =dev-libs/a-1\n    by:    (command line)\n"
        in run.stdout
    ), run.out
    assert SKIPPED not in world.run(*options, "=dev-libs/a-1").out


def test_the_range_of_one_package_is_no_conflict(tmp_path, emerge_binary):
    world = _world(
        tmp_path,
        emerge_binary,
        {
            "dev-libs/a-1": {"RDEPEND": ">=dev-libs/x-1 <dev-libs/x-2"},
            "dev-libs/x-1": {},
            "dev-libs/x-2": {},
        },
    )
    assert SKIPPED not in world.run("dev-libs/a").out


def test_a_masked_version_is_not_a_skipped_update(tmp_path, emerge_binary):
    world = _world(
        tmp_path,
        emerge_binary,
        {
            "dev-libs/a-1": {"RDEPEND": "dev-libs/x dev-libs/b"},
            "dev-libs/b-1": {"RDEPEND": "<dev-libs/x-2"},
            "dev-libs/x-1": {},
            "dev-libs/x-2": {"KEYWORDS": "~amd64"},
        },
    )
    assert SKIPPED not in world.run("dev-libs/a").out


def _held_by_an_installed_package(tmp_path, emerge_binary, **more):
    holder = {"RDEPEND": "<dev-libs/x-2"}
    user = {"RDEPEND": "dev-libs/x"}
    return _world(
        tmp_path,
        emerge_binary,
        {
            "dev-libs/a-1": holder,
            "dev-libs/b-1": user,
            "dev-libs/x-1": {},
            "dev-libs/x-2": {},
        },
        installed={"dev-libs/a-1": holder, "dev-libs/b-1": user, "dev-libs/x-1": {}},
        world=["dev-libs/a"],
        **more,
    )


@pytest.mark.parametrize("options", [["-uD"], ["-e"], ["-e", "--backtrack=0"]])
def test_an_installed_package_holds_an_upgrade_back(tmp_path, emerge_binary, options):
    world = _held_by_an_installed_package(tmp_path, emerge_binary)
    run = world.run(*options, "dev-libs/b")
    assert run.returncode == 0, run.out
    assert (
        "  dev-libs/x-2 (ebuild)\n    needs: <dev-libs/x-2\n"
        "    by:    dev-libs/a-1 (installed)\n" in run.stdout
    ), run.out


def test_a_skipped_binary_is_called_a_binary(tmp_path, emerge_binary):
    world = _held_by_an_installed_package(
        tmp_path, emerge_binary, binaries={"dev-libs/x-2": {}}
    )
    assert "  dev-libs/x-2 (binary)\n" in world.run("-uD", "--usepkg", "dev-libs/b").out
    assert "  dev-libs/x-2 (ebuild)\n" in world.run("-uD", "dev-libs/b").out
