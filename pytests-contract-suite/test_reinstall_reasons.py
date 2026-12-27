"""When an ebuild counts as changed or unusable during an update.

PMS 7.2 (SLOT), 7.3.4 (REQUIRED_USE) and 5.2.11 (package.use.mask).
"""

import pytest
from playground_support import Playground, both_solvers

UPDATE = ("--update", "--deep", "@world")


@both_solvers
@pytest.mark.parametrize(
    "broken, reason",
    [
        ({"SLOT": ""}, "invalid: SLOT"),
        ({"SLOT": "a b"}, "dev-libs/a-2"),
        ({"IUSE": "f", "REQUIRED_USE": "|| ("}, "invalid: REQUIRED_USE"),
    ],
    ids=["empty-slot", "bad-slot", "bad-required-use"],
)
def test_only_the_version_with_invalid_metadata_is_skipped(
    tmp_path, emerge_binary, solver, broken, reason
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/a-1": {},
            "dev-libs/a-2": broken,
            "dev-libs/b-1": {},
            "dev-libs/b-2": {},
        },
        installed={"dev-libs/a-1": {}, "dev-libs/b-1": {}},
        world=["dev-libs/a", "dev-libs/b"],
    )
    assert world.plan(*solver, *UPDATE) == ["[ebuild] dev-libs/b-2"]
    asked = world.run(*solver, "=dev-libs/a-2")
    assert asked.returncode != 0
    assert reason in asked.out


@pytest.fixture
def two_repositories(tmp_path, emerge_binary):
    """`a-1` is installed from the main repository, where it did not change;
    an overlay has the same version with another dependency."""

    def build(main_rdepend=""):
        return Playground(
            tmp_path,
            emerge_binary,
            ebuilds={
                "dev-libs/a-1": {"RDEPEND": main_rdepend},
                "dev-libs/a-1::overlay": {"RDEPEND": "dev-libs/b", "SLOT": "0/9"},
                "dev-libs/b-1": {},
            },
            installed={"dev-libs/a-1": {}},
            world=["dev-libs/a"],
        )

    return build


def test_changed_deps_compares_within_the_repository(two_repositories):
    world = two_repositories()
    assert world.plan("--changed-deps", "--changed-slot", *UPDATE) == []
    report = world.run("--changed-deps-report", *UPDATE)
    assert "without revision bump" not in report.out


def test_changed_deps_still_sees_a_change_in_the_repository(two_repositories):
    world = two_repositories("dev-libs/b")
    assert "[ebuild] dev-libs/b-1" in world.plan("--changed-deps", *UPDATE)
    report = world.run("--changed-deps-report", *UPDATE)
    assert "dev-libs/a-1::test" in report.out


@both_solvers
@pytest.mark.parametrize(
    "profile, plan",
    [
        ({"package.use.mask": "dev-libs/a foo"}, []),
        ({"package.use.force": "dev-libs/a foo"}, ["[ebuild] dev-libs/a-1"]),
        ({"package.use.mask": "dev-libs/other foo"}, ["[ebuild] dev-libs/a-1"]),
    ],
    ids=["masked", "forced", "other-package"],
)
def test_newuse_ignores_a_new_flag_nobody_can_enable(
    tmp_path, emerge_binary, solver, profile, plan
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={"dev-libs/a-1": {"IUSE": "foo"}},
        installed={"dev-libs/a-1": {}},
        world=["dev-libs/a"],
        profile=profile,
    )
    assert world.plan(*solver, "--newuse", *UPDATE) == plan
