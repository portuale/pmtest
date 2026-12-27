"""`--onlydeps` merges what the target needs and never the target itself.

So the target takes no slot, breaks no installed package and removes none; an
installed instance of it stays and still counts.
"""

from playground_support import Playground

TARGET_WITH_DEP = {"dev-libs/app-1": {"RDEPEND": "dev-libs/dep"}}


def test_a_new_sub_slot_of_the_target_rebuilds_nothing(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/app-1": {},
            "dev-libs/app-2": {"SLOT": "0/2", "RDEPEND": "dev-libs/dep"},
            "dev-libs/dep-1": {},
            "dev-libs/user-1": {"RDEPEND": "dev-libs/app:="},
        },
        installed={
            "dev-libs/app-1": {},
            "dev-libs/user-1": {"RDEPEND": "dev-libs/app:0/0="},
        },
        world=["dev-libs/user"],
    )
    assert world.plan("--onlydeps", "dev-libs/app") == ["[ebuild] dev-libs/dep-1"]
    # Merging the target does rebuild its consumer.
    assert "[ebuild] dev-libs/user-1" in world.plan("dev-libs/app")


def test_a_dependency_may_use_another_version_in_the_slot(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=TARGET_WITH_DEP
        | {
            "dev-libs/app-2": {},
            "dev-libs/dep-1": {"RDEPEND": "=dev-libs/app-2"},
        },
    )
    assert world.plan("--onlydeps", "=dev-libs/app-1") == [
        "[ebuild] dev-libs/app-2",
        "[ebuild] dev-libs/dep-1",
    ]


def test_two_versions_needed_by_dependencies_still_conflict(tmp_path, emerge_binary):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds={
            "dev-libs/app-1": {"RDEPEND": "dev-libs/dep dev-libs/other"},
            "dev-libs/app-2": {},
            "dev-libs/dep-1": {"RDEPEND": "=dev-libs/app-2"},
            "dev-libs/other-1": {"RDEPEND": "=dev-libs/app-1"},
        },
    )
    run = world.run("--onlydeps", "=dev-libs/app-1")
    assert run.returncode == 1
    assert "resulting in a slot conflict" in run.out


def test_a_dependency_that_blocks_the_installed_target_is_refused(
    tmp_path, emerge_binary
):
    world = Playground(
        tmp_path,
        emerge_binary,
        ebuilds=TARGET_WITH_DEP | {"dev-libs/dep-1": {"RDEPEND": "!!dev-libs/app"}},
        installed=TARGET_WITH_DEP,
    )
    run = world.run("--onlydeps", "dev-libs/app")
    assert run.returncode == 1
    assert "hard blocking dev-libs/dep-1" in run.out
    assert "masked" not in run.out
